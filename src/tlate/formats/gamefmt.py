"""Game & interactive narrative handlers: ASS/SSA, Ren'Py, RPG Maker, Lua, Yarn/Ink, and custom script."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tlate.errors import InputError, UsageError
from tlate.formats.jsonfmt import JsonHandler, _format_key_path, _scan_json_strings
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, line_spans, read_text_doc
from tlate.protect import GAME_OPTIONS, has_translatable_text, mask
from tlate.segments import Segment

_ASS_OVERRIDE_RE = re.compile(r"\{\\[^}]*\}|\\[Nnh]")
_RENPY_SKIP_PREFIXES = (
    "define ",
    "default ",
    "image ",
    "label ",
    "scene ",
    "show ",
    "hide ",
    "play ",
    "stop ",
    "queue ",
    "jump ",
    "call ",
    "return",
    "pause",
    "screen ",
    "style ",
    "transform ",
    "python:",
    "init ",
    "$",
)
_RENPY_DIALOGUE_RE = re.compile(
    r'^([ \t]*)(?:([A-Za-z_][A-Za-z0-9_.]*)[ \t]+)?"((?:\\.|[^"\\])*)"'
    r'(?:[ \t]+(?:with\b.*|#.*))?[ \t]*$'
)
_RENPY_CHOICE_RE = re.compile(r'^([ \t]*)"((?:\\.|[^"\\])*)"[ \t]*:[ \t]*(?:#.*)?$')
_RENPY_TRANSLATE_RE = re.compile(r'^([ \t]*)(old|new)[ \t]+"((?:\\.|[^"\\])*)"[ \t]*(?:#.*)?$')

_RPGMAKER_SKIP_KEYS = frozenset(
    {
        "charactername",
        "facename",
        "battlername",
        "tilesetname",
        "parallaxname",
        "title1name",
        "title2name",
        "battleback1name",
        "battleback2name",
        "bgm",
        "bgs",
        "me",
        "se",
        "note",
        "iconindex",
        "id",
        "meta",
        "switches",
        "variables",
        "locale",
        "versionid",
        "magicnumber",
        "attackmotion",
        "image",
    }
)
_RPGMAKER_DB_SIGNATURE_KEYS = frozenset(
    {"iconindex", "battlername", "charactername", "facename", "message1", "profile", "nickname"}
)

_YARN_CMD_OR_HEADER_RE = re.compile(r"^[ \t]*(?:title:|tags:|position:|colorID:|<<|//|---|===)")
_YARN_CHOICE_RE = re.compile(r"^([ \t]*->[ \t]*)(.+?)[ \t]*$")
_SPEAKER_LINE_RE = re.compile(r"^([ \t]*)([A-Za-z0-9_ .-]{1,32}):[ \t]+(.+?)[ \t]*$")
_YARN_INLINE_RE = re.compile(r"<<[^<>]*>>|\{\$[A-Za-z0-9_.]+\}|#[A-Za-z0-9_:-]+")

_INK_SKIP_RE = re.compile(r"^[ \t]*(?:===|==|=[^=]|//|/\*|~|VAR\b|CONST\b|LIST\b|INCLUDE\b|EXTERNAL\b|->)")
_INK_CHOICE_RE = re.compile(r"^([ \t]*[*+]+[ \t]*(?:\([^)]*\)[ \t]*)?)(.+?)[ \t]*$")
_INK_TAIL_RE = re.compile(r"(?:\s*->\s*[A-Za-z0-9_.]+|\s*#[A-Za-z0-9_:-]+)+$")
_INK_BRACKET_RE = re.compile(r"\[([^\[\]]*)\]")


def _unescape_c_str(raw: str) -> str:
    return (
        raw.replace(r"\\", "\x00BS\x00")
        .replace(r"\"", '"')
        .replace(r"\'", "'")
        .replace("\x00BS\x00", "\\")
    )


def _escape_c_str(text: str, quote: str = '"') -> str:
    out = text.replace("\\", "\\\\")
    if quote == '"':
        return out.replace('"', '\\"')
    return out.replace("'", "\\'")


class AssSubtitleHandler(InPlaceTextHandler):
    name = "ass"
    extensions = (".ass", ".ssa")

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        segs: list[Segment] = []
        in_events = False
        name_idx = 4
        text_idx = 9

        for s, e, _ in line_spans(text):
            line = text[s:e]
            stripped = line.strip()
            if not stripped or stripped.startswith(";"):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                in_events = stripped.lower() == "[events]"
                continue
            if not in_events:
                continue
            if stripped.lower().startswith("format:"):
                cols = [c.strip().lower() for c in stripped.split(":", 1)[1].split(",")]
                if "name" in cols:
                    name_idx = cols.index("name")
                if "text" in cols:
                    text_idx = cols.index("text")
                continue
            if stripped.lower().startswith("dialogue:"):
                colon = line.find(":")
                prefix_end = colon + 1
                while prefix_end < len(line) and line[prefix_end] == " ":
                    prefix_end += 1
                body = line[prefix_end:]
                parts = body.split(",", text_idx)
                if len(parts) <= text_idx:
                    continue
                speaker = parts[name_idx].strip() if name_idx < len(parts) else ""
                offset_in_body = sum(len(parts[k]) + 1 for k in range(text_idx))
                val_start = s + prefix_end + offset_in_body
                val_end = e
                raw_text = text[val_start:val_end]
                masked, protect = mask(raw_text, GAME_OPTIONS, extra_patterns=(_ASS_OVERRIDE_RE,))
                style: dict = {"single_line": True}
                if speaker:
                    style["speaker"] = speaker
                segs.append(
                    Segment(
                        id=f"ass{len(segs) + 1:04d}",
                        type="cue",
                        text=masked,
                        style=style,
                        loc={"start": val_start, "end": val_end},
                        protect=protect,
                        status="pending" if has_translatable_text(masked) else "skip",
                    )
                )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return re.sub(r"\s*\n\s*", " ", final_text)


class RenpyHandler(InPlaceTextHandler):
    name = "renpy"
    extensions = (".rpy",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        segs: list[Segment] = []
        for s, e, _ in line_spans(text):
            line = text[s:e]
            stripped = line.lstrip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith(_RENPY_SKIP_PREFIXES):
                continue

            tm = _RENPY_TRANSLATE_RE.match(line)
            if tm:
                kind = tm.group(2)
                if kind == "old":
                    continue
                val_start = s + tm.start(3) - 1
                val_end = s + tm.end(3) + 1
                raw = _unescape_c_str(tm.group(3))
                masked, protect = mask(raw, GAME_OPTIONS)
                segs.append(
                    Segment(
                        id=f"rpy{len(segs) + 1:04d}",
                        type="string",
                        text=masked,
                        style={"quote": '"', "single_line": True},
                        loc={"start": val_start, "end": val_end},
                        protect=protect,
                        status="pending" if has_translatable_text(masked) else "skip",
                    )
                )
                continue

            cm = _RENPY_CHOICE_RE.match(line)
            if cm:
                val_start = s + cm.start(2) - 1
                val_end = s + cm.end(2) + 1
                raw = _unescape_c_str(cm.group(2))
                masked, protect = mask(raw, GAME_OPTIONS)
                segs.append(
                    Segment(
                        id=f"rpy{len(segs) + 1:04d}",
                        type="choice",
                        text=masked,
                        style={"quote": '"', "single_line": True},
                        loc={"start": val_start, "end": val_end},
                        protect=protect,
                        status="pending" if has_translatable_text(masked) else "skip",
                    )
                )
                continue

            dm = _RENPY_DIALOGUE_RE.match(line)
            if dm:
                speaker = dm.group(2)
                val_start = s + dm.start(3) - 1
                val_end = s + dm.end(3) + 1
                raw = _unescape_c_str(dm.group(3))
                masked, protect = mask(raw, GAME_OPTIONS)
                style: dict = {"quote": '"', "single_line": True}
                if speaker:
                    style["speaker"] = speaker
                segs.append(
                    Segment(
                        id=f"rpy{len(segs) + 1:04d}",
                        type="dialogue",
                        text=masked,
                        style=style,
                        loc={"start": val_start, "end": val_end},
                        protect=protect,
                        status="pending" if has_translatable_text(masked) else "skip",
                    )
                )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        cleaned = re.sub(r"\s*\n\s*", r"\\n", final_text)
        return '"' + _escape_c_str(cleaned, '"') + '"'


def _is_rpgmaker_payload(data) -> bool:
    if isinstance(data, dict):
        if "gameTitle" in data and isinstance(data.get("terms"), dict):
            return True
        events = data.get("events")
        if isinstance(events, list) and any(
            isinstance(ev, dict) and isinstance(ev.get("pages"), list) for ev in events if ev is not None
        ):
            return True
        return False
    if isinstance(data, list) and data:
        if any(
            isinstance(item, dict)
            and isinstance(item.get("list"), list)
            and any(isinstance(c, dict) and "code" in c and "parameters" in c for c in item["list"])
            for item in data
            if item is not None
        ):
            return True
        if len(data) >= 2 and data[0] is None and isinstance(data[1], dict):
            keys_low = {str(k).lower() for k in data[1]}
            if _RPGMAKER_DB_SIGNATURE_KEYS & keys_low:
                return True
    return False


def _collect_rpgmaker_event_paths(obj) -> tuple[dict[tuple[str | int, ...], str | None], set[tuple[str | int, ...]]]:
    """Walk RPG Maker JSON to identify dialogue parameter paths (+ speaker) and non-dialogue command paths."""
    allowed_event_paths: dict[tuple[str | int, ...], str | None] = {}
    blocked_list_paths: set[tuple[str | int, ...]] = set()

    def walk(node, path: tuple[str | int, ...]) -> None:
        if isinstance(node, dict):
            cmd_list = node.get("list")
            if isinstance(cmd_list, list) and any(
                isinstance(c, dict) and "code" in c and "parameters" in c for c in cmd_list
            ):
                list_path = (*path, "list")
                blocked_list_paths.add(list_path)
                cur_speaker: str | None = None
                for idx, cmd in enumerate(cmd_list):
                    if not isinstance(cmd, dict):
                        continue
                    code = cmd.get("code")
                    params = cmd.get("parameters") or []
                    if code == 101:
                        sp = params[4] if len(params) >= 5 and isinstance(params[4], str) else ""
                        cur_speaker = sp.strip() or None
                    elif code in (401, 405):
                        if params and isinstance(params[0], str):
                            allowed_event_paths[(*list_path, idx, "parameters", 0)] = cur_speaker
                    elif code == 102:
                        if params and isinstance(params[0], list):
                            for c_idx, ch in enumerate(params[0]):
                                if isinstance(ch, str):
                                    allowed_event_paths[(*list_path, idx, "parameters", 0, c_idx)] = cur_speaker
                        cur_speaker = None
                    else:
                        cur_speaker = None
            for k, v in node.items():
                if k != "list":
                    walk(v, (*path, k))
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, (*path, idx))

    walk(obj, ())
    return allowed_event_paths, blocked_list_paths


class RpgMakerJsonHandler(JsonHandler):
    name = "rpgmaker-json"
    extensions = (".json",)
    id_prefix = "rpg"

    def sniff(self, path: Path) -> bool:
        try:
            data = json.loads(read_text_doc(path).text)
        except Exception:
            return False
        return _is_rpgmaker_payload(data)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        data = json.loads(doc.text)
        allowed_events, blocked_lists = _collect_rpgmaker_event_paths(data)
        segs: list[Segment] = []

        for s, e, key_path, val in _scan_json_strings(doc.text):
            in_event_list = any(key_path[: len(bp)] == bp for bp in blocked_lists)
            speaker: str | None = None
            if in_event_list:
                if key_path not in allowed_events:
                    continue
                speaker = allowed_events[key_path]
            else:
                if any(isinstance(part, str) and part.lower() in _RPGMAKER_SKIP_KEYS for part in key_path):
                    continue

            masked, protect = mask(val, GAME_OPTIONS)
            style: dict = {"key": _format_key_path(key_path)}
            if speaker:
                style["speaker"] = speaker
            segs.append(
                Segment(
                    id=f"{self.id_prefix}{len(segs) + 1:04d}",
                    type="dialogue" if in_event_list else "string",
                    text=masked,
                    style=style,
                    loc={"start": s, "end": e, "key": _format_key_path(key_path)},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs


class LuaLocaleHandler(InPlaceTextHandler):
    name = "lua-locale"
    extensions = (".lua",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        text = doc.text
        n = len(text)
        pos = 0
        stack: list[list] = []  # ["tbl", cur_key, state("key"|"val"), arr_idx]
        segs: list[Segment] = []

        def key_path(extra: int | None = None) -> str:
            parts: list[str] = []
            for fr in stack:
                if fr[1]:
                    parts.append(str(fr[1]))
            if extra is not None:
                parts.append(str(extra))
            return ".".join(parts) if parts else "$"

        while pos < n:
            ch = text[pos]
            if ch.isspace():
                pos += 1
                continue
            if text.startswith("--[[", pos):
                end = text.find("]]", pos + 4)
                pos = n if end == -1 else end + 2
                continue
            if text.startswith("--", pos):
                nl = text.find("\n", pos + 2)
                pos = n if nl == -1 else nl + 1
                continue
            if ch == "{":
                stack.append(["tbl", None, "key", 1])
                pos += 1
                continue
            if ch == "}":
                if stack:
                    stack.pop()
                if stack:
                    stack[-1][2] = "key"
                    stack[-1][1] = None
                pos += 1
                continue
            if ch == "=":
                if stack:
                    stack[-1][2] = "val"
                pos += 1
                continue
            if ch in (",", ";"):
                if stack:
                    stack[-1][2] = "key"
                    stack[-1][1] = None
                pos += 1
                continue
            if text.startswith("[[", pos):
                end = text.find("]]", pos + 2)
                if end == -1:
                    break
                val = text[pos + 2 : end]
                if stack and stack[-1][2] == "val":
                    kp = key_path()
                    masked, protect = mask(val, GAME_OPTIONS)
                    segs.append(
                        Segment(
                            id=f"lua{len(segs) + 1:04d}",
                            type="string",
                            text=masked,
                            style={"key": kp, "quote": "[["},
                            loc={"start": pos, "end": end + 2, "key": kp},
                            protect=protect,
                            status="pending" if has_translatable_text(masked) else "skip",
                        )
                    )
                    stack[-1][2] = "key"
                pos = end + 2
                continue
            if ch in ('"', "'"):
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
                raw_val = _unescape_c_str(text[pos + 1 : j - 1])
                if stack:
                    if stack[-1][2] == "key":
                        stack[-1][1] = raw_val
                    else:
                        kp = key_path()
                        masked, protect = mask(raw_val, GAME_OPTIONS)
                        segs.append(
                            Segment(
                                id=f"lua{len(segs) + 1:04d}",
                                type="string",
                                text=masked,
                                style={"key": kp, "quote": q},
                                loc={"start": pos, "end": j, "key": kp},
                                protect=protect,
                                status="pending" if has_translatable_text(masked) else "skip",
                            )
                        )
                        stack[-1][2] = "key"
                pos = j
                continue
            if ch == "[" and stack and stack[-1][2] == "key":
                close_b = text.find("]", pos + 1)
                if close_b != -1:
                    inner = text[pos + 1 : close_b].strip().strip("\"'")
                    stack[-1][1] = inner
                    pos = close_b + 1
                    continue
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[pos:])
            if m:
                tok = m.group(0)
                pos += len(tok)
                if stack and stack[-1][2] == "key" and tok not in ("return", "local"):
                    stack[-1][1] = tok
                continue
            pos += 1
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        q = str(seg.style.get("quote") or '"')
        if q == "[[":
            return f"[[{final_text}]]"
        escaped = _escape_c_str(final_text.replace("\n", "\\n"), q)
        return f"{q}{escaped}{q}"


class YarnInkHandler(InPlaceTextHandler):
    name = "yarn-ink"
    extensions = (".yarn", ".ink")

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        ext = path.suffix.lower()
        return self._parse_ink(doc) if ext == ".ink" else self._parse_yarn(doc)

    def _parse_yarn(self, doc: TextDoc) -> list[Segment]:
        text = doc.text
        segs: list[Segment] = []
        in_body = False
        has_delimiters = "---" in text

        for s, e, _ in line_spans(text):
            line = text[s:e]
            stripped = line.strip()
            if has_delimiters:
                if stripped == "---":
                    in_body = True
                    continue
                if stripped == "===":
                    in_body = False
                    continue
                if not in_body:
                    continue
            if not stripped or _YARN_CMD_OR_HEADER_RE.match(line):
                continue

            kind = "dialogue"
            style: dict = {"single_line": True}
            cm = _YARN_CHOICE_RE.match(line)
            if cm:
                kind = "choice"
                val_start = s + cm.start(2)
                val_end = s + cm.end(2)
                body = cm.group(2)
                sm = _SPEAKER_LINE_RE.match(body)
                if sm:
                    style["speaker"] = sm.group(2).strip()
                    val_start += sm.start(3)
                    body = sm.group(3)
            else:
                sm = _SPEAKER_LINE_RE.match(line)
                if sm:
                    style["speaker"] = sm.group(2).strip()
                    val_start = s + sm.start(3)
                    val_end = s + sm.end(3)
                    body = sm.group(3)
                else:
                    lead = len(line) - len(line.lstrip())
                    val_start = s + lead
                    val_end = e
                    body = line[lead:]

            masked, protect = mask(body, GAME_OPTIONS, extra_patterns=(_YARN_INLINE_RE,))
            segs.append(
                Segment(
                    id=f"yrn{len(segs) + 1:04d}",
                    type=kind,
                    text=masked,
                    style=style,
                    loc={"start": val_start, "end": val_end},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def _parse_ink(self, doc: TextDoc) -> list[Segment]:
        text = doc.text
        segs: list[Segment] = []
        for s, e, _ in line_spans(text):
            line = text[s:e]
            stripped = line.strip()
            if not stripped or _INK_SKIP_RE.match(line):
                continue
            kind = "dialogue"
            style: dict = {"single_line": True}
            extra_spans: list[tuple[int, int]] = []
            cm = _INK_CHOICE_RE.match(line)
            if cm:
                kind = "choice"
                val_start = s + cm.start(2)
                body = cm.group(2)
            else:
                sm = _SPEAKER_LINE_RE.match(line)
                if sm:
                    style["speaker"] = sm.group(2).strip()
                    val_start = s + sm.start(3)
                    body = sm.group(3)
                else:
                    lead = len(line) - len(line.lstrip())
                    val_start = s + lead
                    body = line[lead:]

            tm = _INK_TAIL_RE.search(body)
            val_end = val_start + (tm.start() if tm else len(body))
            body = body[: val_end - val_start].rstrip()
            val_end = val_start + len(body)
            if not body:
                continue
            for bm in _INK_BRACKET_RE.finditer(body):
                # Protect Ink choice markers `[` and `]` while allowing choice text inside
                extra_spans.append((bm.start(), bm.start() + 1))
                extra_spans.append((bm.end() - 1, bm.end()))
            masked, protect = mask(body, GAME_OPTIONS, extra_spans=extra_spans)
            segs.append(
                Segment(
                    id=f"ink{len(segs) + 1:04d}",
                    type=kind,
                    text=masked,
                    style=style,
                    loc={"start": val_start, "end": val_end},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return re.sub(r"\s*\n\s*", " ", final_text)


class DeclarativeScriptHandler(InPlaceTextHandler):
    name = "custom-script"
    extensions = ()

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        raise InputError("custom-script requires [formats.script] rules in tlate.toml")

    def parse_with_config(self, doc: TextDoc, path: Path, config=None) -> list[Segment]:
        script_cfg = (
            config.format_options.get("script")
            if config is not None and hasattr(config, "format_options")
            else None
        )
        if not isinstance(script_cfg, dict) or not script_cfg.get("rules"):
            raise InputError("custom-script requires [formats.script] rules in tlate.toml")

        rules = list(script_cfg["rules"])
        extra_pats = config.compiled_protect_patterns() if hasattr(config, "compiled_protect_patterns") else ()
        matches: list[tuple[int, int, str | None, str | None, bool]] = []
        for rule in rules:
            if not isinstance(rule, dict) or not rule.get("pattern"):
                raise UsageError("[formats.script].rules entries must define 'pattern'")
            raw_pat = str(rule["pattern"])
            # Ensure unescaped '$' in multiline script rules matches CRLF as well as LF/EOF.
            crlf_pat = re.sub(r"(?<!\\)\$", r"(?=\\r?$)", raw_pat)
            try:
                rx = re.compile(crlf_pat, re.MULTILINE)
            except re.error as exc:
                raise UsageError(f"invalid [formats.script] pattern: {exc}") from exc
            spk_grp = str(rule.get("speaker_group") or "speaker")
            key_grp = str(rule.get("key_group") or "key")
            unesc = bool(rule.get("unescape", False))
            for m in rx.finditer(doc.text):
                if "text" in m.groupdict():
                    s, e = m.span("text")
                elif m.lastindex:
                    s, e = m.span(1)
                else:
                    s, e = m.span(0)
                if e <= s:
                    continue
                speaker = m.groupdict().get(spk_grp) if spk_grp in m.groupdict() else None
                key_val = m.groupdict().get(key_grp) if key_grp in m.groupdict() else None
                matches.append((s, e, speaker, key_val, unesc))

        matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
        chosen: list[tuple[int, int, str | None, str | None, bool]] = []
        for item in matches:
            if not any(item[0] < ce and cs < item[1] for cs, ce, *_ in chosen):
                chosen.append(item)

        segs: list[Segment] = []
        for s, e, speaker, key_val, unesc in chosen:
            raw = doc.text[s:e]
            val = _unescape_c_str(raw) if unesc else raw
            masked, protect = mask(val, GAME_OPTIONS, extra_patterns=extra_pats)
            style: dict = {"unescape": unesc}
            if speaker:
                style["speaker"] = speaker
            if key_val:
                style["key"] = key_val
            loc: dict = {"start": s, "end": e}
            if key_val:
                loc["key"] = key_val
            segs.append(
                Segment(
                    id=f"scr{len(segs) + 1:04d}",
                    type="dialogue" if speaker else "string",
                    text=masked,
                    style=style,
                    loc=loc,
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        if seg.style.get("unescape"):
            return _escape_c_str(final_text.replace("\n", "\\n"), '"')
        return super().encode(seg, final_text, doc)
