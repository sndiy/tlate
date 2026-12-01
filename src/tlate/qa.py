"""Automated QA between a source file and its translated output (heuristics, not proof)."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tlate.checkpoint import SegmentStateLog
from tlate.errors import InputError, UsageError
from tlate.formats import handler_for_path
from tlate.glossary import Glossary, count_term, parse_glossary
from tlate.languages import (
    LANGUAGE_PROFILES,
    LanguageProfile,
    expansion_bounds,
    has_rtl_chars,
    normalize_lang,
    pack_qa_status,
    profile_for,
)
from tlate.memory import normalize_key
from tlate.protect import restore, strip_tokens
from tlate.protection import LEGAL_NOTICE_MESSAGE, LegalContentScanner
from tlate.safety import write_new_text
from tlate.segments import Segment, iter_segments, read_translations

URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
PH_RE = re.compile(r"\{\{[^{}]+\}\}|\{[^{}\s]+\}|%\d*\$?[sdif]|</?[a-zA-Z][^>\s]*>")

_SCRIPT_RANGES: dict[str, re.Pattern[str]] = {
    "cjk": re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]"),
    "cyrillic": re.compile(r"[\u0400-\u052F]"),
    "thai": re.compile(r"[\u0E00-\u0E7F]"),
    "devanagari": re.compile(r"[\u0900-\u097F]"),
}
_HALFWIDTH_KATAKANA_RE = re.compile(r"[\uFF61-\uFF9F]")


@dataclass
class QAResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)
    source_lang: str = "auto"
    target_lang: str = ""
    language_pack_status: str = "generic"
    unchecked_rules: list[str] = field(default_factory=list)
    legal_notice_needed: bool = False
    legal_markers: list[str] = field(default_factory=list)

    def to_dict(self, source: Path, target: Path) -> dict:
        out = {
            "source": str(source),
            "target": str(target),
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "language_pack_status": self.language_pack_status,
            "unchecked_rules": list(self.unchecked_rules),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "notes": list(self.notes),
            "leftovers": list(self.leftovers),
            "legal_notice_needed": self.legal_notice_needed,
            "legal_markers": list(self.legal_markers),
        }
        if self.legal_notice_needed:
            out["legal_notice"] = LEGAL_NOTICE_MESSAGE
        return out

    def to_markdown(
        self,
        source: Path,
        target: Path,
        *,
        source_lang: str | None = None,
        target_lang: str | None = None,
    ) -> str:
        src_l = source_lang or self.source_lang
        tgt_l = target_lang or self.target_lang or "unknown"
        lines = [
            "# Translation QA Report",
            "",
            f"- Source: `{source}`",
            f"- Target: `{target}`",
            f"- Language pair: `{src_l}` -> `{tgt_l}`",
            f"- Language pack status: `{self.language_pack_status}`",
            "",
            f"**ERRORS: {len(self.errors)} | WARNINGS: {len(self.warnings)}**",
            "",
        ]
        if self.legal_notice_needed:
            lines += [
                f"> **Notice:** {LEGAL_NOTICE_MESSAGE} (markers: {', '.join(self.legal_markers)})",
                "",
            ]
        for title, items in (("ERRORS", self.errors), ("WARNINGS", self.warnings), ("NOTES", self.notes)):
            lines.append(f"## {title}")
            lines += [f"- {x}" for x in items] or ["- (none)"]
            lines.append("")
        if self.unchecked_rules:
            lines.append("## Unchecked rules / pack limitations")
            lines += [f"- {x}" for x in self.unchecked_rules]
            lines.append("")
        if self.leftovers:
            lines += [
                f"## Sample lines that still look like source language ({src_l})",
                *[f"- {x}" for x in self.leftovers[:20]],
                "",
            ]
        lines.append(
            "> This report is heuristic. Passing QA is not proof of a perfect translation; "
            "manually review flagged segments and a random sample."
        )
        return "\n".join(lines) + "\n"


class _LeftoverScanner:
    """Streaming detector for leftover source-language lines across text chunks."""

    def __init__(self, source_lang: str, target_lang: str, limit: int = 40) -> None:
        self.src = normalize_lang(source_lang, allow_auto=True)
        self.tgt = normalize_lang(target_lang, allow_auto=False)
        self.limit = limit
        self._mode = "none"
        self._tgt_stop: frozenset[str] = frozenset()
        self._src_stops: list[frozenset[str]] = []
        self._per_cand: list[list[str]] = []
        self._seen: set[str] = set()
        self.items: list[str] = []

        if self.src != "auto" and self.src == self.tgt:
            return
        tgt_prof = profile_for(self.tgt)
        src_prof = None if self.src == "auto" else profile_for(self.src)
        tgt_base = self.tgt.split("-")[0]

        if tgt_prof.script == "latin":
            self._tgt_stop = tgt_prof.stopwords
            if src_prof is not None:
                if src_prof.script == "latin" and src_prof.stopwords:
                    self._mode = "stopword_pair"
                    self._src_stops = [src_prof.stopwords]
                elif src_prof.script in ("arabic", "hebrew"):
                    self._mode = "rtl_leftover"
                return
            if tgt_base != "en" and "en" in LANGUAGE_PROFILES:
                self._mode = "stopword_pair"
                self._src_stops = [LANGUAGE_PROFILES["en"].stopwords]
                return
            cands = [
                cand.stopwords
                for code, cand in LANGUAGE_PROFILES.items()
                if code.split("-")[0] != tgt_base and cand.script == "latin" and cand.stopwords
            ]
            if cands:
                self._mode = "stopword_auto"
                self._src_stops = cands
                self._per_cand = [[] for _ in cands]
            return

        if self.src == "auto" or (src_prof and src_prof.script == "latin"):
            self._mode = "ascii_latin"

    def feed(self, chunk: str) -> None:
        if self._mode == "none" or not chunk:
            return
        if self._mode != "stopword_auto" and len(self.items) >= self.limit:
            return

        for ln in chunk.splitlines():
            s = ln.strip()
            if self._mode == "stopword_pair":
                if _is_stopword_leftover(s, self._src_stops[0], self._tgt_stop):
                    self.items.append(s[:140])
                    if len(self.items) >= self.limit:
                        return
            elif self._mode == "stopword_auto":
                if len(s) < 25 or URL_RE.fullmatch(s):
                    continue
                words = re.findall(r"[A-Za-z']+", s.lower())
                if len(words) < 6:
                    continue
                tgt_hits = sum(w in self._tgt_stop for w in words)
                snippet = s[:140]
                for idx, src_stop in enumerate(self._src_stops):
                    if len(self._per_cand[idx]) >= self.limit:
                        continue
                    src_hits = sum(w in src_stop for w in words)
                    if src_hits >= 3 and src_hits / len(words) > 0.2 and src_hits > tgt_hits:
                        self._per_cand[idx].append(snippet)
            elif self._mode == "rtl_leftover":
                if len(s) >= 15 and has_rtl_chars(s) and len(re.findall(r"[A-Za-z]{2,}", s)) < 3:
                    self.items.append(s[:140])
                    if len(self.items) >= self.limit:
                        return
            elif self._mode == "ascii_latin":
                if len(s) < 30 or URL_RE.fullmatch(s):
                    continue
                cleaned = URL_RE.sub("", s).strip()
                if len(cleaned) >= 30 and cleaned.isascii() and len(re.findall(r"[A-Za-z]{2,}", cleaned)) >= 5:
                    self.items.append(s[:140])
                    if len(self.items) >= self.limit:
                        return

    def finalize(self) -> list[str]:
        if self._mode != "stopword_auto":
            return self.items[: self.limit]
        out: list[str] = []
        seen: set[str] = set()
        for bucket in self._per_cand:
            for item in bucket:
                if item not in seen:
                    seen.add(item)
                    out.append(item)
                    if len(out) >= self.limit:
                        return out
        return out


def _is_stopword_leftover(s: str, src_stop: frozenset[str], tgt_stop: frozenset[str]) -> bool:
    if not src_stop or len(s) < 25 or URL_RE.fullmatch(s):
        return False
    words = re.findall(r"[A-Za-z']+", s.lower())
    if len(words) < 6:
        return False
    src_hits = sum(w in src_stop for w in words)
    tgt_hits = sum(w in tgt_stop for w in words)
    return src_hits >= 3 and src_hits / len(words) > 0.2 and src_hits > tgt_hits


def source_leftovers(
    text: str,
    source_lang: str,
    target_lang: str,
    limit: int = 40,
) -> list[str]:
    scanner = _LeftoverScanner(source_lang, target_lang, limit=limit)
    scanner.feed(text)
    return scanner.finalize()


class _TypographyScanner:
    """Streaming typography/script checker driven by the target language pack."""

    def __init__(self, tgt_prof: LanguageProfile) -> None:
        self.tgt_prof = tgt_prof
        self.active = not tgt_prof.is_generic and bool(tgt_prof.typography)
        qm = (tgt_prof.typography or {}).get("quotation_marks") or {}
        self.q_open = qm.get("primary_open", "")
        self.q_close = qm.get("primary_close", "")
        self.check_quote_balance = bool(
            self.active
            and self.q_open
            and self.q_close
            and self.q_open != self.q_close
            and self.q_open not in ('"', "'")
        )
        self.c_open = 0
        self.c_close = 0
        self.base = tgt_prof.code.split("-")[0]
        self.ascii_quotes_hit = False
        self.halfwidth_kana_hit = False
        self.ar_latin_punct_hit = False
        self.fr_unspaced_punct_hit = False

    def feed(self, chunk: str) -> None:
        if not self.active or not chunk:
            return
        cleaned = PH_RE.sub("", URL_RE.sub("", chunk))
        if self.check_quote_balance:
            self.c_open += cleaned.count(self.q_open)
            self.c_close += cleaned.count(self.q_close)
        if not self.ascii_quotes_hit and self.q_open == "「" and re.search(r'"[^"\n]{2,}"', cleaned):
            self.ascii_quotes_hit = True
        if not self.halfwidth_kana_hit and self.base == "ja" and _HALFWIDTH_KATAKANA_RE.search(cleaned):
            self.halfwidth_kana_hit = True
        if (
            not self.ar_latin_punct_hit
            and self.base == "ar"
            and has_rtl_chars(cleaned)
            and re.search(r"[?;]", cleaned)
        ):
            self.ar_latin_punct_hit = True
        if not self.fr_unspaced_punct_hit and self.base == "fr" and re.search(r"[A-Za-zÀ-ÿ0-9][?!;]", cleaned):
            self.fr_unspaced_punct_hit = True

    def warnings(self) -> list[str]:
        if not self.active:
            return []
        warnings: list[str] = []
        if self.check_quote_balance and (self.c_open or self.c_close) and self.c_open != self.c_close:
            warnings.append(
                f"Typography ({self.tgt_prof.code}): unbalanced quotation marks "
                f"{self.q_open!r} ({self.c_open}) vs {self.q_close!r} ({self.c_close})."
            )
        if self.ascii_quotes_hit:
            warnings.append(
                f"Typography ({self.tgt_prof.code}): ASCII straight double quotes found in prose; "
                f"prefer {self.q_open}...{self.q_close}."
            )
        if self.halfwidth_kana_hit:
            warnings.append("Typography (ja): half-width katakana detected; prefer full-width katakana.")
        if self.ar_latin_punct_hit:
            warnings.append("Typography (ar): Latin '?' or ';' found in Arabic prose; use Arabic '؟' / '؛'.")
        if self.fr_unspaced_punct_hit:
            warnings.append("Typography (fr): punctuation (?;!) without preceding space detected.")
        return warnings


def _check_pack_typography(tgt_text: str, tgt_prof: LanguageProfile) -> list[str]:
    """Run deterministic typography/script checks defined by the target language pack."""
    scanner = _TypographyScanner(tgt_prof)
    scanner.feed(tgt_text)
    return scanner.warnings()


def spellcheck(text: str, dict_name: str | None = None) -> tuple[list[tuple[str, int]] | None, str]:
    if dict_name is None:
        return None, "no hunspell dictionary for target language; spellcheck skipped"
    exe = shutil.which("hunspell")
    if not exe:
        return None, "hunspell not installed; spellcheck skipped"
    try:
        r = subprocess.run(
            [exe, "-d", dict_name, "-l"], input=text, capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"hunspell failed: {exc}"
    if r.returncode != 0 and not r.stdout:
        return None, f"dictionary {dict_name} unavailable; spellcheck skipped"
    return Counter(w for w in r.stdout.split() if len(w) > 2).most_common(60), ""


def check_duplicate_consistency(segments: Iterable[Segment], translations: dict[str, str]) -> list[str]:
    """Detect identical normalized masked source segments mapped to different non-empty translations."""
    first_seen: dict[str, tuple[str, str, str]] = {}
    conflicts: dict[str, dict[str, tuple[str, str]]] = {}
    for seg in segments:
        if seg.status != "pending":
            continue
        src_key = normalize_key(seg.text)
        if not src_key:
            continue
        tr = translations.get(seg.id)
        if tr is None or not tr.strip():
            continue
        norm_tr = normalize_key(tr)
        prev = first_seen.get(src_key)
        if prev is None:
            first_seen[src_key] = (norm_tr, seg.id, tr)
            continue
        if prev[0] != norm_tr:
            distinct = conflicts.get(src_key)
            if distinct is None:
                distinct = {prev[0]: (prev[1], prev[2])}
                conflicts[src_key] = distinct
            distinct.setdefault(norm_tr, (seg.id, tr))

    warnings: list[str] = []
    for src_key, distinct in conflicts.items():
        preview = src_key[:60] + ("..." if len(src_key) > 60 else "")
        sample = ", ".join(f"{sid}={raw_tr!r}" for sid, raw_tr in list(distinct.values())[:4])
        warnings.append(
            f'Inconsistent duplicate translations for "{preview}": {len(distinct)} variants ({sample}).'
        )
    return warnings


def run_qa(
    source: Path,
    target: Path,
    glossary: Path | None = None,
    fmt: str | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str,
    segments_path: Path | None = None,
    translations_path: Path | None = None,
) -> QAResult:
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    tgt_prof = profile_for(tgt_lang)
    pack_status, unchecked_rules, _ = pack_qa_status(tgt_lang)

    source, target = Path(source), Path(target)
    handler = handler_for_path(source, fmt)
    handler.ensure_available()
    res = QAResult(
        source_lang=src_lang,
        target_lang=tgt_lang,
        language_pack_status=pack_status,
        unchecked_rules=unchecked_rules,
    )
    if pack_status in ("draft", "generic"):
        res.notes.append(
            f"Target language pack status for '{tgt_lang}' is '{pack_status}'; see unchecked rules."
        )

    glossary_obj: Glossary | None = None
    glossary_missing_path: Path | None = None
    if glossary:
        gp = Path(glossary)
        if gp.is_file():
            glossary_obj = parse_glossary(gp)
        else:
            glossary_missing_path = gp

    src_len = 0
    src_chunks = 0
    src_has_rtl = False
    ns: Counter[str] = Counter()
    ps: Counter[str] = Counter()
    us: set[str] = set()
    legal_scanner = LegalContentScanner()
    src_term_counts: Counter[str] = Counter()

    for chunk in handler.iter_qa_chunks(source):
        if src_chunks > 0:
            src_len += 1
        src_chunks += 1
        src_len += len(chunk)
        legal_scanner.feed(chunk)
        ns.update(re.findall(r"\d+", chunk))
        ps.update(PH_RE.findall(chunk))
        us.update(URL_RE.findall(chunk))
        if not src_has_rtl and has_rtl_chars(chunk):
            src_has_rtl = True
        if glossary_obj is not None:
            for src_term, _ in glossary_obj.pairs:
                c = count_term(src_term, chunk)
                if c:
                    src_term_counts[src_term] += c

    legal = legal_scanner.result()
    if legal.needed:
        res.legal_notice_needed = True
        res.legal_markers = list(legal.markers)
        res.notes.append(f"{LEGAL_NOTICE_MESSAGE} (markers: {', '.join(legal.markers)})")

    tgt_len = 0
    tgt_chunks = 0
    tgt_stripped_len = 0
    tgt_has_rtl = False
    tgt_has_script = False
    script_pat = None if tgt_prof.rtl else _SCRIPT_RANGES.get(tgt_prof.script)
    nt: Counter[str] = Counter()
    pt: Counter[str] = Counter()
    ut: set[str] = set()
    leftover_scanner = _LeftoverScanner(src_lang, tgt_lang)
    typo_scanner = _TypographyScanner(tgt_prof)
    forbidden_counts: Counter[str] = Counter()
    tgt_alt_counts: Counter[str] = Counter()
    all_alts: list[str] = []
    if glossary_obj is not None:
        seen_alts: set[str] = set()
        for _, tgt_term in glossary_obj.pairs:
            for alt in tgt_term.split("/"):
                a = alt.strip()
                if a and a not in seen_alts:
                    seen_alts.add(a)
                    all_alts.append(a)

    hunspell_exe = shutil.which("hunspell") if tgt_prof.hunspell_dict else None
    hunspell_chunks: list[str] | None = [] if (tgt_prof.hunspell_dict and hunspell_exe) else None

    for chunk in handler.iter_qa_chunks(target):
        if tgt_chunks > 0:
            tgt_len += 1
        tgt_chunks += 1
        tgt_len += len(chunk)
        tgt_stripped_len += len(chunk.strip())
        nt.update(re.findall(r"\d+", chunk))
        pt.update(PH_RE.findall(chunk))
        ut.update(URL_RE.findall(chunk))
        leftover_scanner.feed(chunk)
        typo_scanner.feed(chunk)
        if not tgt_has_rtl and has_rtl_chars(chunk):
            tgt_has_rtl = True
        if script_pat is not None and not tgt_has_script and script_pat.search(chunk):
            tgt_has_script = True
        if glossary_obj is not None:
            for bad, _ in glossary_obj.forbidden:
                c = count_term(bad, chunk)
                if c:
                    forbidden_counts[bad] += c
            for alt in all_alts:
                c = count_term(alt, chunk)
                if c:
                    tgt_alt_counts[alt] += c
        if hunspell_chunks is not None:
            hunspell_chunks.append(chunk)

    su, tu = handler.unit_count(source), handler.unit_count(target)
    if su and tu:
        if su[0] != tu[0]:
            res.errors.append(f"Unit count mismatch ({su[1]}): source {su[0]}, target {tu[0]}.")
        else:
            res.notes.append(f"Unit count matches ({su[1]}): {su[0]}.")

    miss, extra = ns - nt, nt - ns
    if miss or extra:
        res.warnings.append(
            f"Numbers differ. Missing in target: {dict(list(miss.items())[:15])}; extra in target: "
            f"{dict(list(extra.items())[:15])}. Normal if number formatting changed; inspect manually."
        )
    else:
        res.notes.append("All numbers match.")

    if ps != pt:
        res.errors.append(f"Placeholders/tags differ. Missing: {dict(ps - pt)}; extra: {dict(pt - ps)}.")
    else:
        res.notes.append(f"Placeholders/tags match ({sum(ps.values())}).")

    lost = sorted(us - ut)
    if lost:
        res.errors.append(f"URLs missing/changed ({len(lost)}): {lost[:5]}")
    else:
        res.notes.append(f"All URLs intact ({len(us)}).")

    if glossary_obj is not None:
        for bad, good in glossary_obj.forbidden:
            c = forbidden_counts.get(bad, 0)
            if c:
                res.errors.append(f'Forbidden translation "{bad}" appears {c}x (should be "{good}").')
        for src_term, tgt_term in glossary_obj.pairs:
            alts = [x.strip() for x in tgt_term.split("/") if x.strip()]
            if src_term_counts.get(src_term, 0) and not any(tgt_alt_counts.get(x, 0) for x in alts):
                res.warnings.append(f'Source term "{src_term}" found, but "{tgt_term}" not found in target.')
        res.notes.append(
            f"Glossary applied: {len(glossary_obj.pairs)} terms, {len(glossary_obj.forbidden)} forbidden translations."
        )
    elif glossary_missing_path is not None:
        res.warnings.append(f"Glossary file not found: {glossary_missing_path}")

    res.leftovers = leftover_scanner.finalize()
    if res.leftovers:
        res.warnings.append(f"Possible {src_lang} leftovers on {len(res.leftovers)}+ lines.")

    if tgt_prof.rtl:
        if not tgt_has_rtl:
            res.warnings.append(
                f"Target language {tgt_lang} uses RTL script, but no RTL characters were found in target."
            )
        res.notes.append(
            f"Target language {tgt_lang} is RTL; perform manual visual RTL/bidi inspection "
            "(numbers, punctuation, mixed LTR tokens)."
        )
    else:
        if tgt_has_rtl and not src_has_rtl:
            res.notes.append(
                f"Unexpected RTL characters detected in target even though target language {tgt_lang} is not RTL."
            )
        if script_pat is not None and tgt_stripped_len > 30 and not tgt_has_script:
            res.warnings.append(
                f"Target language {tgt_lang} uses {tgt_prof.script} script, "
                "but no characters in that script were found in target."
            )

    res.warnings.extend(typo_scanner.warnings())

    min_r, max_r = expansion_bounds(src_lang, tgt_lang)
    if src_len > 200:
        r = tgt_len / max(src_len, 1)
        if r < min_r or r > max_r:
            res.warnings.append(
                f"Target/source length ratio = {r:.2f} (expected {min_r:.2f}-{max_r:.2f} for {src_lang}->{tgt_lang})."
            )
        else:
            res.notes.append(f"Length ratio within range: {r:.2f} (bounds {min_r:.2f}-{max_r:.2f}).")

    e, w, n = handler.extra_qa(source, target, source_lang=src_lang, target_lang=tgt_lang)
    res.errors += e
    res.warnings += w
    res.notes += n

    if segments_path is not None and translations_path is not None:
        sp_path, tr_path = Path(segments_path), Path(translations_path)
        if sp_path.is_file() and tr_path.exists():
            trs = read_translations(tr_path)
            dup_warnings = check_duplicate_consistency(iter_segments(sp_path), trs)
            res.warnings.extend(dup_warnings)
            if not dup_warnings:
                res.notes.append("Duplicate source segments have consistent translations.")

    if hunspell_chunks is not None:
        sp, sp_note = spellcheck("\n".join(hunspell_chunks), tgt_prof.hunspell_dict)
    elif tgt_prof.hunspell_dict is None:
        sp, sp_note = None, "no hunspell dictionary for target language; spellcheck skipped"
    else:
        sp, sp_note = None, "hunspell not installed; spellcheck skipped"
    if sp_note:
        res.notes.append(sp_note)
    elif sp:
        res.warnings.append(
            f"Unknown words in {tgt_prof.hunspell_dict} dictionary (top): {[w for w, _ in sp[:25]]}"
        )
    return res


REVIEW_CSV_COLUMNS = (
    "segment_id",
    "location",
    "source",
    "translation",
    "review_flags",
    "accuracy_1_5",
    "fluency_1_5",
    "terminology_1_5",
    "register_1_5",
    "formatting_1_5",
    "reviewer_notes",
)


def _format_segment_location(seg: Segment) -> str:
    loc = seg.loc or {}
    parts: list[str] = []
    if "page" in loc:
        parts.append(f"page={loc['page']}")
    if "part" in loc:
        parts.append(f"part={loc['part']}")
    if "sheet" in loc:
        parts.append(f"sheet={loc['sheet']}")
    if "cell" in loc:
        parts.append(f"cell={loc['cell']}")
    if "cue" in loc:
        parts.append(f"cue={loc['cue']}")
    if "key" in loc:
        parts.append(f"key={loc['key']}")
    if "p_index" in loc:
        parts.append(f"p={loc['p_index']}")
    if "block_no" in loc:
        parts.append(f"block={loc['block_no']}")
    if "start" in loc and "end" in loc and not parts:
        parts.append(f"offset={loc['start']}..{loc['end']}")
    return " ".join(parts) if parts else seg.type


def _stratified_sample(items: list[Segment], target_count: int) -> list[Segment]:
    if target_count <= 0 or not items:
        return []
    if len(items) <= target_count:
        return list(items)
    n = len(items)
    third = max(1, n // 3)
    strata = [items[:third], items[third : 2 * third], items[2 * third :]]
    strata = [s for s in strata if s]
    per = max(1, math.ceil(target_count / len(strata)))
    chosen_ids: set[str] = set()
    sampled: list[Segment] = []
    for bucket in strata:
        if len(bucket) <= per:
            picks = bucket
        elif per == 1:
            picks = [bucket[len(bucket) // 2]]
        else:
            picks = [bucket[round(k * (len(bucket) - 1) / (per - 1))] for k in range(per)]
        for seg in picks:
            if seg.id not in chosen_ids:
                chosen_ids.add(seg.id)
                sampled.append(seg)
    if len(sampled) < target_count:
        for seg in items:
            if seg.id not in chosen_ids:
                chosen_ids.add(seg.id)
                sampled.append(seg)
                if len(sampled) >= target_count:
                    break
    return sampled[:target_count]


def _load_apply_flags(apply_report_path: Path | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if apply_report_path is None or not Path(apply_report_path).is_file():
        return out
    try:
        data = json.loads(Path(apply_report_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return out
    for item in data.get("review_flags") or []:
        if isinstance(item, dict) and item.get("segment_id"):
            sid = str(item["segment_id"])
            reason = str(item.get("reason", "flagged"))
            out.setdefault(sid, []).append(reason)
    return out


def generate_review_csv(
    out_path: Path,
    *,
    segments_path: Path | None = None,
    translations_path: Path | None = None,
    source: Path | None = None,
    target: Path | None = None,
    fmt: str | None = None,
    apply_report_path: Path | None = None,
    state_log_path: Path | None = None,
    fuzzy_suggestions: list[dict] | None = None,
    sample_ratio: float = 0.10,
    min_sample: int = 10,
) -> tuple[Path, int, int]:
    """Write a deterministic RFC 4180 CSV human-review sheet (never overwrites).

    Returns ``(written_path, total_rows, flagged_rows)``.
    """
    out_path = Path(out_path)
    if sample_ratio < 0 or sample_ratio > 1:
        raise UsageError("--sample-ratio must be between 0.0 and 1.0")
    if min_sample < 0:
        raise UsageError("--min-sample must be >= 0")

    segments: list[Segment]
    translations: dict[str, str]
    if segments_path is not None:
        sp = Path(segments_path)
        if not sp.is_file():
            raise InputError(f"segments file not found: {sp}")
        segments = list(iter_segments(sp))
        translations = (
            read_translations(Path(translations_path))
            if translations_path is not None and Path(translations_path).exists()
            else {}
        )
    elif source is not None and target is not None:
        handler = handler_for_path(Path(source), fmt)
        handler.ensure_available()
        segments = handler.extract(Path(source))
        tgt_segments = handler.extract(Path(target))
        translations = {s.id: s.text for s in tgt_segments}
    else:
        raise UsageError("give --segments (or --result) or both source and target files")

    by_text: dict[str, str] = {}
    for seg in segments:
        tr = translations.get(seg.id)
        if seg.status == "pending" and tr is not None:
            by_text.setdefault(normalize_key(seg.text), tr)

    apply_flags = _load_apply_flags(apply_report_path)
    state_flags: dict[str, list[str]] = {}
    if state_log_path is not None and Path(state_log_path).is_file():
        for sid, rec in SegmentStateLog(Path(state_log_path)).latest_states().items():
            if rec.get("state") == "flagged" and rec.get("reason"):
                state_flags[sid] = [r.strip() for r in str(rec["reason"]).split(",") if r.strip()]

    fuzzy_ids: set[str] = {
        str(item["id"])
        for item in (fuzzy_suggestions or [])
        if isinstance(item, dict) and item.get("id")
    }

    flagged_rows: list[tuple[Segment, str, list[str]]] = []
    unflagged_pending: list[tuple[Segment, str]] = []

    for seg in segments:
        flags: list[str] = list(seg.style.get("review_flags") or [])
        flags.extend(apply_flags.get(seg.id, []))
        flags.extend(state_flags.get(seg.id, []))
        if seg.id in fuzzy_ids:
            flags.append("fuzzy_tm_suggestion")

        tr = translations.get(seg.id)
        if tr is None and seg.status == "pending":
            tr = by_text.get(normalize_key(seg.text))
            if tr is None:
                flags.append("missing_translation")

        dedup_flags = list(dict.fromkeys(str(f) for f in flags if str(f).strip()))
        if seg.status == "skip" and not dedup_flags:
            continue

        tr_display = strip_tokens(restore(tr, seg.protect)) if tr is not None else ""
        if dedup_flags:
            flagged_rows.append((seg, tr_display, dedup_flags))
        else:
            unflagged_pending.append((seg, tr_display))

    total_pending = sum(1 for s in segments if s.status == "pending")
    sample_target = max(min_sample, math.ceil(total_pending * sample_ratio)) if total_pending else 0
    sampled_segs = _stratified_sample([s for s, _ in unflagged_pending], sample_target)
    tr_by_id = {s.id: tr_disp for s, tr_disp in unflagged_pending}

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(REVIEW_CSV_COLUMNS)

    for seg, tr_disp, flags in flagged_rows:
        writer.writerow(
            [
                seg.id,
                _format_segment_location(seg),
                strip_tokens(restore(seg.text, seg.protect)),
                tr_disp,
                "; ".join(flags),
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )

    for seg in sampled_segs:
        writer.writerow(
            [
                seg.id,
                _format_segment_location(seg),
                strip_tokens(restore(seg.text, seg.protect)),
                tr_by_id.get(seg.id, ""),
                "",
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )

    write_new_text(out_path, buf.getvalue())
    total_rows = len(flagged_rows) + len(sampled_segs)
    return out_path, total_rows, len(flagged_rows)
