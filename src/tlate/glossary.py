"""Glossary & Voice Bible parsing, multi-script candidate scanning, and compliance checks.

Glossary Markdown format (same as skills/tlate/assets/glossary-template.md):
    ## Glossary               table rows: | Source | Target | Notes |  (alternatives separated by "/")
    ## Forbidden translations bullets:    - wrong → right (or ->)
    ## Do not translate       bullets:    - term kept untranslated

Voice Bible Markdown format (separated voice-bible.md or optional combined inside glossary.md):
    ## Style & Register       bullets:    - Key: Value
    ## Characters / Voices    table rows: | Character / Voice | Role | Register | Pronouns | Speech Style | Avoid |
    ## Linguistic Brief       bullets:    - Key: Value
"""

from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tlate.errors import InputError, UsageError
from tlate.languages import LANGUAGE_PROFILES, normalize_lang, profile_for

_EXPLICIT_SRC_HEADERS = {"en", "english", "source", "src"}
_SRC_HEADER_CANDIDATES = _EXPLICIT_SRC_HEADERS | {"auto"}
_TGT_HEADER_CANDIDATES = {"target", "tgt"}

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_PLACEHOLDER_CELL_RE = re.compile(r"^<[^<>]+>$")

# CJK & Southeast/South Asian no-space scripts
_KANA_RE = re.compile(r"[\u3040-\u30FF\u31F0-\u31FF\uFF65-\uFF9F]")
_KATAKANA_RE = re.compile(r"[ァ-ヶー・]{2,}")
_HAN_RUN_RE = re.compile(r"[\u4E00-\u9FFF]{2,}")
_CJK_BRACKET_PATTERNS = (
    re.compile(r"「([^「」\n]{1,30})」"),
    re.compile(r"『([^『』\n]{1,30})』"),
    re.compile(r"《([^《》\n]{1,30})》"),
    re.compile(r"【([^【】\n]{1,30})】"),
    re.compile(r"〈([^〈〉\n]{1,30})〉"),
    re.compile(r"〔([^〔〕\n]{1,30})〕"),
)
_CJK_FUNCTION_CHARS = frozenset(
    "的了在是和与这那也都就不把被有为对将并或而及以之其于乃"
)
_HANGUL_WORD_RE = re.compile(r"[\uAC00-\uD7AF]{2,}")
_CYRILLIC_CAP_PHRASE_RE = re.compile(
    r"(?<!\w)[А-ЯЁ][а-яА-ЯёЁ'-]+(?:\s+[А-ЯЁ][а-яА-ЯёЁ'-]+)+"
)
_CYRILLIC_WORD_RE = re.compile(r"[А-ЯЁа-яё][А-ЯЁа-яё'-]{2,}")
_ARABIC_WORD_RE = re.compile(r"[\u0621-\u064A\u066E-\u06D3\u064B-\u065F\u0670]{2,}")
_DEVANAGARI_WORD_RE = re.compile(r"[\u0900-\u097F]{2,}")
_GREEK_WORD_RE = re.compile(r"[\u0370-\u03FF]{3,}")
_HEBREW_WORD_RE = re.compile(r"[\u0590-\u05FF]{2,}")
_THAI_RUN_RE = re.compile(r"[\u0E00-\u0E7F]{3,}")
_LAO_RUN_RE = re.compile(r"[\u0E80-\u0EFF]{3,}")
_KHMER_RUN_RE = re.compile(r"[\u1780-\u17FF]{3,}")
_MYANMAR_RUN_RE = re.compile(r"[\u1000-\u109F]{3,}")
_TIBETAN_RUN_RE = re.compile(r"[\u0F00-\u0FFF]{3,}")


def _is_no_space_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        (0x3400 <= cp <= 0x4DBF)
        or (0x4E00 <= cp <= 0x9FFF)
        or (0xF900 <= cp <= 0xFAFF)
        or (0x20000 <= cp <= 0x2EBEF)
        or (0x3040 <= cp <= 0x309F)
        or (0x30A0 <= cp <= 0x30FF)
        or (0x31F0 <= cp <= 0x31FF)
        or (0xFF65 <= cp <= 0xFF9F)
        or (0x0E00 <= cp <= 0x0E7F)
        or (0x0E80 <= cp <= 0x0EFF)
        or (0x0F00 <= cp <= 0x0FFF)
        or (0x1000 <= cp <= 0x109F)
        or (0xAA60 <= cp <= 0xAA7F)
        or (0x1780 <= cp <= 0x17FF)
        or (0x19E0 <= cp <= 0x19FF)
    )


