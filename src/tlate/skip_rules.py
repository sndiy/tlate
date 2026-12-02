"""Conservative pre-LLM skip classification rules (Phase P3b).

False skips are worse than sending an extra segment to the model; whenever confidence is
not high, ``classify_skip_reason`` returns ``None`` so the segment stays ``pending``.
"""

from __future__ import annotations

import re
import unicodedata

from tlate.languages import LANGUAGE_PROFILES, normalize_lang, profile_for
from tlate.protect import EMAIL_RE, POSIX_PATH_RE, URL_RE, WIN_PATH_RE, strip_tokens

_PROTECT_TOKEN_RE = re.compile(r"⟦P\d+⟧")
_ALPHA_WORD_RE = re.compile(r"[^\W\d_]+")

_DATE_OR_TIMESTAMP_RE = re.compile(
    r"^(?:"
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}(?:\s+\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:\s*(?:AM|PM|am|pm))?)?"
    r"|\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?(?:\s*(?:AM|PM|am|pm))?"
    r"|\d{1,2}:\d{2}(?::\d{2})?[.,]\d+\s*-->\s*\d{1,2}:\d{2}(?::\d{2})?[.,]\d+"
    r")$"
)

_CLI_FLAG_RE = re.compile(r"^--[A-Za-z0-9][A-Za-z0-9_-]*$")
_SNAKE_OR_CONST_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+|_[A-Za-z0-9_]+)$")
_CAMEL_CASE_RE = re.compile(r"^[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*$")
_DOTTED_MULTI_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){2,}$")
_DOTTED_LOWER_RE = re.compile(r"^[a-z_][a-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$")
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")
_ASSET_FILENAME_RE = re.compile(
    r"^[A-Za-z0-9_./\\-]+\.(?:png|jpe?g|gif|webp|svg|bmp|ogg|wav|mp3|m4a|mp4|webm|ttf|otf|woff2?|json|ya?ml)$",
    re.IGNORECASE,
)
_SEMVER_RE = re.compile(r"^v?\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9.-]+)?$")
_LOCALE_RE = re.compile(r"^[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,2}$")
_CSS_OR_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")

_TECHNICAL_LEAF_KEYS = frozenset(
    {
        "id",
        "uuid",
        "guid",
        "sha",
        "sha256",
        "md5",
        "hash",
        "url",
        "uri",
        "href",
        "src",
        "icon",
        "icon_name",
        "iconname",
        "iconindex",
        "image",
        "image_path",
        "imagepath",
        "sprite",
        "texture",
        "audio",
        "bgm",
        "bgs",
        "sfx",
        "sound",
        "filename",
        "filepath",
        "file_path",
        "file_name",
        "asset",
        "asset_path",
        "color",
        "colour",
        "hex_color",
        "css_class",
        "classname",
        "font",
        "font_family",
        "locale",
        "lang_code",
        "language_code",
        "version",
        "semver",
        "timestamp",
        "created_at",
        "updated_at",
        "mime_type",
        "content_type",
        "facename",
        "charactername",
        "battlername",
        "parallaxname",
    }
)
_TECHNICAL_KEY_SUFFIXES = (
    "_id",
    "_url",
    "_uri",
    "_href",
    "_path",
    "_file",
    "_hash",
    "_uuid",
    "_guid",
    "_icon",
    "_image",
    "_audio",
    "_sprite",
    "_color",
    "_class",
    "_locale",
)


def _is_letter(ch: str) -> bool:
    return unicodedata.category(ch).startswith("L")


def _is_latin_letter(ch: str) -> bool:
    return _is_letter(ch) and "LATIN" in unicodedata.name(ch, "")


def _is_cjk_ideograph(code: int) -> bool:
    return (0x4E00 <= code <= 0x9FFF) or (0x3400 <= code <= 0x4DBF)


def _is_kana(code: int) -> bool:
    return (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF)


def _is_hangul(code: int) -> bool:
    return (0xAC00 <= code <= 0xD7AF) or (0x1100 <= code <= 0x11FF) or (0x3130 <= code <= 0x318F)


def _is_arabic(code: int) -> bool:
    return (
        (0x0600 <= code <= 0x06FF)
        or (0x0750 <= code <= 0x077F)
        or (0x08A0 <= code <= 0x08FF)
        or (0xFB50 <= code <= 0xFDFF)
        or (0xFE70 <= code <= 0xFEFF)
    )


def _is_hebrew(code: int) -> bool:
    return (0x0590 <= code <= 0x05FF) or (0xFB1D <= code <= 0xFB4F)


def _is_cyrillic(code: int) -> bool:
    return (0x0400 <= code <= 0x04FF) or (0x0500 <= code <= 0x052F)


def _is_thai(code: int) -> bool:
    return 0x0E00 <= code <= 0x0E7F


def _is_devanagari(code: int) -> bool:
    return 0x0900 <= code <= 0x097F


def _count_target_script_chars(text: str, tgt_code: str, script: str) -> int:
    base = tgt_code.split("-")[0]
    count = 0
    for ch in text:
        if not _is_letter(ch):
            continue
        code = ord(ch)
        if base == "ja":
            if _is_kana(code) or _is_cjk_ideograph(code):
                count += 1
        elif base == "zh":
            if _is_cjk_ideograph(code):
                count += 1
        elif base == "ko" or script == "cjk":
            if _is_hangul(code) or (base == "ko" and _is_cjk_ideograph(code)):
                count += 1
        elif script == "arabic":
            if _is_arabic(code):
                count += 1
        elif script == "hebrew":
            if _is_hebrew(code):
                count += 1
        elif script == "cyrillic":
            if _is_cyrillic(code):
                count += 1
        elif script == "thai":
            if _is_thai(code):
                count += 1
        elif script == "devanagari":
            if _is_devanagari(code):
                count += 1
    return count


