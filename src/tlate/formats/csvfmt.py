"""CSV and TSV localization handlers (stdlib ``csv`` + encoding/BOM/CRLF preservation)."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.formats.textdoc import encode_text_doc, read_text_doc
from tlate.protect import GAME_OPTIONS, has_translatable_text, mask, restore
from tlate.segments import Segment

_KEY_ALIASES = {"key", "id", "string_id", "stringid", "identifier", "name"}
_SRC_ALIASES = {"source", "src", "text", "original", "value", "string", "en", "english"}
_TGT_ALIASES = {"target", "tgt", "translation", "translated", "dest"}
_SPEAKER_ALIASES = {"speaker", "character", "actor", "voice"}
_CONTEXT_ALIASES = {"context", "comment", "notes", "note", "description"}
_MAX_CHARS_ALIASES = {"max_chars", "maxchars", "max_length", "maxlen", "limit"}


def _find_col(headers: list[str], explicit: str | None, aliases: set[str]) -> int | None:
    lowered = [h.strip().lower() for h in headers]
    if explicit:
        exp_low = explicit.strip().lower()
        if exp_low in lowered:
            return lowered.index(exp_low)
    for idx, h in enumerate(lowered):
        if h in aliases:
            return idx
    return None


class CsvHandler(FormatHandler):
    name = "csv"
    extensions = (".csv",)
    stability = "beta"
    id_prefix = "csv"
    default_delimiter = ","

    def _opts(self, config) -> dict:
        if config is None or not hasattr(config, "format_options"):
            return {}
        return dict(config.format_options.get(self.name) or config.format_options.get("csv") or {})

    def _parse_rows(self, text: str, delimiter: str) -> list[list[str]]:
        return list(csv.reader(io.StringIO(text), delimiter=delimiter))

    def _resolve_columns(
        self,
        rows: list[list[str]],
        opts: dict,
    ) -> tuple[int, int | None, int | None, int | None, int | None, int | None, bool]:
        if not rows:
            return 0, None, None, None, None, None, False
        header = rows[0]
        key_col = _find_col(header, opts.get("key_column"), _KEY_ALIASES)
        src_col = _find_col(header, opts.get("source_column"), _SRC_ALIASES)
        tgt_col = _find_col(header, opts.get("target_column"), _TGT_ALIASES)
        spk_col = _find_col(header, opts.get("speaker_column"), _SPEAKER_ALIASES)
        ctx_col = _find_col(header, opts.get("context_column"), _CONTEXT_ALIASES)
        max_col = _find_col(header, opts.get("max_chars_column"), _MAX_CHARS_ALIASES)
        has_header = any(c is not None for c in (key_col, src_col, tgt_col, spk_col, ctx_col, max_col))
        if src_col is None:
            if key_col == 0 and len(header) >= 2:
                src_col = 1
            elif not has_header and len(header) >= 2 and all(len(r) >= 2 for r in rows[:5]):
                key_col, src_col = 0, 1
            else:
                src_col = 0
        return src_col, tgt_col, key_col, spk_col, ctx_col, max_col, has_header

    def extract(self, path: Path) -> list[Segment]:
        return self.extract_configured(path)

    def extract_configured(
        self,
        path: Path,
        *,
        encoding: str | None = None,
        config=None,
    ) -> list[Segment]:
        doc = read_text_doc(path, encoding=encoding)
        opts = self._opts(config)
        delimiter = str(opts.get("delimiter") or self.default_delimiter)
        rows = self._parse_rows(doc.text, delimiter)
        if not rows:
            return []
        src_col, tgt_col, key_col, spk_col, ctx_col, max_col, has_header = self._resolve_columns(rows, opts)
        start_row = 1 if has_header else 0
        write_col = tgt_col if tgt_col is not None else src_col

        segs: list[Segment] = []
        for r_idx in range(start_row, len(rows)):
            row = rows[r_idx]
            val = row[src_col] if src_col < len(row) else ""
            masked, protect = mask(val, GAME_OPTIONS)
            key_val = row[key_col].strip() if (key_col is not None and key_col < len(row)) else ""
            style: dict = {"key": key_val or f"row:{r_idx}"}
            if spk_col is not None and spk_col < len(row) and row[spk_col].strip():
                style["speaker"] = row[spk_col].strip()
            if ctx_col is not None and ctx_col < len(row) and row[ctx_col].strip():
                style["context"] = row[ctx_col].strip()
            if max_col is not None and max_col < len(row):
                raw_max = row[max_col].strip()
                if raw_max.isdigit() and int(raw_max) > 0:
                    style["max_chars"] = int(raw_max)
            segs.append(
                Segment(
                    id=f"{self.id_prefix}{len(segs) + 1:04d}",
                    type="table_cell",
                    text=masked,
                    style=style,
                    loc={
                        "row": r_idx,
                        "col": write_col,
                        "source_col": src_col,
                        "delimiter": delimiter,
                        "key": style["key"],
                    },
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def render(
        self,
        path: Path,
        segments: list[Segment],
        translations: dict[str, str],
        options: ApplyOptions,
    ) -> tuple[bytes, RenderReport]:
        doc = read_text_doc(path, encoding=options.encoding)
        delimiter = (
            str(segments[0].loc.get("delimiter") or self.default_delimiter)
            if segments
            else self.default_delimiter
        )
        rows = self._parse_rows(doc.text, delimiter)
        for seg in segments:
            tr = translations.get(seg.id)
            if tr is None:
                continue
            r_idx = int(seg.loc["row"])
            col_idx = int(seg.loc["col"])
            src_col = int(seg.loc.get("source_col", col_idx))
            if r_idx >= len(rows):
                raise InputError(f"row {r_idx} out of range in {path}")
            while len(rows[r_idx]) <= col_idx:
                rows[r_idx].append("")
            if tr == seg.text and col_idx == src_col:
                continue
            rows[r_idx][col_idx] = restore(tr, seg.protect)

        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=delimiter, lineterminator=doc.newline)
        writer.writerows(rows)
        return encode_text_doc(doc, buf.getvalue(), encoding=options.encoding), RenderReport()

    def unit_count(self, path: Path) -> tuple[int, str] | None:
        doc = read_text_doc(path)
        rows = self._parse_rows(doc.text, self.default_delimiter)
        return (max(0, len(rows) - 1), "rows")


class TsvHandler(CsvHandler):
    name = "tsv"
    extensions = (".tsv",)
    id_prefix = "tsv"
    default_delimiter = "\t"
