"""Project configuration (``tlate.toml``) loader, profile presets, and key/file filters."""

from __future__ import annotations

import fnmatch
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from tlate.errors import InputError, UsageError

CONFIG_FILENAME = "tlate.toml"

PROFILE_PRESETS: dict[str, dict[str, Any]] = {
    "generic": {},
    "docs": {},
    "rpgmaker": {
        "protect_patterns": (
            r"\\[A-Za-z]+\[\d+\]",
            r"\\[.|$!><^\\{}]",
        ),
        "exclude_keys": (
            "*.bgm*",
            "*.bgs*",
            "*.me*",
            "*.se*",
            "*.characterName",
            "*.faceName",
            "*.battlerName",
            "*.tileset*",
            "*.parallaxName",
            "*.iconIndex",
            "*.id",
            "*.note",
        ),
    },
    "unity": {
        "protect_patterns": (
            r"</?(?:color|size|b|i|material|quad)(?:=[^>]*)?>",
            r"<sprite=[^>]+>",
            r"\{[0-9]+(?::[^{}]+)?\}",
        ),
        "exclude_keys": (
            "*.guid",
            "*.m_Script",
            "*.assetPath",
        ),
    },
    "renpy": {
        "protect_patterns": (
            r"\{/?[A-Za-z0-9_=#.-]+\}",
            r"\[[^\]]+\]",
        ),
        "exclude_keys": (),
    },
    "web": {
        "protect_patterns": (
            r"\{%[^%]+%\}",
            r"\{\{[^}]+\}\}",
        ),
        "exclude_keys": (
            "*.id",
            "*.slug",
            "*.href",
            "*.src",
            "*.url",
            "*.className",
        ),
    },
    "mobile": {
        "protect_patterns": (),
        "exclude_keys": (
            "*.id",
            "*.key",
            "*.analytics*",
            "*.tracking*",
            "*.deepLink*",
        ),
    },
}


def _match_key_pattern(key_path: str, pattern: str) -> bool:
    pat = pattern.strip()
    if not pat:
        return False
    leaf = key_path.rsplit(".", 1)[-1]
    if "**" in pat:
        regex_parts: list[str] = ["^"]
        i = 0
        while i < len(pat):
            if pat[i : i + 2] == "**":
                regex_parts.append(".*")
                i += 2
            elif pat[i] == "*":
                regex_parts.append("[^.]*")
                i += 1
            elif pat[i] == "?":
                regex_parts.append("[^.]")
                i += 1
            else:
                regex_parts.append(re.escape(pat[i]))
                i += 1
        regex_parts.append("$")
        return bool(re.match("".join(regex_parts), key_path))
    if "." not in pat:
        return fnmatch.fnmatchcase(key_path, pat) or fnmatch.fnmatchcase(leaf, pat)
    if fnmatch.fnmatchcase(key_path, pat):
        return True
    if pat.startswith("*.") and fnmatch.fnmatchcase(key_path, pat[2:]):
        return True
    return False


def _match_file_pattern(rel_posix: str, pattern: str) -> bool:
    rel = rel_posix.strip().lstrip("/")
    pat = pattern.strip().lstrip("/")
    if not pat:
        return False
    return PurePosixPath(rel).match(pat) or fnmatch.fnmatchcase(rel, pat)


def _as_str_tuple(raw: Any, field_name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,) if raw else ()
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise UsageError(f"{field_name} entries must be strings, got {type(item).__name__}")
            if item:
                out.append(item)
        return tuple(out)
    raise UsageError(f"{field_name} must be a list of strings")


def _as_pos_int(raw: Any, field_name: str) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise UsageError(f"{field_name} must be a positive integer")
    return raw


def _as_opt_str(raw: Any, field_name: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise UsageError(f"{field_name} must be a string")
    s = raw.strip()
    return s or None


def _merge_unique(base: tuple[str, ...], extra: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys([*base, *extra]))


@dataclass
class TlateConfig:
    config_path: Path | None = None
    profile: str | None = None
    include_keys: tuple[str, ...] = ()
    exclude_keys: tuple[str, ...] = ()
    include_files: tuple[str, ...] = ()
    exclude_files: tuple[str, ...] = ()
    protect_patterns: tuple[str, ...] = ()
    max_chars: int | None = None
    max_lines: int | None = None
    max_bytes: int | None = None
    encoding: str | None = None
    glossary: str | None = None
    voice_bible: str | None = None
    source_lang: str | None = None
    target_lang: str | None = None
    format_options: dict[str, dict[str, Any]] = field(default_factory=dict)

    def compiled_protect_patterns(self) -> tuple[re.Pattern[str], ...]:
        compiled: list[re.Pattern[str]] = []
        for pat in self.protect_patterns:
            try:
                compiled.append(re.compile(pat))
            except re.error as exc:
                raise UsageError(f"invalid protect_patterns regex {pat!r}: {exc}") from exc
        return tuple(compiled)

    def key_allowed(self, key_path: str | None) -> bool:
        if not key_path:
            return True
        if any(_match_key_pattern(key_path, pat) for pat in self.exclude_keys):
            return False
        if self.include_keys:
            return any(_match_key_pattern(key_path, pat) for pat in self.include_keys)
        return True

    def file_allowed(self, rel_posix: str) -> bool:
        norm = rel_posix.replace("\\", "/").lstrip("/")
        if any(_match_file_pattern(norm, pat) for pat in self.exclude_files):
            return False
        if self.include_files:
            return any(_match_file_pattern(norm, pat) for pat in self.include_files)
        return True

    def resolve_path(self, raw: str | None) -> Path | None:
        if not raw:
            return None
        p = Path(raw)
        if p.is_absolute() or self.config_path is None:
            return p
        return (self.config_path.parent / p).resolve()

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_path": str(self.config_path) if self.config_path else None,
            "profile": self.profile,
            "include_keys": list(self.include_keys),
            "exclude_keys": list(self.exclude_keys),
            "include_files": list(self.include_files),
            "exclude_files": list(self.exclude_files),
            "protect_patterns": list(self.protect_patterns),
            "max_chars": self.max_chars,
            "max_lines": self.max_lines,
            "max_bytes": self.max_bytes,
            "encoding": self.encoding,
            "glossary": self.glossary,
            "voice_bible": self.voice_bible,
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "format_options": self.format_options,
        }


