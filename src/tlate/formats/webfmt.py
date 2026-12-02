"""Web & JS/TS localization handlers: .mdx, .jsonc/.json5, and .js/.ts/.mjs/.cjs locale modules."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.markdown import DEFAULT_FRONTMATTER_KEYS, MarkdownHandler, md_protected_spans
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc
from tlate.protect import DEFAULT_OPTIONS, WEB_OPTIONS, has_translatable_text, mask
from tlate.segments import Segment

_JSX_EXPR_RE = re.compile(r"\{[^{}]*\}")
_JSX_BLOCK_LINE_RE = re.compile(
    r"^[ \t]*(?:</?[A-Z][A-Za-z0-9.]*(?:\s+[^>]*)?>|import\s+|export\s+(?:default|const|function|type|interface)\b)"
)
_JS_LOCALE_SNIFF_RE = re.compile(
    r"(?:export\s+default\s*\{|export\s+(?:const|let|var)\s+\w+(?:\s*:\s*[^=]+)?\s*=\s*\{|module\.exports\s*=\s*\{)"
)


class MdxHandler(MarkdownHandler):
    name = "mdx"
    extensions = (".mdx",)

    def _make(self, segs: list[Segment], kind: str, text: str, start: int, end: int, style: dict) -> None:
        if kind != "frontmatter":
            # Mask MDX JSX expressions and inline components alongside Markdown spans
            spans = md_protected_spans(text)
            spans.extend(m.span() for m in _JSX_EXPR_RE.finditer(text))
            masked, protect = mask(text, WEB_OPTIONS, extra_spans=spans)
        else:
            masked, protect = mask(text, WEB_OPTIONS, extra_spans=md_protected_spans(text))
        status = "pending" if has_translatable_text(masked) else "skip"
        segs.append(
            Segment(
                id=f"mdx{len(segs) + 1:04d}",
                type=kind,
                text=masked,
                style=style,
                loc={"start": start, "end": end},
                protect=protect,
                status=status,
            )
        )

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        return self._parse_mdx(doc, path, DEFAULT_FRONTMATTER_KEYS)

    def parse_with_config(self, doc: TextDoc, path: Path, config=None) -> list[Segment]:
        fm_keys = DEFAULT_FRONTMATTER_KEYS
        if config is not None and hasattr(config, "format_options"):
            opts = config.format_options.get("mdx") or {}
            if isinstance(opts, dict) and opts.get("frontmatter_keys"):
                fm_keys = frozenset(str(k).strip().lower() for k in opts["frontmatter_keys"])
        return self._parse_mdx(doc, path, fm_keys)

    def _parse_mdx(self, doc: TextDoc, path: Path, fm_keys: frozenset[str]) -> list[Segment]:
        raw_segs = self._parse_doc(doc, path, frontmatter_keys=fm_keys)
        filtered: list[Segment] = []
        for seg in raw_segs:
            if seg.type != "frontmatter":
                lines = doc.text[seg.loc["start"] : seg.loc["end"]].splitlines()
                if lines and all(_JSX_BLOCK_LINE_RE.match(ln) or not ln.strip() for ln in lines):
                    continue
            seg.id = f"mdx{len(filtered) + 1:04d}"
            filtered.append(seg)
        return filtered


def _strip_jsonc_to_json(text: str) -> str:
    """Strip // and /* */ comments and trailing commas; normalize single-quoted strings for validation."""
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            q = ch
            j = i + 1
            buf: list[str] = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    if q == "'" and nxt == "'":
                        buf.append("'")
                    elif q == '"' and nxt == '"':
                        buf.append('\\"')
                    else:
                        buf.append(c + nxt)
                    j += 2
                    continue
                if c == q:
                    j += 1
                    break
                if q == "'" and c == '"':
                    buf.append('\\"')
                else:
                    buf.append(c)
                j += 1
            out.append('"' + "".join(buf) + '"')
            i = j
            continue
        if text.startswith("//", i):
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    # Remove trailing commas before } or ]
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    # Quote simple unquoted JSON5 identifier keys after { or ,
    cleaned = re.sub(r'([{,]\s*)([A-Za-z_$][A-Za-z0-9_$]*)(\s*:)', r'\1"\2"\3', cleaned)
    return cleaned


