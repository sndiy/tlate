"""Configuration localization handlers: Java .properties, .cfg/.ini files, and .toml."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, line_spans, read_text_doc
from tlate.protect import DEFAULT_OPTIONS, has_translatable_text, mask
from tlate.segments import Segment

_PROP_UNICODE_ESC_RE = re.compile(r"\\u([0-9A-Fa-f]{4})")
_SECTION_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:[#;].*)?$")
_INI_KV_RE = re.compile(r"^([ \t]*[^=:#;\s][^=:]*?)([ \t]*[=:][ \t]*)(.*)$")


def _unescape_properties(raw: str) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt == "u" and i + 5 < n and all(c in "0123456789abcdefABCDEF" for c in raw[i + 2 : i + 6]):
                out.append(chr(int(raw[i + 2 : i + 6], 16)))
                i += 6
                continue
            mapping = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "=": "=", ":": ":", " ": " "}
            out.append(mapping.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _escape_properties(text: str, *, escape_non_ascii: bool) -> str:
    out: list[str] = []
    for idx, ch in enumerate(text):
        if ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif idx == 0 and ch == " ":
            out.append("\\ ")
        elif escape_non_ascii and ord(ch) > 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return "".join(out)


class PropertiesHandler(InPlaceTextHandler):
    name = "properties"
    extensions = (".properties",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        spans = line_spans(text)
        segs: list[Segment] = []
        i = 0
        n = len(spans)
        while i < n:
            s, e, _ = spans[i]
            line = text[s:e]
            stripped = line.lstrip()
            if not stripped or stripped.startswith(("#", "!")):
                i += 1
                continue
            # Collect logical entry including trailing backslash line continuations
            entry_start = s
            logical_parts: list[str] = []
            cur_end = e
            while i < n:
                ls, le, _ = spans[i]
                cur_line = text[ls:le]
                cur_end = le
                if cur_line.endswith("\\") and not cur_line.endswith("\\\\"):
                    logical_parts.append(cur_line[:-1])
                    i += 1
                    if i < n:
                        ns, ne, _ = spans[i]
                        # Leading whitespace on continuation lines is ignored in .properties
                        trimmed_next = text[ns:ne].lstrip()
                        if not trimmed_next.endswith("\\"):
                            logical_parts.append(trimmed_next)
                            cur_end = ne
                            i += 1
                            break
                        continue
                    break
                logical_parts.append(cur_line)
                i += 1
                break

            raw_entry = text[entry_start:cur_end]
            # Locate separator (= or : or whitespace) outside backslash escapes
            sep_idx = -1
            escaped = False
            for pos, ch in enumerate(raw_entry):
                if escaped:
                    escaped = False
                    continue
                if ch == "\\":
                    escaped = True
                    continue
                if ch in ("=", ":"):
                    sep_idx = pos
                    break
            if sep_idx == -1:
                continue
            key = _unescape_properties(raw_entry[:sep_idx].strip())
            val_offset = sep_idx + 1
            while val_offset < len(raw_entry) and raw_entry[val_offset] in " \t":
                val_offset += 1
            val_start = entry_start + val_offset
            val_end = cur_end
            raw_val = text[val_start:val_end]
            decoded_val = _unescape_properties(raw_val)
            # Rebuild decoded value across continuations cleanly
            if "\n" in raw_val or "\r" in raw_val:
                joined = "".join(logical_parts)
                j_sep = joined.find(raw_entry[sep_idx])
                if j_sep != -1:
                    decoded_val = _unescape_properties(joined[j_sep + 1 :].lstrip(" \t"))

            masked, protect = mask(decoded_val, DEFAULT_OPTIONS)
            segs.append(
                Segment(
                    id=f"prop{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style={
                        "key": key,
                        "ascii_escaped": bool(_PROP_UNICODE_ESC_RE.search(raw_val)),
                    },
                    loc={"start": val_start, "end": val_end, "key": key},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        ascii_only = bool(seg.style.get("ascii_escaped")) or doc.encoding.lower() in {
            "ascii",
            "latin-1",
            "latin1",
            "iso-8859-1",
            "cp1252",
        }
        return _escape_properties(final_text, escape_non_ascii=ascii_only)


class IniHandler(InPlaceTextHandler):
    name = "inifile"
    extensions = (".ini", ".cfg")

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        segs: list[Segment] = []
        section = ""
        for s, e, _ in line_spans(text):
            line = text[s:e]
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            sm = _SECTION_RE.match(line)
            if sm:
                section = sm.group(1).strip()
                continue
            km = _INI_KV_RE.match(line)
            if not km:
                continue
            key_name = km.group(1).strip()
            val_start = s + len(km.group(1)) + len(km.group(2))
            raw_val = km.group(3)
            # Preserve trailing spaces
            rtrim = len(raw_val) - len(raw_val.rstrip(" \t"))
            val_end = e - rtrim
            val_body = text[val_start:val_end]
            quote = ""
            if len(val_body) >= 2 and val_body[0] == val_body[-1] and val_body[0] in ('"', "'"):
                quote = val_body[0]
                val_body = val_body[1:-1]
            full_key = f"{section}.{key_name}" if section else key_name
            masked, protect = mask(val_body, DEFAULT_OPTIONS)
            segs.append(
                Segment(
                    id=f"cfg{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style={"key": full_key, "quote": quote},
                    loc={"start": val_start, "end": val_end, "key": full_key},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        quote = seg.style.get("quote") or ""
        if quote == '"':
            return json.dumps(final_text, ensure_ascii=False)
        if quote == "'":
            escaped = final_text.replace("'", "''")
            return f"'{escaped}'"
        return final_text.replace("\n", " ")


def _scan_toml_strings(text: str) -> list[tuple[int, int, str, str]]:
    """Return (start, end, key_path, decoded_str) for TOML string values."""
    results: list[tuple[int, int, str, str]] = []
    n = len(text)
    pos = 0
    table_prefix: tuple[str, ...] = ()
    brace_stack: list[tuple[str, str | None]] = []  # ("inline", key) or ("array", None)
    cur_key: str | None = None
    expecting_val = False

    def skip_ws_comments(p: int) -> int:
        while p < n:
            if text[p] in " \t\r\n":
                p += 1
            elif text[p] == "#":
                nl = text.find("\n", p)
                p = n if nl == -1 else nl + 1
            else:
                break
        return p

    def read_string(p: int) -> tuple[int, int, str]:
        if text.startswith('"""', p):
            end = text.find('"""', p + 3)
            while end != -1 and text[end - 1] == "\\":
                end = text.find('"""', end + 1)
            end = n if end == -1 else end + 3
            val = tomllib.loads(f"v = {text[p:end]}")["v"]
            return p, end, str(val)
        if text.startswith("'''", p):
            end = text.find("'''", p + 3)
            end = n if end == -1 else end + 3
            val = tomllib.loads(f"v = {text[p:end]}")["v"]
            return p, end, str(val)
        q = text[p]
        q_idx = p + 1
        while q_idx < n:
            if q == '"' and text[q_idx] == "\\":
                q_idx += 2
                continue
            if text[q_idx] == q:
                end = q_idx + 1
                val = tomllib.loads(f"v = {text[p:end]}")["v"]
                return p, end, str(val)
            q_idx += 1
        return p, n, ""

    while pos < n:
        pos = skip_ws_comments(pos)
        if pos >= n:
            break
        ch = text[pos]
        if ch == "[" and not brace_stack and not expecting_val:
            is_array_tbl = text.startswith("[[", pos)
            close_tok = "]]" if is_array_tbl else "]"
            end = text.find(close_tok, pos + (2 if is_array_tbl else 1))
            if end == -1:
                break
            hdr = text[pos + (2 if is_array_tbl else 1) : end].strip()
            parts = [p.strip(" \"'") for p in hdr.split(".") if p.strip()]
            table_prefix = tuple(parts)
            pos = end + len(close_tok)
            cur_key = None
            continue
        if ch == "{":
            brace_stack.append(("inline", cur_key))
            cur_key = None
            expecting_val = False
            pos += 1
            continue
        if ch == "}":
            if brace_stack and brace_stack[-1][0] == "inline":
                brace_stack.pop()
            cur_key = None
            expecting_val = False
            pos += 1
            continue
        if ch == "[":
            brace_stack.append(("array", cur_key))
            pos += 1
            continue
        if ch == "]":
            if brace_stack and brace_stack[-1][0] == "array":
                brace_stack.pop()
            pos += 1
            continue
        if ch == "=":
            expecting_val = True
            pos += 1
            continue
        if ch in (",", "\n"):
            if brace_stack and brace_stack[-1][0] == "inline" and ch == ",":
                cur_key = None
                expecting_val = False
            elif not brace_stack and ch == "\n":
                cur_key = None
                expecting_val = False
            pos += 1
            continue
        if ch in ('"', "'"):
            s, e, val = read_string(pos)
            pos = e
            if expecting_val or (brace_stack and brace_stack[-1][0] == "array"):
                parts = list(table_prefix)
                for _kind, k in brace_stack:
                    if k:
                        parts.append(k)
                if cur_key and (not brace_stack or brace_stack[-1][0] != "array"):
                    parts.append(cur_key)
                key_path = ".".join(parts) if parts else "$"
                results.append((s, e, key_path, val))
                if not brace_stack:
                    expecting_val = False
            else:
                cur_key = val
            continue
        if not expecting_val and (ch.isalnum() or ch in "_-"):
            start = pos
            while pos < n and (text[pos].isalnum() or text[pos] in "_-."):
                pos += 1
            cur_key = text[start:pos].strip()
            continue
        # Non-string value atom
        while pos < n and text[pos] not in ",\n\r#]}":
            pos += 1
        if not brace_stack:
            expecting_val = False
    return results


class TomlHandler(InPlaceTextHandler):
    name = "toml"
    extensions = (".toml",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        try:
            tomllib.loads(doc.text)
        except tomllib.TOMLDecodeError as exc:
            raise InputError(f"invalid TOML: {exc}") from exc
        segs: list[Segment] = []
        for s, e, key_path, val in _scan_toml_strings(doc.text):
            masked, protect = mask(val, DEFAULT_OPTIONS)
            segs.append(
                Segment(
                    id=f"tml{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style={"key": key_path},
                    loc={"start": s, "end": e, "key": key_path},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return json.dumps(final_text, ensure_ascii=False)

    def extra_qa(
        self,
        source: Path,
        target: Path,
        *,
        source_lang: str = "auto",
        target_lang: str | None = None,
    ) -> tuple[list[str], list[str], list[str]]:
        try:
            tomllib.loads(read_text_doc(target).text)
        except tomllib.TOMLDecodeError as exc:
            return [f"Invalid target TOML: {exc}"], [], []
        return [], [], ["Target TOML syntax is valid."]
