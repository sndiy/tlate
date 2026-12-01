"""Plain text handler: one segment per paragraph (blocks separated by blank lines)."""

from __future__ import annotations

import codecs
import io
from collections.abc import Iterator
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, line_spans
from tlate.protect import has_translatable_text, mask
from tlate.segments import Segment


class PlainTextHandler(InPlaceTextHandler):
    name = "text"
    extensions = (".txt", ".text")

    @staticmethod
    def _make_segment(
        seg_no: int, start: int, end: int, parts: list[str], cont_prefix: str
    ) -> Segment:
        raw = "\n".join(parts)
        masked, protect = mask(raw)
        return Segment(
            id=f"t{seg_no:04d}",
            type="paragraph",
            text=masked,
            style={"cont_prefix": cont_prefix},
            loc={"start": start, "end": end},
            protect=protect,
            status="pending" if has_translatable_text(masked) else "skip",
        )

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        spans = line_spans(text)
        segs: list[Segment] = []
        i, n = 0, len(spans)
        while i < n:
            s, e, _ = spans[i]
            line = text[s:e]
            if not line.strip():
                i += 1
                continue
            lead = len(line) - len(line.lstrip())
            start = s + lead
            parts = [text[start:e]]
            end = e
            cont_prefix = ""
            j = i + 1
            first_cont = True
            while j < n:
                s2, e2, _ = spans[j]
                l2 = text[s2:e2]
                if not l2.strip():
                    break
                lead2 = len(l2) - len(l2.lstrip())
                if first_cont:
                    cont_prefix = l2[:lead2]
                    first_cont = False
                parts.append(l2[lead2:])
                end = e2
                j += 1
            segs.append(self._make_segment(len(segs) + 1, start, end, parts, cont_prefix))
            i = j
        return segs

    def iter_extract(self, path: Path) -> Iterator[Segment]:
        path = Path(path)
        with open(path, "rb") as probe:
            head = probe.read(4)
        bom_len = 0
        enc = "utf-8"
        for bom, bom_enc in (
            (codecs.BOM_UTF8, "utf-8"),
            (codecs.BOM_UTF16_LE, "utf-16-le"),
            (codecs.BOM_UTF16_BE, "utf-16-be"),
        ):
            if head.startswith(bom):
                bom_len = len(bom)
                enc = bom_enc
                break

        seg_no = 0
        offset = 0
        start = 0
        end = 0
        parts: list[str] = []
        cont_prefix = ""
        first_cont = True
        try:
            with open(path, "rb") as raw_fh:
                if bom_len:
                    raw_fh.seek(bom_len)
                reader = io.TextIOWrapper(raw_fh, encoding=enc, newline="")
                for raw_line in reader:
                    if raw_line.endswith("\n"):
                        body = raw_line[:-1]
                        if body.endswith("\r"):
                            body = body[:-1]
                    else:
                        body = raw_line
                    line_start = offset
                    line_end = offset + len(body)
                    offset += len(raw_line)
                    if not body.strip():
                        if parts:
                            seg_no += 1
                            yield self._make_segment(seg_no, start, end, parts, cont_prefix)
                            parts = []
                            cont_prefix = ""
                            first_cont = True
                        continue
                    lead = len(body) - len(body.lstrip())
                    if not parts:
                        start = line_start + lead
                        parts = [body[lead:]]
                        end = line_end
                        cont_prefix = ""
                        first_cont = True
                    else:
                        if first_cont:
                            cont_prefix = body[:lead]
                            first_cont = False
                        parts.append(body[lead:])
                        end = line_end
                if parts:
                    seg_no += 1
                    yield self._make_segment(seg_no, start, end, parts, cont_prefix)
        except UnicodeDecodeError as exc:
            if seg_no == 0:
                yield from self.extract(path)
                return
            raise InputError(f"cannot decode {path}: {exc}") from exc