def _has_no_space_script(text: str) -> bool:
    return any(_is_no_space_char(ch) for ch in text)


def _is_placeholder(val: str) -> bool:
    s = val.strip()
    return not s or bool(_PLACEHOLDER_CELL_RE.match(s))


def _split_character_name_aliases(raw_name: str, extra_aliases: str = "") -> tuple[str, list[str]]:
    aliases: list[str] = []
    name = raw_name.strip()
    m = re.match(r"^(.+?)\s*\(([^()]+)\)\s*$", name)
    if m:
        name = m.group(1).strip()
        for part in re.split(r"[,/]", m.group(2)):
            p = part.strip()
            if p and not _is_placeholder(p):
                aliases.append(p)
    if "/" in name:
        parts = [p.strip() for p in name.split("/") if p.strip() and not _is_placeholder(p)]
        if parts:
            name = parts[0]
            aliases.extend(parts[1:])
    if extra_aliases:
        for part in re.split(r"[,/]", extra_aliases):
            p = part.strip()
            if p and not _is_placeholder(p):
                aliases.append(p)
    deduped: list[str] = []
    seen = {name.lower()}
    for a in aliases:
        if a.lower() not in seen:
            seen.add(a.lower())
            deduped.append(a)
    return name, deduped


def _is_lang_header(cell: str) -> bool:
    low = cell.strip().lower()
    if any(p.name.lower() == low for p in LANGUAGE_PROFILES.values()):
        return True
    try:
        normalize_lang(cell, allow_auto=True)
        return True
    except UsageError:
        return False


def _is_glossary_header_row(c0: str, c1: str) -> bool:
    l0, l1 = c0.strip().lower(), c1.strip().lower()
    if l0 in _EXPLICIT_SRC_HEADERS:
        return True
    return (l0 in _SRC_HEADER_CANDIDATES or _is_lang_header(c0)) and (
        l1 in _TGT_HEADER_CANDIDATES or _is_lang_header(c1)
    )


@dataclass
class Glossary:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    forbidden: list[tuple[str, str]] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)


@dataclass
class VoiceProfile:
    name: str
    role: str = ""
    register: str = ""
    pronouns: str = ""
    speech_style: str = ""
    avoid: str = ""
    aliases: list[str] = field(default_factory=list)

    def all_names(self) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in (self.name, *self.aliases):
            clean = raw.strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append(clean)
        return out

    def to_compact_dict(self) -> dict:
        data: dict = {"name": self.name}
        if self.role:
            data["role"] = self.role
        if self.register:
            data["register"] = self.register
        if self.pronouns:
            data["pronouns"] = self.pronouns
        if self.speech_style:
            data["speech_style"] = self.speech_style
        if self.avoid:
            data["avoid"] = self.avoid
        if self.aliases:
            data["aliases"] = list(self.aliases)
        return data


@dataclass
class VoiceBible:
    style_register: dict[str, str] = field(default_factory=dict)
    style_notes: list[str] = field(default_factory=list)
    characters: list[VoiceProfile] = field(default_factory=list)
    linguistic_brief: dict[str, str] = field(default_factory=dict)
    linguistic_notes: list[str] = field(default_factory=list)
    source_path: str | None = None

    @property
    def is_empty(self) -> bool:
        return not (
            self.style_register
            or self.style_notes
            or self.characters
            or self.linguistic_brief
            or self.linguistic_notes
        )


def parse_glossary(path: Path) -> Glossary:
    g = Glossary()
    section = ""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            section = line.lower()
            continue
        stripped = line.strip()
        if "forbidden" in section:
            m = re.match(r"[-*]\s*(.+?)\s*(?:→|->)\s*(.+)", stripped)
            if m:
                g.forbidden.append((m.group(1).strip(" `\"'"), m.group(2).strip(" `\"'")))
        elif any(k in section for k in ("excluded", "do not translate")):
            m = re.match(r"[-*]\s*(.+)", stripped)
            if m and not m.group(1).startswith("<"):
                g.excluded.append(m.group(1).strip(" `\"'"))
        elif "glossary" in section and stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 2 and cells[0] and not set(cells[0]) <= set("-: "):
                if _is_glossary_header_row(cells[0], cells[1]):
                    continue
                g.pairs.append((cells[0], cells[1]))
    return g


