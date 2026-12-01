"""Handler registry. Handler modules import optional dependencies lazily."""

from __future__ import annotations

import importlib
from pathlib import Path

from tlate.errors import UnsupportedFormatError
from tlate.formats.base import FormatHandler

# (module, class) in priority order; the first handler whose extension and sniff match wins.
_SPECS = [
    ("tlate.formats.markdown", "MarkdownHandler"),
    ("tlate.formats.plaintext", "PlainTextHandler"),
    ("tlate.formats.subtitles", "SrtHandler"),
    ("tlate.formats.subtitles", "VttHandler"),
    ("tlate.formats.jsonfmt", "JsonHandler"),
    ("tlate.formats.jsonfmt", "ArbHandler"),
    ("tlate.formats.yamlfmt", "YamlHandler"),
    ("tlate.formats.po", "PoHandler"),
    ("tlate.formats.androidxml", "AndroidXmlHandler"),
    ("tlate.formats.ooxml", "DocxHandler"),
    ("tlate.formats.ooxml", "PptxHandler"),
    ("tlate.formats.ooxml", "XlsxHandler"),
    ("tlate.formats.html", "HtmlHandler"),
    ("tlate.formats.epub", "EpubHandler"),
    ("tlate.formats.pdf", "PdfHandler"),
]

_cache: list[FormatHandler] | None = None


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
        _cache = handlers
    return _cache


def get_handler(name: str) -> FormatHandler:
    for h in all_handlers():
        if h.name == name:
            return h
    raise UnsupportedFormatError(f"unknown format: {name!r}")


def handler_for_path(path: Path, fmt: str | None = None) -> FormatHandler:
    if fmt:
        return get_handler(fmt)
    ext = Path(path).suffix.lower()
    candidates = [h for h in all_handlers() if ext in h.extensions]
    for h in candidates:
        if h.sniff(Path(path)):
            return h
    supported = sorted({e for h in all_handlers() for e in h.extensions})
    raise UnsupportedFormatError(
        f"unsupported file type {ext or '(none)'!r} for {Path(path).name}. Supported: {' '.join(supported)}"
    )
