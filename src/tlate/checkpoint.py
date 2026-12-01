"""Append-only extraction checkpoints and per-segment state logs (Phase P3b)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from pathlib import Path

from tlate.errors import SafetyError, ValidationError
from tlate.safety import append_jsonl
from tlate.segments import Segment

SEGMENT_STATES = frozenset({"pending", "done", "flagged", "skip"})


class SegmentStateLog:
    """Append-only JSONL tracking per-segment lifecycle state (pending/done/flagged/skip)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def record(self, segment_id: str, state: str, *, reason: str | None = None) -> None:
        if state not in SEGMENT_STATES:
            raise ValidationError(f"invalid segment state {state!r}; expected one of {sorted(SEGMENT_STATES)}")
        append_jsonl(
            self.path,
            {
                "id": str(segment_id),
                "state": state,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "reason": reason,
            },
        )

    def record_many(self, entries: Iterable[tuple[str, str, str | None]]) -> None:
        for segment_id, state, reason in entries:
            self.record(segment_id, state, reason=reason)

    def latest_states(self) -> dict[str, dict]:
        """Return the latest logged state record per segment id."""
        if not self.path.is_file():
            return {}
        states: dict[str, dict] = {}
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"{self.path}:{n}: invalid JSON ({exc.msg})") from exc
            if isinstance(rec, dict) and "id" in rec:
                states[str(rec["id"])] = rec
        return states


class ExtractCheckpoint:
    """Append-only JSONL checkpoint enabling resumable ``extract`` and ``ocr`` runs."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def write_header(
        self,
        *,
        source_sha256: str,
        fmt: str,
        source_lang: str,
        target_lang: str,
    ) -> None:
        append_jsonl(
            self.path,
            {
                "kind": "header",
                "source_sha256": source_sha256,
                "format": fmt,
                "source_lang": source_lang,
                "target_lang": target_lang,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
        )

    def record_unit(
        self,
        unit: str | int,
        segments: Iterable[Segment | dict],
        *,
        unit_meta: dict | None = None,
    ) -> None:
        serialized = [json.loads(s.to_json()) if isinstance(s, Segment) else dict(s) for s in segments]
        rec: dict = {
            "kind": "unit",
            "unit": str(unit),
            "segments": serialized,
        }
        if unit_meta is not None:
            rec["meta"] = unit_meta
        append_jsonl(self.path, rec)

    def load(
        self,
        *,
        expected_sha256: str,
        expected_format: str | None = None,
    ) -> tuple[dict | None, dict[str, dict]]:
        """Load and validate checkpoint records against ``expected_sha256``.

        Returns ``(header, units_by_key)`` where each value in ``units_by_key`` is
        ``{"segments": [...], "meta": {...} | None}``.
        Raises ``SafetyError`` if the checkpoint belongs to a different source SHA-256 or format.
        """
        if not self.path.is_file():
            return None, {}

        lines = self.path.read_text(encoding="utf-8").splitlines()
        header: dict | None = None
        units: dict[str, dict] = {}

        for idx, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                if idx == len(lines):
                    # Tolerate an incomplete trailing line from an interrupted write.
                    break
                raise ValidationError(f"{self.path}:{idx}: invalid checkpoint JSON ({exc.msg})") from exc

            kind = rec.get("kind")
            if kind == "header":
                ckpt_sha = rec.get("source_sha256")
                if ckpt_sha != expected_sha256:
                    raise SafetyError(
                        f"checkpoint {self.path.name} source_sha256 ({ckpt_sha}) does not match "
                        f"source file ({expected_sha256}); refusing to reuse stale checkpoint"
                    )
                if expected_format is not None and rec.get("format") != expected_format:
                    raise SafetyError(
                        f"checkpoint {self.path.name} format ({rec.get('format')!r}) does not match "
                        f"expected format ({expected_format!r})"
                    )
                header = rec
            elif kind == "unit":
                if header is None:
                    raise SafetyError(
                        f"checkpoint {self.path.name} has unit record before validated header; refusing"
                    )
                unit_key = str(rec.get("unit", ""))
                units[unit_key] = {
                    "segments": list(rec.get("segments") or []),
                    "meta": rec.get("meta"),
                }

        return header, units