def _voice_section_kind(heading_line: str) -> str:
    heading = heading_line.lstrip("#").strip().lower()
    if ("style" in heading and "register" in heading) or heading in {
        "style",
        "register",
        "tone",
        "style & register",
        "style and register",
    }:
        return "style"
    if "character" in heading or "voice" in heading:
        return "characters"
    if "linguistic" in heading or "brief" in heading:
        return "brief"
    return ""


def _map_voice_columns(header_cells: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, raw in enumerate(header_cells):
        h = raw.strip().lower()
        if "name" not in mapping and any(k in h for k in ("character", "voice", "speaker", "name")):
            mapping["name"] = idx
        elif "role" not in mapping and "role" in h:
            mapping["role"] = idx
        elif "register" not in mapping and ("register" in h or "formality" in h):
            mapping["register"] = idx
        elif "pronouns" not in mapping and ("pronoun" in h or "address" in h):
            mapping["pronouns"] = idx
        elif "speech_style" not in mapping and any(k in h for k in ("speech", "style", "habit", "tone")):
            mapping["speech_style"] = idx
        elif "avoid" not in mapping and ("avoid" in h or "forbidden" in h):
            mapping["avoid"] = idx
        elif "aliases" not in mapping and "alias" in h:
            mapping["aliases"] = idx
    return mapping


def _table_cell(
    cells: list[str],
    col_map: dict[str, int] | None,
    field_name: str,
    default_idx: int | None,
) -> str:
    idx = col_map.get(field_name) if col_map is not None else default_idx
    if idx is None or idx >= len(cells):
        return ""
    raw = cells[idx].strip()
    return "" if _is_placeholder(raw) else raw


_KEY_VAL_BULLET_RE = re.compile(
    r"^(?:\*\*([^*:]+?):\*\*|\*\*([^*:]+?)\*\*\s*:|([^:]+?)\s*:)\s*(.*)$"
)


def parse_voice_bible(path: Path) -> VoiceBible:
    """Parse a separated ``voice-bible.md`` or combined ``glossary.md`` into ``VoiceBible``."""
    vb = VoiceBible(source_path=str(path))
    cleaned = _HTML_COMMENT_RE.sub("", Path(path).read_text(encoding="utf-8"))
    section = ""
    col_map: dict[str, int] | None = None
    cur_card: VoiceProfile | None = None

    def _flush_card() -> None:
        nonlocal cur_card
        if cur_card is not None:
            vb.characters.append(cur_card)
            cur_card = None

    for line in cleaned.splitlines():
        if line.startswith("#"):
            hashes = len(line) - len(line.lstrip("#"))
            heading_kind = _voice_section_kind(line)
            if hashes >= 3 and section == "characters" and not heading_kind:
                _flush_card()
                raw_name = line.lstrip("#").strip()
                if raw_name and not _is_placeholder(raw_name):
                    cname, aliases = _split_character_name_aliases(raw_name)
                    if cname:
                        cur_card = VoiceProfile(name=cname, aliases=aliases)
                continue
            _flush_card()
            section = heading_kind
            col_map = None
            continue
        if not section:
            continue
        stripped = line.strip()
        if not stripped:
            continue

        if section in ("style", "brief"):
            bm = re.match(r"^[-*]\s+(.+)$", stripped)
            if not bm:
                continue
            content = bm.group(1).strip()
            km = _KEY_VAL_BULLET_RE.match(content)
            if km:
                key = (km.group(1) or km.group(2) or km.group(3)).strip(" *`")
                val = km.group(4).strip()
                if key and not _is_placeholder(val):
                    target_dict = vb.style_register if section == "style" else vb.linguistic_brief
                    target_dict[key] = val
            elif not _is_placeholder(content):
                target_notes = vb.style_notes if section == "style" else vb.linguistic_notes
                target_notes.append(content)
            continue

        if section == "characters":
            if cur_card is not None:
                bm = re.match(r"^[-*]\s+(.+)$", stripped)
                if bm:
                    km = _KEY_VAL_BULLET_RE.match(bm.group(1).strip())
                    if km:
                        field_key = (km.group(1) or km.group(2) or km.group(3)).strip(" *`").lower()
                        val = km.group(4).strip()
                        if val and not _is_placeholder(val):
                            if "alias" in field_key:
                                extra = [a.strip() for a in re.split(r"[,;/]+", val) if a.strip()]
                                cur_card.aliases = list(dict.fromkeys([*cur_card.aliases, *extra]))
                            elif "role" in field_key:
                                cur_card.role = val
                            elif "register" in field_key or "formality" in field_key:
                                cur_card.register = val
                            elif "pronoun" in field_key or "address" in field_key:
                                cur_card.pronouns = val
                            elif "avoid" in field_key or "forbidden" in field_key:
                                cur_card.avoid = val
                            elif any(k in field_key for k in ("speech", "style", "habit", "tone", "quirk")):
                                cur_card.speech_style = (
                                    f"{cur_card.speech_style}; {val}".strip("; ")
                                    if cur_card.speech_style
                                    else val
                                )
                        continue
            if stripped.startswith("|"):
                _flush_card()
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if not cells:
                    continue
                if all(set(c) <= set("-: ") for c in cells) and any("-" in c for c in cells):
                    continue
                first_low = cells[0].lower()
                if col_map is None and any(k in first_low for k in ("character", "voice", "speaker", "name")):
                    col_map = _map_voice_columns(cells)
                    continue

                raw_name = _table_cell(cells, col_map, "name", 0)
                if not raw_name:
                    continue
                cname, aliases = _split_character_name_aliases(
                    raw_name,
                    _table_cell(cells, col_map, "aliases", None),
                )
                if not cname:
                    continue
                vb.characters.append(
                    VoiceProfile(
                        name=cname,
                        role=_table_cell(cells, col_map, "role", 1),
                        register=_table_cell(cells, col_map, "register", 2),
                        pronouns=_table_cell(cells, col_map, "pronouns", 3),
                        speech_style=_table_cell(cells, col_map, "speech_style", 4),
                        avoid=_table_cell(cells, col_map, "avoid", 5),
                        aliases=aliases,
                    )
                )
            else:
                bm = re.match(r"^[-*]\s+(.+)$", stripped)
                if bm:
                    km = _KEY_VAL_BULLET_RE.match(bm.group(1).strip())
                    if km:
                        raw_name = (km.group(1) or km.group(2) or km.group(3)).strip(" *`")
                        desc = km.group(4).strip()
                        if raw_name and not _is_placeholder(raw_name):
                            cname, aliases = _split_character_name_aliases(raw_name)
                            if cname:
                                vb.characters.append(
                                    VoiceProfile(
                                        name=cname,
                                        speech_style="" if _is_placeholder(desc) else desc,
                                        aliases=aliases,
                                    )
                                )
    _flush_card()
    return vb


def load_voice_bible(
    voice_bible_path: Path | None = None,
    *,
    glossary_path: Path | None = None,
    result_dir: Path | None = None,
) -> VoiceBible | None:
    """Load VoiceBible: explicit ``--voice-bible`` > auto ``voice-bible.md`` > combined ``glossary.md``."""
    if voice_bible_path is not None:
        vp = Path(voice_bible_path)
        if not vp.is_file():
            raise InputError(f"voice bible file not found: {vp}")
        return parse_voice_bible(vp)

    candidates: list[Path] = []
    if glossary_path is not None:
        candidates.append(Path(glossary_path).parent / "voice-bible.md")
    if result_dir is not None:
        candidates.append(Path(result_dir) / "voice-bible.md")
    for cand in candidates:
        if cand.is_file():
            return parse_voice_bible(cand)

    if glossary_path is not None and Path(glossary_path).is_file():
        vb = parse_voice_bible(Path(glossary_path))
        if not vb.is_empty:
            return vb
    return None


def count_term(term: str, text: str) -> int:
    """Script-aware term occurrence count (word boundaries for spaced scripts; substring for no-space scripts)."""
    if not term or not text:
        return 0
    t_low = term.lower()
    txt_low = text.lower()
    if _has_no_space_script(t_low):
        left = r"(?<![a-z0-9_])" if t_low[0].isascii() and (t_low[0].isalnum() or t_low[0] == "_") else ""
        right = r"(?![a-z0-9_])" if t_low[-1].isascii() and (t_low[-1].isalnum() or t_low[-1] == "_") else ""
        return len(re.findall(f"{left}{re.escape(t_low)}{right}", txt_low))
    return len(re.findall(rf"(?<!\w){re.escape(t_low)}(?!\w)", txt_low))


def _add_spaced_script_candidates(
    text: str,
    word_re: re.Pattern[str],
    stopwords: frozenset[str],
    counts: Counter[str],
) -> None:
    words = [w.lower() for w in word_re.findall(text) if w.lower() not in stopwords]
    for w in words:
        if len(w) >= 4:
            counts[w] += 1
    for a, b in zip(words, words[1:]):
        counts[f"{a} {b}"] += 1


def _extract_shared_nospace_runs(
    runs: list[str],
    stopwords: frozenset[str],
    counts: Counter[str],
) -> None:
    """Extract repeated substrings from unspaced Thai/Lao/Khmer/Myanmar/Tibetan runs."""
    if not runs:
        return
    for r in runs:
        if 3 <= len(r) <= 24 and r not in stopwords:
            counts[r] += 1
    unique_runs = list(dict.fromkeys(r for r in runs if len(r) >= 6))
    if len(unique_runs) < 2:
        return
    seed_index: dict[str, list[int]] = defaultdict(list)
    for idx, r in enumerate(unique_runs):
        seen_seeds: set[str] = set()
        for pos in range(0, min(len(r) - 3, 80)):
            seed = r[pos : pos + 4]
            if seed not in seen_seeds:
                seen_seeds.add(seed)
                seed_index[seed].append(idx)
    candidate_substrings: set[str] = set()
    compared_pairs: set[tuple[int, int]] = set()
    for idxs in seed_index.values():
        if len(idxs) < 2:
            continue
        for i_pos, a_idx in enumerate(idxs[:8]):
            for b_idx in idxs[i_pos + 1 : 9]:
                pair = (a_idx, b_idx)
                if pair in compared_pairs:
                    continue
                compared_pairs.add(pair)
                ra, rb = unique_runs[a_idx], unique_runs[b_idx]
                for block in difflib.SequenceMatcher(None, ra, rb, autojunk=False).get_matching_blocks():
                    if block.size >= 4:
                        sub = ra[block.a : block.a + min(block.size, 32)]
                        if sub not in stopwords and sub not in counts:
                            candidate_substrings.add(sub)
    for sub in candidate_substrings:
        total = sum(r.count(sub) for r in runs)
        if total >= 2:
            counts[sub] = max(counts[sub], total)


def scan_candidates(
    texts: Iterable[str],
    top: int = 40,
    min_count: int = 2,
    *,
    source_lang: str = "auto",
) -> list[tuple[str, int]]:
    """Extract multi-script term candidates (Latin, Japanese, Chinese, Korean, Arabic, Cyrillic, Thai, etc.)."""
    stopwords: frozenset[str] = frozenset()
    if source_lang != "auto":
        prof = profile_for(normalize_lang(source_lang, allow_auto=True))
        stopwords = prof.stopwords
    elif "en" in LANGUAGE_PROFILES:
        stopwords = LANGUAGE_PROFILES["en"].stopwords

    src_low = source_lang.lower()
    counts: Counter[str] = Counter()
    han_ngrams: set[str] = set()
    nospace_runs: list[list[str]] = [[] for _ in range(5)]
    nospace_res = (_THAI_RUN_RE, _LAO_RUN_RE, _KHMER_RUN_RE, _MYANMAR_RUN_RE, _TIBETAN_RUN_RE)
    cap_phrase = re.compile(r"\b[A-Z][\w'-]+(?:\s+(?:of|and|for|the|[A-Z][\w'-]+))*\s+[A-Z][\w'-]+\b")
    acronym = re.compile(r"\b[A-Z]{2,}[0-9]*\b")
    word = re.compile(r"[A-Za-z][A-Za-z'-]+")

    for t in texts:
        # 1. Latin phrases, acronyms, content bigrams
        for m in cap_phrase.finditer(t):
            counts[m.group(0)] += 1
        for m in acronym.finditer(t):
            counts[m.group(0)] += 1
        words = [w.lower() for w in word.findall(t)]
        for a, b in zip(words, words[1:]):
            if a not in stopwords and b not in stopwords and len(a) > 2 and len(b) > 2:
                counts[f"{a} {b}"] += 1

        # 2. CJK bracketed titles / terms (「…」, 『…』, 《…》, 【…】)
        for pat in _CJK_BRACKET_PATTERNS:
            for m in pat.finditer(t):
                inner = m.group(1).strip()
                if inner and (len(inner) >= 2 or _has_no_space_script(inner)):
                    counts[inner] += 1

        # 3. Japanese Katakana loanwords / named terms
        for m in _KATAKANA_RE.finditer(t):
            tok = m.group(0).strip("ー・")
            if len(tok) >= 2 and tok not in stopwords:
                counts[tok] += 1

        # 4. CJK Han compounds (Japanese Kanji runs vs Chinese n-grams)
        is_japanese_text = src_low.startswith("ja") or bool(_KANA_RE.search(t))
        for m in _HAN_RUN_RE.finditer(t):
            run = m.group(0)
            if is_japanese_text and 2 <= len(run) <= 8:
                if run not in stopwords:
                    counts[run] += 1
                continue
            max_n = min(4, len(run))
            for n in range(2, max_n + 1):
                for idx in range(len(run) - n + 1):
                    gram = run[idx : idx + n]
                    if gram in stopwords:
                        continue
                    if gram[0] in _CJK_FUNCTION_CHARS or gram[-1] in _CJK_FUNCTION_CHARS:
                        continue
                    counts[gram] += 1
                    han_ngrams.add(gram)

        # 5. Korean Hangul words and bigrams
        hangul_words = [w for w in _HANGUL_WORD_RE.findall(t) if w not in stopwords]
        for hw in hangul_words:
            counts[hw] += 1
        for a, b in zip(hangul_words, hangul_words[1:]):
            counts[f"{a} {b}"] += 1

        # 6. Cyrillic capitalized phrases and words/bigrams
        for m in _CYRILLIC_CAP_PHRASE_RE.finditer(t):
            counts[m.group(0)] += 1
        _add_spaced_script_candidates(t, _CYRILLIC_WORD_RE, stopwords, counts)

        # 7. Arabic, Devanagari, Greek, Hebrew
        _add_spaced_script_candidates(t, _ARABIC_WORD_RE, stopwords, counts)
        _add_spaced_script_candidates(t, _DEVANAGARI_WORD_RE, stopwords, counts)
        _add_spaced_script_candidates(t, _GREEK_WORD_RE, stopwords, counts)
        _add_spaced_script_candidates(t, _HEBREW_WORD_RE, stopwords, counts)

        # 8. Southeast Asian & Tibetan no-space script runs
        for bucket, run_re in zip(nospace_runs, nospace_res):
            for m in run_re.finditer(t):
                tok = m.group(0).strip()
                if len(tok) >= 3:
                    bucket.append(tok)

    for bucket in nospace_runs:
        _extract_shared_nospace_runs(bucket, stopwords, counts)

    # Prune shorter Han n-grams that are strict substrings of a longer Han n-gram with the exact same count
    frequent_han = [k for k in han_ngrams if counts[k] >= min_count]
    for short_gram in frequent_han:
        cnt = counts[short_gram]
        if any(
            len(long_gram) > len(short_gram) and short_gram in long_gram and counts[long_gram] == cnt
            for long_gram in frequent_han
        ):
            del counts[short_gram]

    return [(k, v) for k, v in counts.most_common() if v >= min_count][:top]


def check_pairs(glossary: Glossary, items: Iterable[tuple[str, str, str]]) -> list[str]:
    """items: (segment_id, source_text, translated_text). Returns issue strings."""
    issues: list[str] = []
    for sid, src, tgt in items:
        for bad, good in glossary.forbidden:
            if count_term(bad, tgt):
                issues.append(f'ERROR {sid}: forbidden translation "{bad}" (use "{good}")')
        for src_term, tgt_term in glossary.pairs:
            alts = [a.strip() for a in tgt_term.split("/") if a.strip()]
            if count_term(src_term, src) and not any(count_term(a, tgt) for a in alts):
                issues.append(f'WARN {sid}: source term "{src_term}" missing target "{tgt_term}"')
    return issues
