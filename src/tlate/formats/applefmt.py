"""Apple localization handlers: ``.strings`` and Xcode String Catalog ``.xcstrings``."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, encode_text_doc, read_text_doc
from tlate.protect import DEFAULT_OPTIONS, has_translatable_text, mask, restore
from tlate.segments import Segment

_STRINGS_ESC_RE = re.compile(r"\\(U[0-9A-Fa-f]{4}|u[0-9A-Fa-f]{4}|.)")


def _unescape_apple_string(raw: str) -> str:
    def _rep(m: re.Match) -> str:
        tok = m.group(1)
        if tok.startswith(("U", "u")) and len(tok) == 5:
            return chr(int(tok[1:], 16))
        return {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(tok, tok)

    return _STRINGS_ESC_RE.sub(_rep, raw)


def _escape_apple_string(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


class AppleStringsHandler(InPlaceTextHandler):
    name = "apple-strings"
    extensions = (".strings",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        n = len(text)
        pos = 0
        last_comment = ""
        segs: list[Segment] = []

        def read_quoted(p: int) -> tuple[int, int, str]:
            q_end = p + 1
            while q_end < n:
                if text[q_end] == "\\":
                    q_end += 2
                    continue
                if text[q_end] == '"':
                    return p, q_end + 1, _unescape_apple_string(text[p + 1 : q_end])
                q_end += 1
            raise InputError(f"unterminated string literal in {path} at offset {p}")

        while pos < n:
            ch = text[pos]
            if ch.isspace():
                pos += 1
                continue
            if text.startswith("/*", pos):
                end = text.find("*/", pos + 2)
                end = n if end == -1 else end + 2
                last_comment = text[pos + 2 : end - 2].strip(" *")
                pos = end
                continue
            if text.startswith("//", pos):
                nl = text.find("\n", pos + 2)
                end = n if nl == -1 else nl
                last_comment = text[pos + 2 : end].strip()
                pos = end + 1
                continue
            if ch == '"':
                _, key_end, key = read_quoted(pos)
                pos = key_end
            else:
                m = re.match(r"[A-Za-z0-9_.-]+", text[pos:])
                if not m:
                    pos += 1
                    continue
                key = m.group(0)
                pos += len(key)

            while pos < n and text[pos].isspace():
                pos += 1
            if pos >= n or text[pos] != "=":
                continue
            pos += 1
            while pos < n and text[pos].isspace():
                pos += 1
            if pos >= n or text[pos] != '"':
                continue
            val_s, val_e, val = read_quoted(pos)
            pos = val_e
            while pos < n and text[pos] != ";":
                pos += 1
            if pos < n and text[pos] == ";":
                pos += 1

            masked, protect = mask(val, DEFAULT_OPTIONS)
            style: dict = {"key": key}
            if last_comment:
                style["context"] = last_comment
            last_comment = ""
            segs.append(
                Segment(
                    id=f"aps{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style=style,
                    loc={"start": val_s, "end": val_e, "key": key},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return '"' + _escape_apple_string(final_text) + '"'


class AppleXcstringsHandler(FormatHandler):
    name = "xcstrings"
    extensions = (".xcstrings",)
    stability = "beta"

    def _load(self, path: Path, encoding: str | None = None) -> tuple[dict, object]:
        doc = read_text_doc(path, encoding=encoding)
        try:
            data = json.loads(doc.text)
        except json.JSONDecodeError as exc:
            raise InputError(f"invalid .xcstrings JSON: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("strings"), dict):
            raise InputError(f"invalid .xcstrings structure in {path}")
        return data, doc

    def extract(self, path: Path) -> list[Segment]:
        return self.extract_configured(path)

    def extract_configured(
        self,
        path: Path,
        *,
        encoding: str | None = None,
        config=None,
    ) -> list[Segment]:
        data, _ = self._load(path, encoding=encoding)
        src_lang = str(data.get("sourceLanguage") or "en")
        strings = data.get("strings") or {}
        segs: list[Segment] = []

        for key, entry in strings.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("shouldTranslate") is False:
                continue
            comment = str(entry.get("comment") or "").strip()
            locs = entry.get("localizations") or {}
            src_loc = locs.get(src_lang) if isinstance(locs, dict) else None
            if isinstance(src_loc, dict) and isinstance(src_loc.get("variations"), dict):
                plural_map = (src_loc["variations"].get("plural") or {})
                for cat, cat_obj in plural_map.items():
                    if not isinstance(cat_obj, dict):
                        continue
                    su = cat_obj.get("stringUnit") or {}
                    val = str(su.get("value") if su.get("value") is not None else key)
                    masked, protect = mask(val, DEFAULT_OPTIONS)
                    style = {"key": key, "plural_category": str(cat)}
                    if comment:
                        style["context"] = comment
                    segs.append(
                        Segment(
                            id=f"xcs{len(segs) + 1:04d}",
                            type="string",
                            text=masked,
                            style=style,
                            loc={"key": key, "kind": "plural", "plural": str(cat)},
                            protect=protect,
                            status="pending" if has_translatable_text(masked) else "skip",
                        )
                    )
            else:
                val = key
                if isinstance(src_loc, dict) and isinstance(src_loc.get("stringUnit"), dict):
                    su_val = src_loc["stringUnit"].get("value")
                    if su_val is not None:
                        val = str(su_val)
                masked, protect = mask(val, DEFAULT_OPTIONS)
                style = {"key": key}
                if comment:
                    style["context"] = comment
                segs.append(
                    Segment(
                        id=f"xcs{len(segs) + 1:04d}",
                        type="string",
                        text=masked,
                        style=style,
                        loc={"key": key, "kind": "stringUnit"},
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
        data, doc = self._load(path, encoding=options.encoding)
        out_data = copy.deepcopy(data)
        tgt_lang = options.lang or "target"
        strings = out_data.setdefault("strings", {})

        for seg in segments:
            tr = translations.get(seg.id)
            if tr is None:
                continue
            final = restore(tr, seg.protect)
            key = str(seg.loc["key"])
            entry = strings.setdefault(key, {})
            locs = entry.setdefault("localizations", {})
            tgt_loc = locs.setdefault(tgt_lang, {})
            if seg.loc.get("kind") == "plural":
                cat = str(seg.loc["plural"])
                plurals = tgt_loc.setdefault("variations", {}).setdefault("plural", {})
                plurals[cat] = {"stringUnit": {"state": "translated", "value": final}}
            else:
                tgt_loc["stringUnit"] = {"state": "translated", "value": final}

        rendered = json.dumps(out_data, indent=2, ensure_ascii=False) + "\n"
        return encode_text_doc(doc, rendered, encoding=options.encoding), RenderReport()
