"""PDF font mapping, glyph coverage checks, and target-language CSS line-breaking rules.

PyMuPDF remains an optional dependency and is imported lazily inside functions so importing
this module never requires third-party packages at startup.
"""

from __future__ import annotations

import unicodedata

from tlate.errors import DependencyMissingError

# Documented PyMuPDF / MuPDF bundled font mapping and license notices.
# Optional extra ``pymupdf-fonts`` is licensed under SIL OFL-1.1.
FONT_REGISTRY: dict[str, dict[str, str]] = {
    "helv": {
        "family": "Nimbus Sans",
        "source": "MuPDF bundled Base-14",
        "license": "URW / GNU AGPL-3.0 (bundled in MuPDF)",
    },
    "tiro": {
        "family": "Nimbus Roman",
        "source": "MuPDF bundled Base-14",
        "license": "URW / GNU AGPL-3.0 (bundled in MuPDF)",
    },
    "cour": {
        "family": "Nimbus Mono",
        "source": "MuPDF bundled Base-14",
        "license": "URW / GNU AGPL-3.0 (bundled in MuPDF)",
    },
    "cjk": {
        "family": "Droid Sans Fallback",
        "source": "MuPDF bundled CJK (alias: japan)",
        "license": "Apache-2.0 (bundled in MuPDF)",
    },
    "japan": {
        "family": "Droid Sans Fallback",
        "source": "MuPDF bundled CJK",
        "license": "Apache-2.0 (bundled in MuPDF)",
    },
    "Noto Naskh Arabic": {
        "family": "Noto Naskh Arabic",
        "source": "MuPDF Story bundled font",
        "license": "SIL OFL-1.1 (bundled in MuPDF Story)",
    },
    "Noto Serif Hebrew": {
        "family": "Noto Serif Hebrew",
        "source": "MuPDF Story bundled font",
        "license": "SIL OFL-1.1 (bundled in MuPDF Story)",
    },
    "Noto Serif Thai": {
        "family": "Noto Serif Thai",
        "source": "MuPDF Story bundled font",
        "license": "SIL OFL-1.1 (bundled in MuPDF Story)",
    },
    "Charis SIL": {
        "family": "Charis SIL",
        "source": "MuPDF Story bundled font",
        "license": "SIL OFL-1.1 (bundled in MuPDF Story)",
    },
    "pymupdf-fonts": {
        "family": "pymupdf-fonts (optional extra)",
        "source": "External optional package",
        "license": "SIL OFL-1.1",
    },
}

_RTL_LANGS = frozenset({"ar", "he", "fa", "ur"})
_CJK_LANGS = frozenset({"ja", "zh", "ko"})
_CJK_THAI_LANGS = frozenset({"ja", "zh", "ko", "th"})
_CYRILLIC_LANGS = frozenset({"ru", "uk", "bg", "sr", "be"})
_VALID_ALIGNS = frozenset({"left", "center", "right", "justify"})


def _pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError as exc:
        raise DependencyMissingError(
            "PyMuPDF is not installed. Install optional extra: pip install 'tlate[pdf]'"
        ) from exc


def _is_arabic_codepoint(cp: int) -> bool:
    return (
        (0x0600 <= cp <= 0x06FF)
        or (0x0750 <= cp <= 0x077F)
        or (0x08A0 <= cp <= 0x08FF)
        or (0xFB50 <= cp <= 0xFDFF)
        or (0xFE70 <= cp <= 0xFEFF)
    )


def _is_hebrew_codepoint(cp: int) -> bool:
    return (0x0590 <= cp <= 0x05FF) or (0xFB1D <= cp <= 0xFB4F)


def _is_thai_codepoint(cp: int) -> bool:
    return 0x0E00 <= cp <= 0x0E7F


def _is_cyrillic_codepoint(cp: int) -> bool:
    return (0x0400 <= cp <= 0x04FF) or (0x0500 <= cp <= 0x052F)


def _is_bidi_or_format_char(ch: str) -> bool:
    return ch.isspace() or unicodedata.category(ch).startswith("C")


def check_glyph_coverage(text: str, target_lang: str, *, serif: bool = False) -> dict:
    """Check whether bundled MuPDF / Story fonts cover all non-whitespace glyphs in ``text``."""
    fitz = _pymupdf()
    lang_norm = (target_lang or "und").strip().lower()
    base_lang = lang_norm.split("-")[0]

    latin_key = "tiro" if serif else "helv"
    latin_font = fitz.Font(latin_key)
    cjk_font: object | None = None

    def _get_cjk():
        nonlocal cjk_font
        if cjk_font is None:
            cjk_font = fitz.Font("cjk")
        return cjk_font

    missing: list[str] = []
    seen_missing: set[str] = set()
    fallback_used: str | None = None

    if base_lang in _CJK_LANGS:
        primary_key = "cjk"
        cjk = _get_cjk()
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if cjk.has_glyph(cp):
                continue
            if latin_font.has_glyph(cp):
                fallback_used = FONT_REGISTRY[latin_key]["family"]
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)
    elif base_lang in {"ar", "fa", "ur"}:
        primary_key = "Noto Naskh Arabic"
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if _is_arabic_codepoint(cp):
                continue
            if latin_font.has_glyph(cp):
                fallback_used = FONT_REGISTRY[latin_key]["family"]
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)
    elif base_lang == "he":
        primary_key = "Noto Serif Hebrew"
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if _is_hebrew_codepoint(cp):
                continue
            if latin_font.has_glyph(cp):
                fallback_used = FONT_REGISTRY[latin_key]["family"]
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)
    elif base_lang == "th":
        primary_key = "Noto Serif Thai"
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if _is_thai_codepoint(cp):
                continue
            if latin_font.has_glyph(cp):
                fallback_used = FONT_REGISTRY[latin_key]["family"]
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)
    elif base_lang in _CYRILLIC_LANGS:
        primary_key = "Charis SIL"
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if _is_cyrillic_codepoint(cp) or latin_font.has_glyph(cp):
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)
    else:
        primary_key = latin_key
        for ch in text:
            if _is_bidi_or_format_char(ch):
                continue
            cp = ord(ch)
            if latin_font.has_glyph(cp):
                continue
            cjk = _get_cjk()
            if cjk.has_glyph(cp):
                fallback_used = FONT_REGISTRY["cjk"]["family"]
                continue
            if ch not in seen_missing:
                seen_missing.add(ch)
                missing.append(ch)

    meta = FONT_REGISTRY[primary_key]
    return {
        "covered": len(missing) == 0,
        "missing_chars": missing,
        "font_family": meta["family"],
        "fallback_used": fallback_used,
        "license_note": meta["license"],
    }


def line_break_css(target_lang: str, align: str = "left") -> str:
    """Return CSS line-breaking, bidi, and alignment rules for ``target_lang``."""
    base_lang = (target_lang or "und").strip().lower().split("-")[0]
    is_rtl = base_lang in _RTL_LANGS

    eff_align = (align or "left").strip().lower()
    if eff_align not in _VALID_ALIGNS:
        eff_align = "left"
    if is_rtl and eff_align == "left":
        eff_align = "right"

    if base_lang in _CJK_THAI_LANGS:
        wrap_css = "overflow-wrap: anywhere; word-break: break-all;"
    elif is_rtl:
        wrap_css = "direction: rtl; unicode-bidi: plaintext;"
    else:
        wrap_css = "overflow-wrap: break-word; hyphens: auto;"

    return f"{wrap_css} text-align: {eff_align};"
