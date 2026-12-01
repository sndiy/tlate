"""Subtitle handlers: SubRip (.srt) and WebVTT (.vtt), edited in place.

Translated: cue text only.
Never touched: cue indices/identifiers, timestamps, cue settings, WEBVTT header, NOTE/STYLE/REGION
blocks, inline formatting/voice/timestamp tags, and ASS override tags like ``{\\an8}``.
"""

from __future__ import annotations

import codecs
import io
import itertools
import re
from collections.abc import Iterator
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, line_spans, read_text_doc
from tlate.languages import profile_for
from tlate.protect import MARKUP_OPTIONS, has_translatable_text, mask, strip_tokens
from tlate.segments import Segment

SRT_TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})(.*)$"
)
VTT_TIME_RE = re.compile(
    r"^(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})(.*)$"
)
ASS_TAG_RE = re.compile(r"\{\\[^}]+\}")
VTT_TS_TAG_RE = re.compile(r"<\d{2}:\d{2}(?::\d{2})?\.\d{3}>")
TAG_STRIP_RE = re.compile(r"</?[^>]+>|\{\\[^}]+\}")

MAX_LINES = 2
MAX_LINE_CHARS = 42
MAX_CPS = 17.0


def _seconds(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _duration(match: re.Match) -> float:
    t1 = _seconds(match.group(1), match.group(2), match.group(3), match.group(4))
    t2 = _seconds(match.group(5), match.group(6), match.group(7), match.group(8))
    return max(0.0, round(t2 - t1, 3))


class _SubtitleBase(InPlaceTextHandler):
    time_re: re.Pattern
    extra_patterns: tuple[re.Pattern, ...] = ()
    id_prefix: str = "sub"

    def _iter_cues(self, text: str):
        """Yield (cue_number, timing_line, duration_s, payload_start, payload_end, payload_lines)."""
        spans = line_spans(text)
        lines = [text[s:e] for s, e, _ in spans]
        n = len(lines)
        i = 0
        cue_no = 0
        while i < n:
            if not lines[i].strip():
                i += 1
                continue
            # Collect one block until blank line
            block_start = i
            while i < n and lines[i].strip():
                i += 1
            block_end = i
            # Skip WebVTT header / NOTE / STYLE / REGION blocks
            first = lines[block_start].strip()
            if first.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            # Locate the timing line in the block (line 0 or line 1)
            t_idx = None
            t_match = None
            for k in range(block_start, min(block_start + 2, block_end)):
                m = self.time_re.match(lines[k].strip())
                if m:
                    t_idx = k
                    t_match = m
                    break
            if t_idx is None or t_match is None or t_idx + 1 >= block_end:
                continue
            cue_no += 1
            p_start = spans[t_idx + 1][0]
            p_end = spans[block_end - 1][1]
            payload_lines = lines[t_idx + 1 : block_end]
            yield cue_no, lines[t_idx].strip(), _duration(t_match), p_start, p_end, payload_lines

    def _make_cue_segment(
        self,
        cue_no: int,
        timing: str,
        dur: float,
        p_start: int,
        p_end: int,
        payload_lines: list[str],
    ) -> Segment:
        raw = "\n".join(payload_lines)
        masked, protect = mask(raw, MARKUP_OPTIONS, extra_patterns=self.extra_patterns)
        return Segment(
            id=f"{self.id_prefix}{cue_no:04d}",
            type="cue",
            text=masked,
            style={"duration_s": dur, "max_lines": MAX_LINES, "max_line_chars": MAX_LINE_CHARS},
            loc={"start": p_start, "end": p_end, "cue": cue_no, "timing": timing},
            protect=protect,
            status="pending" if has_translatable_text(masked) else "skip",
        )

    def _parse_block(self, block: list[tuple[int, int, str]]) -> tuple[str, float, int, int, list[str]] | None:
        first = block[0][2].strip()
        if first.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            return None
        t_idx = None
        t_match = None
        for k in range(min(2, len(block))):
            m = self.time_re.match(block[k][2].strip())
            if m:
                t_idx = k
                t_match = m
                break
        if t_idx is None or t_match is None or t_idx + 1 >= len(block):
            return None
        p_start = block[t_idx + 1][0]
        p_end = block[-1][1]
        payload_lines = [item[2] for item in block[t_idx + 1 :]]
        return block[t_idx][2].strip(), _duration(t_match), p_start, p_end, payload_lines

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        segs: list[Segment] = []
        for cue_no, timing, dur, p_start, p_end, payload_lines in self._iter_cues(doc.text):
            segs.append(self._make_cue_segment(cue_no, timing, dur, p_start, p_end, payload_lines))
        return segs

    def _iter_cues_file(self, path: Path):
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

        cue_no = 0
        offset = 0
        block: list[tuple[int, int, str]] = []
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
                    if body.strip():
                        block.append((line_start, line_end, body))
                    elif block:
                        parsed = self._parse_block(block)
                        block = []
                        if parsed is not None:
                            cue_no += 1
                            yield (cue_no, *parsed)
                if block:
                    parsed = self._parse_block(block)
                    if parsed is not None:
                        cue_no += 1
                        yield (cue_no, *parsed)
        except UnicodeDecodeError as exc:
            if cue_no == 0:
                yield from self._iter_cues(read_text_doc(path).text)
                return
            raise InputError(f"cannot decode {path}: {exc}") from exc

    def iter_extract(self, path: Path) -> Iterator[Segment]:
        for cue_no, timing, dur, p_start, p_end, payload_lines in self._iter_cues_file(path):
            yield self._make_cue_segment(cue_no, timing, dur, p_start, p_end, payload_lines)

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        # Blank lines inside a cue would split the cue block and corrupt the file.
        cleaned = re.sub(r"\n{2,}", "\n", final_text.strip("\r\n"))
        return cleaned.replace("\n", doc.newline)

    def unit_count(self, path: Path) -> tuple[int, str]:
        return sum(1 for _ in self._iter_cues_file(path)), "cue"

    def extra_qa(
        self,
        source: Path,
        target: Path,
        *,
        source_lang: str = "auto",
        target_lang: str | None = None,
    ) -> tuple[list[str], list[str], list[str]]:
        if target_lang:
            prof = profile_for(target_lang)
            max_line_chars = prof.subtitle_max_line_chars
            max_cps = prof.subtitle_max_cps
        else:
            max_line_chars = MAX_LINE_CHARS
            max_cps = MAX_CPS

        errors: list[str] = []
        warns: list[str] = []
        notes: list[str] = []
        src_count = 0
        tgt_count = 0
        bad_times: list[int] = []
        long_lines: list[int] = []
        many_lines: list[int] = []
        fast_cps: list[int] = []
        for sc, tc in itertools.zip_longest(self._iter_cues_file(source), self._iter_cues_file(target)):
            if sc is not None:
                src_count += 1
            if tc is not None:
                tgt_count += 1
                cue_no, _, dur, _, _, payload_lines = tc
                plain_lines = [TAG_STRIP_RE.sub("", ln).strip() for ln in payload_lines]
                if len(plain_lines) > MAX_LINES:
                    many_lines.append(cue_no)
                if any(len(ln) > max_line_chars for ln in plain_lines):
                    long_lines.append(cue_no)
                total_chars = sum(len(ln) for ln in plain_lines)
                if dur > 0 and (total_chars / dur) > max_cps:
                    fast_cps.append(cue_no)
            if sc is not None and tc is not None and sc[1] != tc[1]:
                bad_times.append(sc[0])
        if src_count == tgt_count:
            if bad_times:
                errors.append(f"Cue timestamps changed on cues: {bad_times[:10]}")
            else:
                notes.append(f"All cue timestamps intact ({src_count} cues).")
        if many_lines:
            warns.append(f"{len(many_lines)} cues exceed {MAX_LINES} lines: {many_lines[:10]}")
        if long_lines:
            warns.append(f"{len(long_lines)} cues exceed {max_line_chars} chars/line: {long_lines[:10]}")
        if fast_cps:
            warns.append(f"{len(fast_cps)} cues reading speed > {int(max_cps)} chars/sec: {fast_cps[:10]}")
        return errors, warns, notes

    def iter_qa_chunks(self, path: Path) -> Iterator[str]:
        for s in self.iter_extract(path):
            yield TAG_STRIP_RE.sub("", strip_tokens(s.text))

    def qa_text(self, path: Path) -> str:
        return "\n".join(self.iter_qa_chunks(path))


class SrtHandler(_SubtitleBase):
    name = "srt"
    extensions = (".srt",)
    time_re = SRT_TIME_RE
    extra_patterns = (ASS_TAG_RE,)
    id_prefix = "srt"


class VttHandler(_SubtitleBase):
    name = "vtt"
    extensions = (".vtt",)
    time_re = VTT_TIME_RE
    extra_patterns = (VTT_TS_TAG_RE,)
    id_prefix = "vtt"
