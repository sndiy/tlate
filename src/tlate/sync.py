"""Incremental / patch sync: seed unchanged translations from existing target files/directories."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from tlate.config import TlateConfig
from tlate.errors import InputError
from tlate.memory import TranslationMemory, normalize_key
from tlate.pipeline import extract_file
from tlate.protect import check_tokens
from tlate.safety import unique_path, write_new_text
from tlate.segments import Segment


@dataclass
class SyncResult:
    segments_total: int
    segments_pending: int
    seeded_unchanged: int
    new_or_modified_pending: int
    token_mismatch_skipped: int
    seeded_translations: dict[str, str] = field(default_factory=dict)
    sync_translations_file: Path | None = None
    modified_ids: list[str] = field(default_factory=list)
    new_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d: dict = {
            "segments_total": self.segments_total,
            "segments_pending": self.segments_pending,
            "seeded_unchanged": self.seeded_unchanged,
            "new_or_modified_pending": self.new_or_modified_pending,
            "token_mismatch_skipped": self.token_mismatch_skipped,
            "modified_ids": list(self.modified_ids),
            "new_ids": list(self.new_ids),
        }
        if self.sync_translations_file is not None:
            d["sync_translations_file"] = str(self.sync_translations_file)
        return d


def _seg_key(seg: Segment) -> tuple[str, str] | None:
    if "key" not in seg.loc:
        return None
    file_rel = str(seg.loc.get("file") or "")
    return (file_rel, str(seg.loc["key"]))


def _seg_pos(seg: Segment) -> tuple[str, str]:
    file_rel = str(seg.loc.get("file") or "")
    orig_id = str(seg.loc.get("orig_id") or seg.id)
    return (file_rel, orig_id)


def _extract_side(
    path: Path,
    *,
    new_segments: list[Segment],
    is_project: bool,
    fmt: str | None,
    source_lang: str,
    target_lang: str | None,
    config: TlateConfig | None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
) -> list[Segment]:
    path = Path(path)
    if not path.exists():
        raise InputError(f"sync path not found: {path}")

    if is_project or path.is_dir():
        if not path.is_dir():
            raise InputError(f"expected directory for project sync: {path}")
        rel_files = list(
            dict.fromkeys(
                str(s.loc.get("file"))
                for s in new_segments
                if s.loc.get("file")
            )
        )
        out: list[Segment] = []
        for rel in rel_files:
            cand = path / rel
            if not cand.is_file():
                continue
            _, fsegs, _ = extract_file(
                cand,
                None,
                source_lang=source_lang,
                target_lang=target_lang,
                allow_edit_restricted=allow_edit_restricted,
                allow_signed=allow_signed,
                config=config,
            )
            for s in fsegs:
                s.loc["file"] = rel
                s.loc["orig_id"] = s.id
                out.append(s)
        return out

    if not path.is_file():
        raise InputError(f"file not found: {path}")
    _, segs, _ = extract_file(
        path,
        fmt,
        source_lang=source_lang,
        target_lang=target_lang,
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        config=config,
    )
    return segs


def sync_segments(
    new_segments: list[Segment],
    existing_target: Path,
    *,
    previous_source: Path | None = None,
    fmt: str | None = None,
    source_lang: str = "auto",
    target_lang: str,
    config: TlateConfig | None = None,
    tm: TranslationMemory | None = None,
    is_project: bool = False,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
) -> SyncResult:
    """Compare ``new_segments`` against ``existing_target`` (and optional ``previous_source``)."""
    pending = [s for s in new_segments if s.status == "pending"]
    # Extract existing_target with target_lang=None so translated text is never skip-classified.
    tgt_segs = _extract_side(
        existing_target,
        new_segments=new_segments,
        is_project=is_project,
        fmt=fmt,
        source_lang="auto",
        target_lang=None,
        config=config,
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
    )

    seeded: dict[str, str] = {}
    modified_ids: list[str] = []
    new_ids: list[str] = []
    token_mismatch_skipped = 0

    if previous_source is not None:
        prev_segs = _extract_side(
            previous_source,
            new_segments=new_segments,
            is_project=is_project,
            fmt=fmt,
            source_lang=source_lang,
            target_lang=target_lang,
            config=config,
            allow_edit_restricted=allow_edit_restricted,
            allow_signed=allow_signed,
        )
        tgt_by_key = {_seg_key(s): s for s in tgt_segs if _seg_key(s) is not None and s.text.strip()}
        tgt_by_pos = {_seg_pos(s): s for s in tgt_segs if s.text.strip()}

        prev_by_key: dict[tuple[str, str], tuple[str, str]] = {}
        prev_by_pos: dict[tuple[str, str], tuple[str, str]] = {}
        prev_by_text: dict[str, str] = {}

        for pseg in prev_segs:
            if pseg.status != "pending":
                continue
            pk = _seg_key(pseg)
            pp = _seg_pos(pseg)
            tseg = tgt_by_key.get(pk) if pk is not None else None
            if tseg is None:
                tseg = tgt_by_pos.get(pp)
            if tseg is None or not tseg.text.strip():
                continue
            if pk is not None:
                prev_by_key[pk] = (pseg.text, tseg.text)
            prev_by_pos[pp] = (pseg.text, tseg.text)
            prev_by_text.setdefault(normalize_key(pseg.text), tseg.text)

        for seg in pending:
            sk = _seg_key(seg)
            sp = _seg_pos(seg)
            match = prev_by_key.get(sk) if sk is not None else None
            if match is None and sk is None:
                match = prev_by_pos.get(sp)

            if match is not None:
                prev_txt, ex_tr = match
                if normalize_key(prev_txt) == normalize_key(seg.text):
                    if check_tokens(seg.text, ex_tr):
                        token_mismatch_skipped += 1
                        modified_ids.append(seg.id)
                    else:
                        seeded[seg.id] = ex_tr
                else:
                    moved = prev_by_text.get(normalize_key(seg.text))
                    if moved is not None and not check_tokens(seg.text, moved):
                        seeded[seg.id] = moved
                    else:
                        modified_ids.append(seg.id)
                continue

            cand = prev_by_text.get(normalize_key(seg.text))
            if cand is None and tm is not None:
                cand = tm.get(seg.text)
            if cand is not None and not check_tokens(seg.text, cand):
                seeded[seg.id] = cand
            else:
                new_ids.append(seg.id)
    else:
        existing_by_key = {
            _seg_key(s): s
            for s in tgt_segs
            if _seg_key(s) is not None and s.status == "pending" and s.text.strip()
        }
        for seg in pending:
            if tm is not None:
                tm_hit = tm.get(seg.text)
                if tm_hit is not None and not check_tokens(seg.text, tm_hit):
                    seeded[seg.id] = tm_hit
                    continue
            sk = _seg_key(seg)
            if sk is not None and sk in existing_by_key:
                ex = existing_by_key[sk]
                if check_tokens(seg.text, ex.text):
                    token_mismatch_skipped += 1
                    modified_ids.append(seg.id)
                else:
                    seeded[seg.id] = ex.text
            else:
                new_ids.append(seg.id)

    return SyncResult(
        segments_total=len(new_segments),
        segments_pending=len(pending),
        seeded_unchanged=len(seeded),
        new_or_modified_pending=len(pending) - len(seeded),
        token_mismatch_skipped=token_mismatch_skipped,
        seeded_translations=seeded,
        modified_ids=modified_ids,
        new_ids=new_ids,
    )


def write_sync_translations(
    tr_dir: Path,
    seeded: dict[str, str],
    *,
    tm: TranslationMemory | None = None,
    seg_by_id: dict[str, Segment] | None = None,
    dry_run: bool = False,
) -> Path | None:
    """Write seeded sync translations into a new ``sync-<timestamp>.jsonl`` file."""
    if not seeded or dry_run:
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_path = unique_path(Path(tr_dir) / f"sync-{stamp}.jsonl")
    body = "".join(
        json.dumps({"id": sid, "text": txt}, ensure_ascii=False) + "\n"
        for sid, txt in seeded.items()
    )
    write_new_text(out_path, body)
    if tm is not None and seg_by_id is not None:
        pairs = [
            (seg_by_id[sid].text, txt)
            for sid, txt in seeded.items()
            if sid in seg_by_id and txt != seg_by_id[sid].text
        ]
        if pairs:
            tm.add_many(pairs)
    return out_path