def find_config(start: Path | None = None) -> Path | None:
    """Search upward from ``start`` (or CWD) for ``tlate.toml``."""
    cur = Path(start).resolve() if start is not None else Path.cwd().resolve()
    if cur.is_file():
        cur = cur.parent
    for _ in range(8):
        cand = cur / CONFIG_FILENAME
        if cand.is_file():
            return cand
        if cur.parent == cur:
            break
        cur = cur.parent
    cwd_cand = Path.cwd().resolve() / CONFIG_FILENAME
    return cwd_cand if cwd_cand.is_file() else None


def _extract_layer(data: dict[str, Any]) -> dict[str, Any]:
    layer: dict[str, Any] = {}
    constraints = data.get("constraints") or data.get("limits") or {}
    if not isinstance(constraints, dict):
        raise UsageError("[constraints] in tlate.toml must be a table")
    merged_src = {**constraints, **data}
    if "profile" in merged_src:
        layer["profile"] = _as_opt_str(merged_src["profile"], "profile")
    for list_key in ("include_keys", "exclude_keys", "include_files", "exclude_files", "protect_patterns"):
        if list_key in merged_src:
            layer[list_key] = _as_str_tuple(merged_src[list_key], list_key)
    for int_key in ("max_chars", "max_lines", "max_bytes"):
        if int_key in merged_src:
            layer[int_key] = _as_pos_int(merged_src[int_key], int_key)
    for str_key in ("encoding", "glossary", "voice_bible", "source_lang", "target_lang"):
        if str_key in merged_src:
            layer[str_key] = _as_opt_str(merged_src[str_key], str_key)
    return layer


def _apply_layer(cfg: TlateConfig, layer: dict[str, Any], *, merge_lists: bool = True) -> None:
    for list_key in ("include_keys", "exclude_keys", "include_files", "exclude_files", "protect_patterns"):
        if list_key in layer:
            cur = getattr(cfg, list_key)
            val = _merge_unique(cur, layer[list_key]) if merge_lists else layer[list_key]
            setattr(cfg, list_key, val)
    for scalar_key in (
        "profile",
        "max_chars",
        "max_lines",
        "max_bytes",
        "encoding",
        "glossary",
        "voice_bible",
        "source_lang",
        "target_lang",
    ):
        if scalar_key in layer and layer[scalar_key] is not None:
            setattr(cfg, scalar_key, layer[scalar_key])


def load_config(
    path: Path | None = None,
    *,
    start: Path | None = None,
    profile: str | None = None,
) -> TlateConfig:
    """Load ``tlate.toml`` (or auto-discover from ``start``) and apply profile presets."""
    cfg_path: Path | None
    if path is not None:
        cfg_path = Path(path).resolve()
        if not cfg_path.is_file():
            raise InputError(f"config file not found: {cfg_path}")
    else:
        cfg_path = find_config(start)

    raw: dict[str, Any] = {}
    if cfg_path is not None:
        try:
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise UsageError(f"invalid TOML in {cfg_path}: {exc}") from exc
        if isinstance(parsed, dict):
            raw = parsed

    top_table = dict(raw)
    if isinstance(raw.get("tlate"), dict):
        top_table = {**raw, **raw["tlate"]}
    top_layer = _extract_layer(top_table)

    custom_profiles = raw.get("profiles") or {}
    if not isinstance(custom_profiles, dict):
        raise UsageError("[profiles] in tlate.toml must be a table")

    active_profile = profile or top_layer.get("profile")
    if active_profile is not None:
        if active_profile not in PROFILE_PRESETS and active_profile not in custom_profiles:
            known = sorted({*PROFILE_PRESETS, *custom_profiles})
            raise UsageError(f"unknown profile {active_profile!r}; available: {', '.join(known)}")

    cfg = TlateConfig(config_path=cfg_path, profile=active_profile)
    if active_profile and active_profile in PROFILE_PRESETS:
        _apply_layer(cfg, _extract_layer(PROFILE_PRESETS[active_profile]), merge_lists=True)
    if active_profile and active_profile in custom_profiles:
        prof_tbl = custom_profiles[active_profile]
        if not isinstance(prof_tbl, dict):
            raise UsageError(f"[profiles.{active_profile}] must be a table")
        _apply_layer(cfg, _extract_layer(prof_tbl), merge_lists=True)
    _apply_layer(cfg, top_layer, merge_lists=True)
    if profile is not None:
        cfg.profile = profile

    fmt_opts = raw.get("formats") or {}
    if not isinstance(fmt_opts, dict):
        raise UsageError("[formats] in tlate.toml must be a table")
    cfg.format_options = {
        str(k): dict(v) for k, v in fmt_opts.items() if isinstance(v, dict)
    }

    # Validate protect_patterns eagerly
    cfg.compiled_protect_patterns()
    return cfg
