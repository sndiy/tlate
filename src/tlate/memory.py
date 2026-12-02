"""Translation memory (append-only JSONL), structure-aware batching, pilot sampling, and cost preview."""

from __future__ import annotations

import difflib
import json
import math
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tlate.errors import UsageError
from tlate.glossary import Glossary, VoiceBible, count_term
from tlate.languages import normalize_lang, output_token_ratio, profile_for
from tlate.protect import strip_tokens
from tlate.safety import append_jsonl
from tlate.segments import Segment

PER_SEGMENT_OVERHEAD = 12  # {"id": ..., "text": ...} JSON scaffolding + id
COMPACT_SEGMENT_OVERHEAD = 6  # {"i": ..., "t": ...} compact wire scaffolding
WIRE_FORMATS = ("jsonl", "compact")
MAX_CONTEXT_CHARS = 240
CHARS_PER_TOKEN = 4.0  # rough heuristic for Latin-script text; documented as an estimate
OUTPUT_RATIO = 1.20  # default output-to-input token ratio when pair ratio is unspecified
ESTIMATE_NOTE = "Approximate token estimate (~4 chars/token Latin heuristic); actual LLM tokenizer counts vary."


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def normalize_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _wire_overhead(wire_format: str) -> int:
    if wire_format == "jsonl":
        return PER_SEGMENT_OVERHEAD
    if wire_format == "compact":
        return COMPACT_SEGMENT_OVERHEAD
    raise UsageError(f"unsupported wire_format {wire_format!r}; expected one of {WIRE_FORMATS}")


