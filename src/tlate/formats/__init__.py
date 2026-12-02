"""Handler registry. Handler modules import optional dependencies lazily."""

from __future__ import annotations

import importlib
import importlib.metadata
import warnings
from pathlib import Path

from tlate.errors import UnsupportedFormatError
from tlate.formats.base import FormatHandler

ENTRY_POINT_GROUP = "tlate.formats"

# (module, class) in priority order; the first handler whose extension and sniff match wins.
_SPECS = [
    ("tlate.formats.markdown", "MarkdownHandler"),
    ("tlate.formats.webfmt", "MdxHandler"),
    ("tlate.formats.plaintext", "PlainTextHandler"),
    ("tlate.formats.subtitles", "SrtHandler"),
    ("tlate.formats.subtitles", "VttHandler"),
    ("tlate.formats.gamefmt", "AssSubtitleHandler"),
    ("tlate.formats.gamefmt", "RpgMakerJsonHandler"),
    ("tlate.formats.jsonfmt", "JsonHandler"),
    ("tlate.formats.jsonfmt", "ArbHandler"),
    ("tlate.formats.webfmt", "JsoncHandler"),
    ("tlate.formats.webfmt", "JsTsLocaleHandler"),
    ("tlate.formats.yamlfmt", "YamlHandler"),
    ("tlate.formats.inifmt", "PropertiesHandler"),
    ("tlate.formats.inifmt", "IniHandler"),
    ("tlate.formats.inifmt", "TomlHandler"),
    ("tlate.formats.applefmt", "AppleStringsHandler"),
    ("tlate.formats.applefmt", "AppleXcstringsHandler"),
    ("tlate.formats.xliff", "XliffHandler"),
    ("tlate.formats.xliff", "ResxHandler"),
    ("tlate.formats.csvfmt", "CsvHandler"),
    ("tlate.formats.csvfmt", "TsvHandler"),
    ("tlate.formats.po", "PoHandler"),
    ("tlate.formats.androidxml", "AndroidXmlHandler"),
    ("tlate.formats.gamefmt", "RenpyHandler"),
    ("tlate.formats.gamefmt", "LuaLocaleHandler"),
    ("tlate.formats.gamefmt", "YarnInkHandler"),
    ("tlate.formats.gamefmt", "DeclarativeScriptHandler"),
    ("tlate.formats.ooxml", "DocxHandler"),
    ("tlate.formats.ooxml", "PptxHandler"),
    ("tlate.formats.ooxml", "XlsxHandler"),
    ("tlate.formats.html", "HtmlHandler"),
    ("tlate.formats.epub", "EpubHandler"),
    ("tlate.formats.pdf", "PdfHandler"),
]

_cache: list[FormatHandler] | None = None


def reset_handler_cache() -> None:
    """Clear the cached format handler list (mainly for tests and plugin reloads)."""
    global _cache
    _cache = None


def _load_entrypoint_handlers(existing_names: set[str]) -> list[FormatHandler]:
    """Discover third-party format handlers via ``tlate.formats`` entry points."""
    try:
        eps = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
    except Exception as exc:
        warnings.warn(
            f"Failed to query {ENTRY_POINT_GROUP} entry points: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        return []

    loaded: list[FormatHandler] = []
    for ep in eps:
        try:
            obj = ep.load()
            inst = obj() if isinstance(obj, type) else obj
        except Exception as exc:
            warnings.warn(
                f"Failed to load {ENTRY_POINT_GROUP} plugin {ep.name!r}: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        if not isinstance(inst, FormatHandler):
            warnings.warn(
                f"Ignoring {ENTRY_POINT_GROUP} plugin {ep.name!r}: expected FormatHandler, "
                f"got {type(inst).__name__}",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        if inst.name in existing_names:
            warnings.warn(
                f"Ignoring {ENTRY_POINT_GROUP} plugin {ep.name!r}: handler name {inst.name!r} "
                "conflicts with an already registered handler.",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        existing_names.add(inst.name)
        loaded.append(inst)
    return loaded


def all_handlers() -> list[FormatHandler]:
    global _cache
    if _cache is None:
        handlers = []
        for mod, cls in _SPECS:
            try:
                module = importlib.import_module(mod)
            except ModuleNotFoundError as exc:
                if exc.name and exc.name.startswith("tlate"):
                    continue  # handler not implemented yet
                raise
            handlers.append(getattr(module, cls)())
        handlers.extend(_load_entrypoint_handlers({h.name for h in handlers}))
        _cache = handlers
    return _cache


def get_handler(name: str) -> FormatHandler:
    for h in all_handlers():
        if h.name == name:
            return h
    raise UnsupportedFormatError(f"unknown format: {name!r}")


def handler_for_path(path: Path, fmt: str | None = None, *, config=None) -> FormatHandler:
    if fmt:
        return get_handler(fmt)
    ext = Path(path).suffix.lower()
    if config is not None:
        script_cfg = config.format_options.get("script") if hasattr(config, "format_options") else None
        if isinstance(script_cfg, dict):
            exts = {str(e).lower() for e in (script_cfg.get("extensions") or ())}
            if ext and ext in exts:
                return get_handler("custom-script")
    candidates = [h for h in all_handlers() if ext in h.extensions]
    for h in candidates:
        if h.sniff(Path(path)):
            return h
    supported = sorted({e for h in all_handlers() for e in h.extensions})
    raise UnsupportedFormatError(
        f"unsupported file type {ext or '(none)'!r} for {Path(path).name}. Supported: {' '.join(supported)}"
    )