def _is_code_or_identifier(token: str) -> bool:
    if not token or any(ch.isspace() for ch in token):
        return False
    return bool(
        _CLI_FLAG_RE.match(token)
        or _SNAKE_OR_CONST_RE.match(token)
        or _CAMEL_CASE_RE.match(token)
        or _DOTTED_MULTI_RE.match(token)
        or _DOTTED_LOWER_RE.match(token)
    )


def _is_already_target_language(stripped: str, source_lang: str, target_lang: str) -> bool:
    src = normalize_lang(source_lang, allow_auto=True)
    tgt = normalize_lang(target_lang, allow_auto=False)
    tgt_prof = profile_for(tgt)
    tgt_base = tgt.split("-")[0]

    if tgt_prof.script != "latin":
        letters = [ch for ch in stripped if _is_letter(ch)]
        total_letters = len(letters)
        if total_letters < 10:
            return False
        tgt_chars = _count_target_script_chars(stripped, tgt, tgt_prof.script)
        if tgt_chars < 10:
            return False
        if (tgt_chars / total_letters) < 0.85:
            return False
        latin_letters = sum(1 for ch in letters if _is_latin_letter(ch))
        if (latin_letters / total_letters) >= 0.10:
            return False
        if src != "auto" and src != tgt:
            src_prof = profile_for(src)
            if tgt_base == "ja" and src.split("-")[0] == "zh":
                if not any(_is_kana(ord(ch)) for ch in letters):
                    return False
            elif src_prof.script == tgt_prof.script:
                if src_prof.stopwords and tgt_prof.stopwords:
                    words = _ALPHA_WORD_RE.findall(stripped)
                    tgt_hits = sum(1 for w in words if w in tgt_prof.stopwords)
                    src_hits = sum(1 for w in words if w in src_prof.stopwords)
                    if tgt_hits < 3 or tgt_hits < 4 * max(src_hits, 1):
                        return False
                else:
                    return False
        return True

    if not tgt_prof.stopwords:
        return False

    words = _ALPHA_WORD_RE.findall(stripped.lower())
    if len(words) < 8:
        return False
    tgt_hits = sum(1 for w in words if w in tgt_prof.stopwords)
    if tgt_hits < 3 or (tgt_hits / len(words)) < 0.25:
        return False

    if src != "auto":
        src_prof = profile_for(src)
        if src_prof.stopwords:
            src_hits = sum(1 for w in words if w in src_prof.stopwords)
            return tgt_hits >= 4 * max(src_hits, 1)

    for code, prof in LANGUAGE_PROFILES.items():
        if code.split("-")[0] == tgt_base or prof.script != "latin" or not prof.stopwords:
            continue
        if sum(1 for w in words if w in prof.stopwords) >= 2:
            return False
    return True


def classify_key_skip_reason(key_path: str | None, compact_text: str) -> str | None:
    """Conservatively skip non-translatable technical/asset key values when text is non-prosaic."""
    if not key_path or not compact_text:
        return None
    leaf = key_path.rsplit(".", 1)[-1].strip().lower()
    if leaf not in _TECHNICAL_LEAF_KEYS and not leaf.endswith(_TECHNICAL_KEY_SUFFIXES):
        return None
    val = compact_text.strip()
    if (
        _HEX_COLOR_RE.match(val)
        or _ASSET_FILENAME_RE.match(val)
        or _SEMVER_RE.match(val)
        or _CSS_OR_SLUG_RE.match(val)
        or (leaf in {"locale", "lang_code", "language_code"} and _LOCALE_RE.match(val))
    ):
        return "non_translatable_key"
    has_sentence_punct = any(ch in val for ch in ".!?。！？")
    if len(val.split()) <= 3 and not has_sentence_punct:
        return "non_translatable_key"
    return None


def classify_skip_reason(
    masked_text: str,
    *,
    source_lang: str = "auto",
    target_lang: str | None = None,
    key: str | None = None,
    config=None,
) -> str | None:
    """Return a conservative skip reason string or ``None`` if the segment should be translated."""
    if config is not None and key and not config.key_allowed(key):
        return "excluded_by_config"

    if not masked_text or not masked_text.strip():
        return "empty_or_whitespace"

    stripped = strip_tokens(masked_text)
    compact = stripped.strip()
    if not compact:
        if _PROTECT_TOKEN_RE.search(masked_text):
            return "url_or_email_or_path"
        return "empty_or_whitespace"

    if (
        URL_RE.fullmatch(compact)
        or EMAIL_RE.fullmatch(compact)
        or WIN_PATH_RE.fullmatch(compact)
        or POSIX_PATH_RE.fullmatch(compact)
    ):
        return "url_or_email_or_path"

    if _DATE_OR_TIMESTAMP_RE.match(compact):
        return "date_or_timestamp"

    if not any(_is_letter(ch) for ch in compact):
        return "numbers_or_symbols_only"

    if _is_code_or_identifier(compact):
        return "code_or_identifier"

    key_reason = classify_key_skip_reason(key, compact)
    if key_reason is not None:
        return key_reason

    if target_lang is not None and _is_already_target_language(compact, source_lang, target_lang):
        return "already_target_language"

    return None
