"""Segment contract (JSONL) and translation files.

segments.jsonl — one JSON object per line, produced by ``extract``:
    id       stable identifier, unique within the file
    type     paragraph | heading | list_item | table_cell | cue | string | attr | block | ...
    text     masked SOURCE text sent to the model (protect tokens like ⟦P1⟧ inside)
    style    format-specific style hints (font, size, level, context, ...)
    loc      location (char offsets, page+bbox, sheet/cell, cue timing, XML part, ...)
    protect  {"⟦P1⟧": "{name}", ...} literals restored after translation
    status   pending (must be translated) | skip (no translatable text)

segments.meta.json — provenance: format, source path, source SHA-256, tool version.

translations (*.jsonl) — produced by the model/agent, one object per line:
    {"id": "<segment id>", "text": "<masked target-language text with the same tokens>"}
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from tlate import __version__
from tlate.errors import InputError, OverwriteRefusedError, ValidationError
from tlate.limits import ResourceLimits, check_segment_count
from tlate.safety import write_new_text

if TYPE_CHECKING:
    pass

SCHEMA = "tlate/segments@1"
SUPPORTED_SCHEMAS = (SCHEMA,)
STATUSES = {"pending", "skip"}
log = logging.getLogger("tlate")


@dataclass
class Segment:
    id: str
    type: str
    text: str
    style: dict = field(default_factory=dict)
    loc: dict = field(default_factory=dict)
    protect: dict = field(default_factory=dict)
    status: str = "pending"
    source_lang: str | None = None
    target_lang: str | None = None
    skip_reason: str | None = None

    def to_json(self) -> str:
        d = asdict(self)
        if self.source_lang is None:
            d.pop("source_lang", None)
        if self.target_lang is None:
            d.pop("target_lang", None)
        if self.skip_reason is None:
            d.pop("skip_reason", None)
        return json.dumps(d, ensure_ascii=False, sort_keys=False)

    @classmethod
    def from_dict(cls, d: dict) -> Segment:
        missing = {"id", "type", "text"} - set(d)
        if missing:
            raise ValidationError(f"segment is missing keys: {sorted(missing)}")
        status = d.get("status", "pending")
        if status not in STATUSES:
            raise ValidationError(f"segment {d['id']}: unknown status {status!r}")
        src_lang = d.get("source_lang")
        tgt_lang = d.get("target_lang")
        skip_reason = d.get("skip_reason")
        return cls(
            id=str(d["id"]),
            type=str(d["type"]),
            text=str(d["text"]),
            style=dict(d.get("style") or {}),
            loc=dict(d.get("loc") or {}),
            protect=dict(d.get("protect") or {}),
            status=status,
            source_lang=str(src_lang) if src_lang is not None else None,
            target_lang=str(tgt_lang) if tgt_lang is not None else None,
            skip_reason=str(skip_reason) if skip_reason is not None else None,
        )


def meta_path_for(segments_path: Path) -> Path:
    p = Path(segments_path)
    return p.with_name(p.name.removesuffix(".jsonl") + ".meta.json")


def write_segments(path: Path, segments: list[Segment], meta: dict) -> tuple[Path, Path]:
    ids = [s.id for s in segments]
    if len(ids) != len(set(ids)):
        raise ValidationError("duplicate segment ids produced by extractor")
    body = "".join(s.to_json() + "\n" for s in segments)
    full_meta = {
        "schema": SCHEMA,
        "tool_version": __version__,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "segment_count": len(segments),
        "pending_count": sum(1 for s in segments if s.status == "pending"),
        **meta,
    }
    mp = meta_path_for(path)
    if mp.exists():
        raise OverwriteRefusedError(f"refusing to overwrite existing file: {mp}")
    write_new_text(path, body)
    write_new_text(mp, json.dumps(full_meta, indent=2, ensure_ascii=False))
    return Path(path), mp


def stream_write_segments(
    path: Path,
    seg_iter: Iterable[Segment],
    meta: dict,
    limits: ResourceLimits | None = None,
) -> tuple[Path, Path, dict]:
    """Stream segments incrementally to a new JSONL file using exclusive create (``xb``)."""
    path = Path(path)
    mp = meta_path_for(path)
    if mp.exists():
        raise OverwriteRefusedError(f"refusing to overwrite existing file: {mp}")
    path.parent.mkdir(parents=True, exist_ok=True)

    seen_ids: set[str] = set()
    segment_count = 0
    pending_count = 0
    skip_count = 0
    skipped_by_reason: dict[str, int] = {}
    chars_pending = 0
    estimated_input_tokens = 0

    try:
        fh = open(path, "xb")
    except FileExistsError as exc:
        raise OverwriteRefusedError(f"refusing to overwrite existing file: {path}") from exc

    with fh:
        for seg in seg_iter:
            if seg.id in seen_ids:
                raise ValidationError(f"duplicate segment id produced by extractor: {seg.id!r}")
            seen_ids.add(seg.id)
            segment_count += 1
            check_segment_count(segment_count, limits)
            if seg.status == "pending":
                pending_count += 1
                chars_pending += len(seg.text)
                estimated_input_tokens += max(1, math.ceil(len(seg.text) / 4.0))
            else:
                skip_count += 1
                reason = seg.skip_reason or "no_translatable_text"
                skipped_by_reason[reason] = skipped_by_reason.get(reason, 0) + 1
            fh.write((seg.to_json() + "\n").encode("utf-8"))

    full_meta = {
        "schema": SCHEMA,
        "tool_version": __version__,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "segment_count": segment_count,
        "pending_count": pending_count,
        "skip_count": skip_count,
        "skipped_by_reason": skipped_by_reason,
        "chars_pending": chars_pending,
        "estimated_input_tokens": estimated_input_tokens,
        **meta,
    }
    write_new_text(mp, json.dumps(full_meta, indent=2, ensure_ascii=False))
    return path, mp, full_meta


def iter_segments(path: Path) -> Iterator[Segment]:
    """Stream segments incrementally from a JSONL file while validating unique IDs."""
    path = Path(path)
    if not path.is_file():
        raise InputError(f"segments file not found: {path}")
    seen: set[str] = set()
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"{path}:{n}: invalid JSON ({exc.msg})") from exc
            seg = Segment.from_dict(d)
            if seg.id in seen:
                raise ValidationError(f"{path}:{n}: duplicate segment id {seg.id!r}")
            seen.add(seg.id)
            yield seg


def read_segments(path: Path) -> list[Segment]:
    return list(iter_segments(path))


def read_meta(segments_path: Path) -> dict:
    mp = meta_path_for(segments_path)
    if not mp.is_file():
        raise InputError(f"segments meta file not found: {mp}")
    meta = json.loads(mp.read_text(encoding="utf-8"))
    if meta.get("schema") not in SUPPORTED_SCHEMAS:
        raise ValidationError(f"unsupported segments schema: {meta.get('schema')!r}")
    return meta


def _translation_files(path: Path) -> list[Path]:
    path = Path(path)
    if path.is_dir():
        return sorted(p for p in path.rglob("*.jsonl") if p.is_file())
    if path.is_file():
        return [path]
    return []


def iter_translations(paths: list[Path] | Path) -> Iterator[tuple[str, str]]:
    """Stream (segment_id, text) pairs from one or more translation JSONL files/dirs."""
    if isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    for root in paths:
        files = _translation_files(Path(root))
        if not files and not Path(root).exists():
            raise InputError(f"translations path not found: {root}")
        for f in files:
            with open(f, encoding="utf-8-sig") as fh:
                for n, line in enumerate(fh, 1):
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValidationError(f"{f}:{n}: invalid JSON ({exc.msg})") from exc
                    if not isinstance(d, dict):
                        raise ValidationError(f"{f}:{n}: each line must be a JSON object")
                    if "id" in d and "text" in d:
                        sid = str(d["id"])
                        txt = str(d["text"])
                    elif "i" in d and "t" in d:
                        sid = str(d["i"])
                        txt = str(d["t"])
                    else:
                        raise ValidationError(f'{f}:{n}: each line needs "id" and "text" (or "i" and "t")')
                    yield sid, txt


def read_translations(paths: list[Path] | Path) -> dict[str, str]:
    """Read one or more translation JSONL files/dirs. Later entries override earlier ones."""
    result: dict[str, str] = {}
    for sid, txt in iter_translations(paths):
        if sid in result and result[sid] != txt:
            log.debug("translation for %s overridden", sid)
        result[sid] = txt
    return result