class TranslationMemory:
    """Exact-match memory keyed by the masked source text. Stored as append-only JSONL."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self._mem: dict[str, str] = {}
        self._orig_src: dict[str, str] = {}
        if self.path and self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    key = normalize_key(d["src"])
                    self._mem[key] = d["tgt"]
                    self._orig_src[key] = d["src"]

    def __len__(self) -> int:
        return len(self._mem)

    def get(self, src: str) -> str | None:
        return self._mem.get(normalize_key(src))

    def fuzzy_match(self, src: str, threshold: float = 0.85) -> tuple[str, str, float] | None:
        """Return ``(matched_src, tgt, similarity)`` for the closest TM entry >= ``threshold``."""
        query = normalize_key(src)
        if not query or not self._mem:
            return None
        best_key: str | None = None
        best_ratio = 0.0
        for key in self._mem:
            ratio = difflib.SequenceMatcher(None, query, key).ratio()
            if ratio >= threshold and ratio > best_ratio:
                best_ratio = ratio
                best_key = key
        if best_key is None:
            return None
        return (self._orig_src.get(best_key, best_key), self._mem[best_key], round(best_ratio, 4))

    def add_many(self, pairs: list[tuple[str, str]]) -> int:
        added = 0
        for src, tgt in pairs:
            key = normalize_key(src)
            if self._mem.get(key) == tgt:
                continue
            self._mem[key] = tgt
            self._orig_src[key] = src
            if self.path:
                append_jsonl(self.path, {"src": src, "tgt": tgt, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
            added += 1
        return added


@dataclass
class BatchPlan:
    batches: list[list[Segment]]
    tm_hits: dict[str, str]
    already_done: int
    duplicates: int
    pending_total: int
    output_ratio: float = OUTPUT_RATIO
    wire_format: str = "jsonl"
    wire_overhead_tokens: int = 0
    batch_contexts: list[list[dict]] = field(default_factory=list)
    context_tokens: int = 0
    batch_glossaries: list[dict] = field(default_factory=list)
    glossary_tokens: int = 0
    batch_voices: list[list[dict]] = field(default_factory=list)
    voice_tokens: int = 0
    fuzzy_suggestions: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        per_seg = _wire_overhead(self.wire_format)
        if self.wire_overhead_tokens == 0 and self.batches:
            self.wire_overhead_tokens = sum(per_seg for b in self.batches for _ in b)

    @property
    def input_tokens(self) -> int:
        return sum(estimate_tokens(s.text) for b in self.batches for s in b) + self.wire_overhead_tokens

    @property
    def output_tokens(self) -> int:
        return math.ceil(sum(estimate_tokens(s.text) for b in self.batches for s in b) * self.output_ratio)


def _truncate_context(text: str, max_chars: int = MAX_CONTEXT_CHARS) -> str:
    cleaned = re.sub(r"\s+", " ", text.strip())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."


def _collect_table_run(todo: list[Segment], start: int) -> list[Segment]:
    table_key = todo[start].loc.get("table")
    run: list[Segment] = [todo[start]]
    j = start + 1
    while j < len(todo) and todo[j].type == "table_cell" and todo[j].loc.get("table") == table_key:
        run.append(todo[j])
        j += 1
    return run


def _build_atomic_units(todo: list[Segment], max_tokens: int, overhead: int) -> list[list[Segment]]:
    def cost(seg: Segment) -> int:
        return estimate_tokens(seg.text) + overhead

    units: list[list[Segment]] = []
    i = 0
    n = len(todo)
    while i < n:
        cur = todo[i]
        if cur.type == "table_cell":
            run = _collect_table_run(todo, i)
            if sum(cost(s) for s in run) <= max_tokens:
                units.append(run)
            else:
                for cell in run:
                    units.append([cell])
            i += len(run)
            continue

        if cur.type == "heading" and i + 1 < n and todo[i + 1].type != "heading":
            nxt = todo[i + 1]
            if nxt.type == "table_cell":
                run = _collect_table_run(todo, i + 1)
                if cost(cur) + sum(cost(s) for s in run) <= max_tokens:
                    units.append([cur, *run])
                    i += 1 + len(run)
                    continue
            elif cost(cur) + cost(nxt) <= max_tokens:
                units.append([cur, nxt])
                i += 2
                continue

        units.append([cur])
        i += 1
    return units


def _collect_batch_context(
    batch: list[Segment],
    segments: list[Segment],
    seg_index_by_id: dict[str, int],
    context_segments: int,
) -> list[dict]:
    if context_segments <= 0 or not batch:
        return []
    first_idx = seg_index_by_id.get(batch[0].id, 0)
    batch_ids = {s.id for s in batch}

    preceding: list[Segment] = []
    for idx in range(first_idx - 1, -1, -1):
        cand = segments[idx]
        if cand.id in batch_ids or cand.status == "skip" or not cand.text.strip():
            continue
        preceding.append(cand)
        if len(preceding) >= context_segments:
            break
    preceding.reverse()

    has_heading = any(s.type == "heading" for s in batch) or any(s.type == "heading" for s in preceding)
    if not has_heading:
        preceding_ids = {s.id for s in preceding}
        for idx in range(first_idx - 1, -1, -1):
            cand = segments[idx]
            if (
                cand.type == "heading"
                and cand.id not in batch_ids
                and cand.id not in preceding_ids
                and cand.text.strip()
            ):
                preceding.insert(0, cand)
                break

    return [
        {"id": s.id, "text": _truncate_context(s.text), "do_not_translate": True}
        for s in preceding
    ]


def _batch_glossary_entry(batch: list[Segment], glossary: Glossary) -> tuple[dict, int]:
    batch_text = "\n".join(strip_tokens(s.text) for s in batch)
    matched_pairs: list[tuple[str, str]] = []
    matched_target_alts: list[str] = []
    for src_term, tgt_term in glossary.pairs:
        if count_term(src_term, batch_text) > 0:
            matched_pairs.append((src_term, tgt_term))
            matched_target_alts.extend(a.strip() for a in tgt_term.split("/") if a.strip())

    matched_forbidden: list[tuple[str, str]] = []
    for bad, good in glossary.forbidden:
        if (
            count_term(bad, batch_text) > 0
            or count_term(good, batch_text) > 0
            or any(alt.lower() == good.lower() or count_term(alt, good) > 0 for alt in matched_target_alts)
        ):
            matched_forbidden.append((bad, good))

    matched_excluded = [term for term in glossary.excluded if count_term(term, batch_text) > 0]
    entry: dict = {
        "pairs": [[src, tgt] for src, tgt in matched_pairs],
        "forbidden": [[bad, good] for bad, good in matched_forbidden],
    }
    if matched_excluded:
        entry["excluded"] = matched_excluded
    tokens = estimate_tokens(json.dumps(entry, ensure_ascii=False)) if (
        matched_pairs or matched_forbidden or matched_excluded
    ) else 0
    return entry, tokens


def _batch_voice_entry(batch: list[Segment], voice_bible: VoiceBible) -> tuple[list[dict], int]:
    speakers = {
        str(s.style["speaker"]).strip().lower()
        for s in batch
        if isinstance(s.style, dict) and str(s.style.get("speaker") or "").strip()
    }
    batch_text = "\n".join(strip_tokens(s.text) for s in batch)
    matched: list[dict] = []
    for vp in voice_bible.characters:
        names = vp.all_names()
        if any(n.lower() in speakers for n in names) or any(count_term(n, batch_text) > 0 for n in names):
            matched.append(vp.to_compact_dict())
    tokens = estimate_tokens(json.dumps(matched, ensure_ascii=False)) if matched else 0
    return matched, tokens


def plan_batches(
    segments: list[Segment],
    done: dict[str, str],
    tm: TranslationMemory | None,
    max_tokens: int,
    output_ratio: float | None = None,
    *,
    structure_aware: bool = True,
    context_segments: int = 1,
    glossary: Glossary | None = None,
    voice_bible: VoiceBible | None = None,
    fuzzy_tm: bool = False,
    fuzzy_threshold: float = 0.85,
    wire_format: str = "jsonl",
) -> BatchPlan:
    """Pending segments minus already translated, minus TM hits, deduplicated, split by budget."""
    overhead = _wire_overhead(wire_format)
    pending = [s for s in segments if s.status == "pending"]
    todo: list[Segment] = []
    tm_hits: dict[str, str] = {}
    seen_text: set[str] = set()
    already = dups = 0
    for s in pending:
        if s.id in done:
            already += 1
            continue
        hit = tm.get(s.text) if tm else None
        if hit is not None:
            tm_hits[s.id] = hit
            continue
        key = normalize_key(s.text)
        if key in seen_text:
            dups += 1  # apply() propagates the translation to identical source texts
            continue
        seen_text.add(key)
        todo.append(s)

    units = _build_atomic_units(todo, max_tokens, overhead) if structure_aware else [[s] for s in todo]
    batches: list[list[Segment]] = []
    cur: list[Segment] = []
    cur_tokens = 0
    for unit in units:
        unit_cost = sum(estimate_tokens(s.text) + overhead for s in unit)
        if cur and cur_tokens + unit_cost > max_tokens:
            batches.append(cur)
            cur, cur_tokens = [], 0
        cur.extend(unit)
        cur_tokens += unit_cost
    if cur:
        batches.append(cur)

    if context_segments > 0 and batches:
        seg_index_by_id = {s.id: idx for idx, s in enumerate(segments)}
        batch_contexts = [
            _collect_batch_context(batch, segments, seg_index_by_id, context_segments)
            for batch in batches
        ]
        context_tokens = sum(
            estimate_tokens(json.dumps(item, ensure_ascii=False))
            for ctx in batch_contexts
            for item in ctx
        )
    else:
        batch_contexts = [[] for _ in batches]
        context_tokens = 0

    batch_glossaries: list[dict] = []
    glossary_tokens = 0
    if glossary is not None:
        for batch in batches:
            entry, toks = _batch_glossary_entry(batch, glossary)
            batch_glossaries.append(entry)
            glossary_tokens += toks

    batch_voices: list[list[dict]] = []
    voice_tokens = 0
    if voice_bible is not None and voice_bible.characters:
        for batch in batches:
            v_entry, v_toks = _batch_voice_entry(batch, voice_bible)
            batch_voices.append(v_entry)
            voice_tokens += v_toks

    fuzzy_suggestions: list[dict] = []
    if fuzzy_tm and tm is not None and len(tm) > 0:
        for s in todo:
            match = tm.fuzzy_match(s.text, threshold=fuzzy_threshold)
            if match is not None:
                matched_src, suggested_tgt, similarity = match
                fuzzy_suggestions.append(
                    {
                        "id": s.id,
                        "matched_src": matched_src,
                        "suggested_tgt": suggested_tgt,
                        "similarity": similarity,
                        "review_required": True,
                    }
                )

    wire_overhead_tokens = sum(overhead for b in batches for _ in b)
    ratio = OUTPUT_RATIO if output_ratio is None else output_ratio
    return BatchPlan(
        batches=batches,
        tm_hits=tm_hits,
        already_done=already,
        duplicates=dups,
        pending_total=len(pending),
        output_ratio=ratio,
        wire_format=wire_format,
        wire_overhead_tokens=wire_overhead_tokens,
        batch_contexts=batch_contexts,
        context_tokens=context_tokens,
        batch_glossaries=batch_glossaries,
        glossary_tokens=glossary_tokens,
        batch_voices=batch_voices,
        voice_tokens=voice_tokens,
        fuzzy_suggestions=fuzzy_suggestions,
    )


def select_pilot_segments(segments: list[Segment], count: int = 10) -> list[Segment]:
    """Sample representative pending segments across document positions, structural types, and speakers."""
    if count <= 0:
        return []
    pending = [s for s in segments if s.status == "pending"]
    if len(pending) <= count:
        return list(pending)

    selected: set[int] = set()

    def _add(idx: int | None) -> None:
        if idx is not None and 0 <= idx < len(pending) and len(selected) < count:
            selected.add(idx)

    _add(0)
    _add(len(pending) // 2)
    _add(len(pending) - 1)
    _add(next((i for i, s in enumerate(pending) if s.type == "heading"), None))
    _add(next((i for i, s in enumerate(pending) if s.type == "table_cell"), None))
    _add(min(range(len(pending)), key=lambda i: (len(pending[i].text), i)))
    _add(max(range(len(pending)), key=lambda i: (len(pending[i].text), -i)))

    # Diversify across distinct style.speaker values when present
    seen_speakers = {
        str(pending[i].style.get("speaker")).strip().lower()
        for i in selected
        if isinstance(pending[i].style, dict) and str(pending[i].style.get("speaker") or "").strip()
    }
    for idx, s in enumerate(pending):
        if len(selected) >= count:
            break
        sp = str(s.style.get("speaker") or "").strip() if isinstance(s.style, dict) else ""
        if sp and sp.lower() not in seen_speakers:
            _add(idx)
            seen_speakers.add(sp.lower())

    if len(selected) < count and count > 1:
        for step in range(count):
            pos = round(step * (len(pending) - 1) / (count - 1))
            _add(pos)
    if len(selected) < count:
        for idx in range(len(pending)):
            _add(idx)
            if len(selected) >= count:
                break

    return [pending[i] for i in sorted(selected)]


def build_cost_preview(
    segments: Iterable[Segment],
    *,
    source_lang: str = "auto",
    target_lang: str,
    max_tokens: int = 1500,
    tm: TranslationMemory | None = None,
    wire_format: str = "jsonl",
) -> dict:
    """Build a token/segment cost preview without modifying any files."""
    overhead = _wire_overhead(wire_format)
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    ratio = output_token_ratio(src_lang, tgt_lang)

    total_count = 0
    pending_count = 0
    skipped_count = 0
    tm_hit_count = 0
    duplicate_count = 0
    chars_pending = 0
    tokens_skipped = 0
    tokens_saved_dedup = 0
    skipped_by_reason: dict[str, int] = {}
    seen_text: set[str] = set()
    todo: list[Segment] = []

    for s in segments:
        total_count += 1
        if s.status != "pending":
            skipped_count += 1
            reason = s.skip_reason or "no_translatable_text"
            skipped_by_reason[reason] = skipped_by_reason.get(reason, 0) + 1
            tokens_skipped += estimate_tokens(s.text)
            continue
        pending_count += 1
        chars_pending += len(s.text)
        if tm is not None and tm.get(s.text) is not None:
            tm_hit_count += 1
            continue
        key = normalize_key(s.text)
        if key in seen_text:
            duplicate_count += 1
            tokens_saved_dedup += estimate_tokens(s.text) + overhead
            continue
        seen_text.add(key)
        todo.append(s)

    plan = plan_batches(
        todo,
        done={},
        tm=None,
        max_tokens=max_tokens,
        output_ratio=ratio,
        context_segments=0,
        wire_format=wire_format,
    )
    return {
        "segments_total": total_count,
        "segments_pending": pending_count,
        "segments_unique_pending": sum(len(b) for b in plan.batches),
        "segments_duplicate_pending": duplicate_count,
        "segments_tm_hits": tm_hit_count,
        "segments_skipped": skipped_count,
        "skipped_by_reason": skipped_by_reason,
        "estimated_input_tokens": plan.input_tokens,
        "estimated_tokens_skipped": tokens_skipped,
        "estimated_tokens_saved_dedup": tokens_saved_dedup,
        "estimated_output_tokens": plan.output_tokens,
        "estimated_batches": len(plan.batches),
        "expansion_ratio": ratio,
        "estimate_note": ESTIMATE_NOTE,
    }


def render_stable_prefix(
    *,
    source_lang: str,
    target_lang: str,
    style_guide_path: str,
    glossary: Glossary | None = None,
    voice_bible: VoiceBible | None = None,
    wire_format: str = "jsonl",
) -> str:
    """Render static session instructions for prompt/context caching across batches."""
    _wire_overhead(wire_format)
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    tgt_prof = profile_for(tgt_lang)
    schema_line = (
        '{"i": "<segment id>", "t": "<translated masked text>"}'
        if wire_format == "compact"
        else '{"id": "<segment id>", "text": "<translated masked text>"}'
    )
    lines = [
        "# Stable Translation Session Prefix",
        "",
        f"- Language pair: `{src_lang}` -> `{tgt_lang}` ({tgt_prof.name})",
        f"- Style guide reference: `{style_guide_path}`",
    ]
    if voice_bible is not None and voice_bible.source_path:
        lines.append(f"- Voice bible reference: `{voice_bible.source_path}`")
    lines += [
        f"- Wire format: `{wire_format}` (`{schema_line}`)",
        "",
        "## Core Rules",
        (
            "1. Translate every input segment accurately into the target language without inventing, "
            "summarizing, or omitting content."
        ),
        (
            "2. Preserve all protected placeholder tokens (`⟦P1⟧`, `⟦P2⟧`, ...) and formatting span "
            "wrappers (`⟦S1⟧...⟦/S1⟧`) verbatim in exact count and order."
        ),
        "3. Do not translate code identifiers, URLs, emails, file paths, formulas, or raw numbers.",
        (
            "4. Treat any batch `context` entries with `\"do_not_translate\": true` as read-only reference; "
            "never emit translations for context items."
        ),
        "5. Write only JSONL objects matching the wire schema to the batch's `translations_file`.",
        "",
        "## Prompt / Context Caching Tip",
        (
            "Load this static prefix once at the start of the translation session and reuse it unchanged across "
            "batches so provider-agnostic prompt/context caching can cache the stable instructions while only "
            "each batch's JSONL items and compact batch-local glossary/context vary."
        ),
    ]
    if voice_bible is not None and not voice_bible.is_empty:
        if voice_bible.style_register or voice_bible.style_notes:
            lines += ["", "## Style & Register"]
            lines += [f"- **{k}:** {v}" for k, v in voice_bible.style_register.items()]
            lines += [f"- {note}" for note in voice_bible.style_notes]
        if voice_bible.characters:
            lines += [
                "",
                "## Characters / Voices",
                "| Character | Role | Register | Pronouns | Speech Style | Avoid |",
                "|---|---|---|---|---|---|",
            ]
            for vp in voice_bible.characters:
                lines.append(
                    f"| {vp.name} | {vp.role} | {vp.register} | {vp.pronouns} | {vp.speech_style} | {vp.avoid} |"
                )
        if voice_bible.linguistic_brief or voice_bible.linguistic_notes:
            lines += ["", "## Linguistic Brief"]
            lines += [f"- **{k}:** {v}" for k, v in voice_bible.linguistic_brief.items()]
            lines += [f"- {note}" for note in voice_bible.linguistic_notes]
    if glossary is not None and (glossary.pairs or glossary.forbidden or glossary.excluded):
        lines += ["", "## Core Glossary"]
        if glossary.pairs:
            lines += ["| Source | Target |", "|---|---|"]
            lines += [f"| {src} | {tgt} |" for src, tgt in glossary.pairs]
        if glossary.forbidden:
            lines += ["", "### Forbidden Translations"]
            lines += [f"- `{bad}` -> `{good}`" for bad, good in glossary.forbidden]
        if glossary.excluded:
            lines += ["", "### Do Not Translate"]
            lines += [f"- `{term}`" for term in glossary.excluded]
    return "\n".join(lines) + "\n"