def _decode_js_literal(raw_inner: str, quote: str) -> str:
    out: list[str] = []
    i = 0
    n = len(raw_inner)
    while i < n:
        ch = raw_inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw_inner[i + 1]
            if nxt == "u" and i + 5 < n and all(c in "0123456789abcdefABCDEF" for c in raw_inner[i + 2 : i + 6]):
                out.append(chr(int(raw_inner[i + 2 : i + 6], 16)))
                i += 6
                continue
            if nxt == "x" and i + 3 < n and all(c in "0123456789abcdefABCDEF" for c in raw_inner[i + 2 : i + 4]):
                out.append(chr(int(raw_inner[i + 2 : i + 4], 16)))
                i += 4
                continue
            mapping = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"', "`": "`"}
            out.append(mapping.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _encode_js_literal(text: str, quote: str) -> str:
    if quote == '"':
        return json.dumps(text, ensure_ascii=False)
    if quote == "'":
        esc = (
            text.replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f"'{esc}'"
    # Backtick template literal
    esc = text.replace("\\", "\\\\").replace("`", "\\`")
    return f"`{esc}`"


def _scan_js_object_strings(
    text: str,
    *,
    start_pos: int = 0,
    allow_backtick: bool = False,
) -> list[tuple[int, int, str, str, str]]:
    """Return (start, end, key_path, decoded_str, quote_char) for object/array string values."""
    results: list[tuple[int, int, str, str, str]] = []
    n = len(text)
    pos = start_pos
    # Stack entries: ["obj", state("key"|"val"|"after"), cur_key, arr_idx] or ["arr", idx, key]
    stack: list[list] = []

    def cur_path(extra: int | None = None) -> str:
        parts: list[str] = []
        for frame in stack:
            if frame[0] == "obj":
                if frame[3] is not None:
                    parts.append(str(frame[3]))
                if frame[2] is not None:
                    parts.append(str(frame[2]))
            elif frame[0] == "arr" and frame[2] is not None:
                parts.append(str(frame[2]))
        if extra is not None:
            parts.append(str(extra))
        return ".".join(parts) if parts else "$"

    quotes = ('"', "'", "`") if allow_backtick else ('"', "'")
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if text.startswith("//", pos):
            nl = text.find("\n", pos + 2)
            pos = n if nl == -1 else nl + 1
            continue
        if text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            pos = n if end == -1 else end + 2
            continue
        if ch == "{":
            if stack and stack[-1][0] == "arr":
                idx = stack[-1][1]
                stack[-1][1] += 1
                stack.append(["obj", "key", None, idx])
            else:
                stack.append(["obj", "key", None, None])
            pos += 1
            continue
        if ch == "[":
            if stack and stack[-1][0] == "arr":
                idx = stack[-1][1]
                stack[-1][1] += 1
                stack.append(["arr", 0, idx])
            else:
                stack.append(["arr", 0, None])
            pos += 1
            continue
        if ch in ("}", "]"):
            if stack:
                stack.pop()
            if not stack:
                break
            if stack[-1][0] == "obj":
                stack[-1][1] = "after"
            pos += 1
            continue
        if ch == ":":
            if stack and stack[-1][0] == "obj":
                stack[-1][1] = "val"
            pos += 1
            continue
        if ch == ",":
            if stack and stack[-1][0] == "obj":
                stack[-1][1] = "key"
                stack[-1][2] = None
            pos += 1
            continue
        if ch in quotes:
            q = ch
            j = pos + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == q:
                    j += 1
                    break
                j += 1
            val = _decode_js_literal(text[pos + 1 : j - 1], q)
            if stack and stack[-1][0] == "obj":
                if stack[-1][1] == "key":
                    stack[-1][2] = val
                elif stack[-1][1] == "val":
                    results.append((pos, j, cur_path(), val, q))
                    stack[-1][1] = "after"
            elif stack and stack[-1][0] == "arr":
                idx = stack[-1][1]
                stack[-1][1] += 1
                results.append((pos, j, cur_path(idx), val, q))
            pos = j
            continue
        # Identifier (unquoted key or JS/TS keyword/atom) or number
        m = re.match(r"[A-Za-z_$0-9.+-]+", text[pos:])
        if m:
            tok = m.group(0)
            pos += len(tok)
            if stack and stack[-1][0] == "obj":
                if stack[-1][1] == "key":
                    stack[-1][2] = tok
                elif stack[-1][1] == "val":
                    stack[-1][1] = "after"
            elif stack and stack[-1][0] == "arr":
                stack[-1][1] += 1
            continue
        pos += 1
    return results


class JsoncHandler(InPlaceTextHandler):
    name = "jsonc"
    extensions = (".jsonc", ".json5")

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        stripped = _strip_jsonc_to_json(doc.text)
        try:
            json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise InputError(f"invalid JSONC/JSON5: {exc}") from exc
        segs: list[Segment] = []
        for s, e, key_path, val, quote in _scan_js_object_strings(doc.text):
            masked, protect = mask(val, DEFAULT_OPTIONS)
            segs.append(
                Segment(
                    id=f"jsc{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style={"key": key_path, "quote": quote},
                    loc={"start": s, "end": e, "key": key_path},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return _encode_js_literal(final_text, str(seg.style.get("quote") or '"'))

    def extra_qa(
        self,
        source: Path,
        target: Path,
        *,
        source_lang: str = "auto",
        target_lang: str | None = None,
    ) -> tuple[list[str], list[str], list[str]]:
        from tlate.formats.textdoc import read_text_doc

        try:
            json.loads(_strip_jsonc_to_json(read_text_doc(target).text))
        except json.JSONDecodeError as exc:
            return [f"Invalid target JSONC/JSON5: {exc}"], [], []
        return [], [], ["Target JSONC/JSON5 syntax is valid."]


class JsTsLocaleHandler(InPlaceTextHandler):
    name = "js-locale"
    extensions = (".js", ".ts", ".mjs", ".cjs")

    def sniff(self, path: Path) -> bool:
        try:
            head = Path(path).read_bytes()[:4096].decode("utf-8", "ignore")
        except OSError:
            return False
        return bool(_JS_LOCALE_SNIFF_RE.search(head))

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        m = _JS_LOCALE_SNIFF_RE.search(doc.text)
        if not m:
            raise InputError(f"no JS/TS locale object export found in {path}")
        brace_pos = doc.text.find("{", m.start())
        segs: list[Segment] = []
        for s, e, key_path, val, quote in _scan_js_object_strings(
            doc.text, start_pos=brace_pos, allow_backtick=True
        ):
            masked, protect = mask(val, DEFAULT_OPTIONS)
            segs.append(
                Segment(
                    id=f"jsl{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style={"key": key_path, "quote": quote},
                    loc={"start": s, "end": e, "key": key_path},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return _encode_js_literal(final_text, str(seg.style.get("quote") or "'"))
