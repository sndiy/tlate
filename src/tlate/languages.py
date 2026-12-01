"""Language pack loader, BCP-47 normalization, validation, script detection, and pair heuristics."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from tlate.errors import UsageError

_LANG_RE = re.compile(r"^[A-Za-z]{2}$")
_SCRIPT_RE = re.compile(r"^[A-Za-z]{4}$")
_REGION_RE = re.compile(r"^(?:[A-Za-z]{2}|\d{3})$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_VALID_SCRIPTS = frozenset(
    {"latin", "cjk", "arabic", "hebrew", "cyrillic", "thai", "devanagari", "other"}
)
_VALID_STATUSES = frozenset({"draft", "reviewed"})

# Arabic, Hebrew, Syriac, Thaana, and RTL presentation forms
_RTL_RE = re.compile(
    r"[\u0590-\u05FF\u0600-\u06FF\u0700-\u074F\u0750-\u077F\u0780-\u07BF\u0870-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]"
)

_REQUIRED_TYPOGRAPHY_KEYS = (
    "quotation_marks",
    "punctuation_spacing",
    "decimal_separator",
    "thousands_separator",
    "date_format",
    "time_format",
    "currency_format",
    "unit_format",
    "ellipsis",
    "list_punctuation",
    "capitalization",
    "abbreviations",
)
_REQUIRED_QUOTATION_KEYS = ("primary_open", "primary_close", "secondary_open", "secondary_close")
_REQUIRED_SCRIPT_RULE_KEYS = (
    "rtl",
    "no_space_script",
    "line_break_rule",
    "word_break_rule",
    "shaping",
    "font_requirements",
)


@dataclass(frozen=True)
class LanguageProfile:
    code: str
    name: str
    bcp47_locale: str
    hunspell_dict: str | None
    script: str
    rtl: bool
    plural_forms: str
    subtitle_max_cps: float
    subtitle_max_line_chars: int
    stopwords: frozenset[str] = frozenset()
    status: str = "generic"  # "draft" | "reviewed" | "generic"
    needs_native_review: bool = True
    known_gaps: tuple[str, ...] = ()
    expansion_ratio: dict[str, Any] = field(default_factory=dict)
    typography: dict[str, Any] = field(default_factory=dict)
    script_rules: dict[str, Any] = field(default_factory=dict)
    do_not_translate_rules: tuple[str, ...] = ()
    is_generic: bool = False


def find_languages_dir() -> Path | None:
    """Locate the canonical ``languages/`` directory (repo root first, then packaged ``languages_data``)."""
    repo_cand = Path(__file__).resolve().parents[2] / "languages"
    if repo_cand.is_dir() and any(repo_cand.glob("*/pack.json")):
        return repo_cand
    try:
        pkg_cand = Path(str(resources.files("tlate").joinpath("languages_data")))
        if pkg_cand.is_dir() and any(pkg_cand.glob("*/pack.json")):
            return pkg_cand
    except Exception:
        pass
    return None


def _profile_from_pack_data(data: dict[str, Any]) -> LanguageProfile:
    sub = data.get("subtitle") or {}
    return LanguageProfile(
        code=str(data["code"]),
        name=str(data["name"]),
        bcp47_locale=str(data["bcp47_locale"]),
        hunspell_dict=data.get("hunspell_dict"),
        script=str(data["script"]),
        rtl=bool(data["rtl"]),
        plural_forms=str(data["plural_forms"]),
        subtitle_max_cps=float(sub["max_cps"]),
        subtitle_max_line_chars=int(sub["max_line_chars"]),
        stopwords=frozenset(str(w) for w in (data.get("stopwords") or ())),
        status=str(data.get("status", "draft")),
        needs_native_review=bool(data.get("needs_native_review", True)),
        known_gaps=tuple(str(g) for g in (data.get("known_gaps") or ())),
        expansion_ratio=dict(data.get("expansion_ratio") or {}),
        typography=dict(data.get("typography") or {}),
        script_rules=dict(data.get("script_rules") or {}),
        do_not_translate_rules=tuple(str(r) for r in (data.get("do_not_translate_rules") or ())),
        is_generic=False,
    )


def load_language_profiles(languages_dir: Path | None = None) -> dict[str, LanguageProfile]:
    """Load all language packs from ``languages_dir`` (or discovered pack directory)."""
    root = languages_dir or find_languages_dir()
    if root is None or not root.is_dir():
        return {}
    profiles: dict[str, LanguageProfile] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        pack_file = entry / "pack.json"
        if not pack_file.is_file():
            continue
        data = json.loads(pack_file.read_text(encoding="utf-8"))
        prof = _profile_from_pack_data(data)
        profiles[prof.code] = prof
    return profiles


LANGUAGE_PROFILES: dict[str, LanguageProfile] = load_language_profiles()


def reload_language_profiles(languages_dir: Path | None = None) -> dict[str, LanguageProfile]:
    """Reload ``LANGUAGE_PROFILES`` in place (useful for tests)."""
    loaded = load_language_profiles(languages_dir)
    LANGUAGE_PROFILES.clear()
    LANGUAGE_PROFILES.update(loaded)
    return LANGUAGE_PROFILES


def normalize_lang(code: str, *, allow_auto: bool = False) -> str:
    """Validate and canonicalize an ISO 639-1 / BCP-47 language code."""
    if not isinstance(code, str):
        raise UsageError(f"invalid language code: {code!r}")
    cleaned = code.strip().replace("_", "-")
    if not cleaned:
        raise UsageError("language code cannot be empty")
    if cleaned.lower() == "auto":
        if allow_auto:
            return "auto"
        raise UsageError("'auto' is not allowed as a target language")

    parts = cleaned.split("-")
    if not _LANG_RE.match(parts[0]):
        raise UsageError(f"invalid language code: {code!r} (expected ISO 639-1 / BCP-47, e.g. en, id, ja, pt-BR)")
    lang = parts[0].lower()
    if len(parts) == 1:
        return lang
    if len(parts) == 2:
        sub = parts[1]
        if _SCRIPT_RE.match(sub):
            return f"{lang}-{sub.title()}"
        if _REGION_RE.match(sub):
            return f"{lang}-{sub.upper()}"
        raise UsageError(f"invalid language code subtag in {code!r}")
    if len(parts) == 3:
        script, region = parts[1], parts[2]
        if _SCRIPT_RE.match(script) and _REGION_RE.match(region):
            return f"{lang}-{script.title()}-{region.upper()}"
        raise UsageError(f"invalid language code subtags in {code!r}")
    raise UsageError(f"invalid language code: {code!r}")


def lang_file_tag(code: str) -> str:
    """Return an uppercase filesystem-safe tag (e.g. id -> ID, pt-BR -> PT-BR, zh-Hans -> ZH-HANS)."""
    return normalize_lang(code, allow_auto=True).upper()


def profile_for(code: str) -> LanguageProfile:
    """Return a LanguageProfile for ``code``, falling back cleanly to generic mode for any BCP-47 tag."""
    canon = normalize_lang(code, allow_auto=False)
    if canon in LANGUAGE_PROFILES:
        return LANGUAGE_PROFILES[canon]

    parts = canon.split("-")
    base = parts[0]
    if base in LANGUAGE_PROFILES:
        bp = LANGUAGE_PROFILES[base]
        locale = canon if "-" in canon else bp.bcp47_locale
        return LanguageProfile(
            code=canon,
            name=bp.name,
            bcp47_locale=locale,
            hunspell_dict=bp.hunspell_dict,
            script=bp.script,
            rtl=bp.rtl,
            plural_forms=bp.plural_forms,
            subtitle_max_cps=bp.subtitle_max_cps,
            subtitle_max_line_chars=bp.subtitle_max_line_chars,
            stopwords=bp.stopwords,
            status=bp.status,
            needs_native_review=bp.needs_native_review,
            known_gaps=bp.known_gaps,
            expansion_ratio=bp.expansion_ratio,
            typography=bp.typography,
            script_rules=bp.script_rules,
            do_not_translate_rules=bp.do_not_translate_rules,
            is_generic=bp.is_generic,
        )

    script = "latin"
    rtl = False
    max_cps = 17.0
    max_chars = 42
    if len(parts) >= 2 and len(parts[1]) == 4:
        sc = parts[1]
        if sc == "Arab":
            script, rtl = "arabic", True
        elif sc == "Hebr":
            script, rtl = "hebrew", True
        elif sc in {"Hans", "Hant", "Jpan", "Hani", "Kore"}:
            script, max_cps, max_chars = "cjk", 12.0, 18
        elif sc == "Cyrl":
            script = "cyrillic"
        elif sc == "Thai":
            script = "thai"
        elif sc == "Deva":
            script = "devanagari"
        elif sc != "Latn":
            script = "other"

    return LanguageProfile(
        code=canon,
        name=canon.upper(),
        bcp47_locale=canon,
        hunspell_dict=None,
        script=script,
        rtl=rtl,
        plural_forms="nplurals=2; plural=(n != 1);",
        subtitle_max_cps=max_cps,
        subtitle_max_line_chars=max_chars,
        status="generic",
        needs_native_review=True,
        known_gaps=(
            f"No language pack exists for '{canon}'; running in generic BCP-47 fallback mode.",
            "No stopword list, typography/punctuation rules, pair-specific expansion overrides, "
            "or Hunspell dictionary.",
        ),
        is_generic=True,
    )


def pack_qa_status(code: str) -> tuple[str, list[str], str | None]:
    """Return ``(status, unchecked_rules, stderr_warning)`` for target language ``code``."""
    prof = profile_for(code)
    status = "generic" if prof.is_generic else prof.status
    unchecked: list[str] = []
    warning: str | None = None

    if prof.is_generic:
        unchecked = [
            f"No language pack found for '{prof.code}' (generic BCP-47 fallback mode).",
            "Language-specific stopwords, typography/quotation/spacing checks, and Hunspell dictionary "
            "were not applied.",
            "Pair-specific expansion bounds fell back to script-level defaults; no target style guide was loaded.",
        ]
        warning = (
            f"Target language '{prof.code}' has no language pack (running in generic mode); "
            "stopwords, locale typography rules, spellcheck, and style-guide checks are not enforced."
        )
    elif prof.status == "draft":
        unchecked = list(prof.known_gaps) or [
            f"Language pack '{prof.code}' is marked 'draft' and awaiting review."
        ]
        if prof.hunspell_dict is None:
            msg = f"No Hunspell dictionary configured for '{prof.code}'; spellcheck is skipped."
            if msg not in unchecked:
                unchecked.append(msg)
        warning = (
            f"Language pack '{prof.code}' ({prof.name}) has status 'draft'"
            + (" [needs_native_review]" if prof.needs_native_review else "")
            + "; verify register, typography, and terminology manually."
        )
    return status, unchecked, warning


def expansion_bounds(src_lang: str, tgt_lang: str) -> tuple[float, float]:
    """Return expected target/source character length ratio bounds ``(min_ratio, max_ratio)``."""
    src = normalize_lang(src_lang, allow_auto=True)
    tgt = normalize_lang(tgt_lang, allow_auto=False)

    if src != "auto" and src == tgt:
        return (0.75, 1.35)

    tgt_prof = profile_for(tgt)
    if not tgt_prof.is_generic and tgt_prof.expansion_ratio:
        pairs = tgt_prof.expansion_ratio.get("pairs") or {}
        src_base = src.split("-")[0]
        for key in (src, src_base):
            if key in pairs and isinstance(pairs[key], (list, tuple)) and len(pairs[key]) == 2:
                return (float(pairs[key][0]), float(pairs[key][1]))

    src_script = "latin" if src == "auto" else profile_for(src).script
    tgt_script = tgt_prof.script

    if tgt_script == "cjk" and src_script != "cjk":
        return (0.20, 1.00)
    if src_script == "cjk" and tgt_script != "cjk":
        return (1.00, 4.50)
    if tgt_script == "cjk" and src_script == "cjk":
        return (0.40, 1.80)
    if tgt_script in ("arabic", "hebrew") and src_script not in ("arabic", "hebrew"):
        return (0.55, 1.50)
    if src_script in ("arabic", "hebrew") and tgt_script not in ("arabic", "hebrew"):
        return (0.75, 1.80)
    if not tgt_prof.is_generic and tgt_prof.expansion_ratio:
        default_bounds = tgt_prof.expansion_ratio.get("default")
        if isinstance(default_bounds, (list, tuple)) and len(default_bounds) == 2 and src_script == "latin":
            return (float(default_bounds[0]), float(default_bounds[1]))
    if src_script == "latin" and tgt_script == "latin":
        return (0.70, 1.60)
    return (0.55, 1.70)


def output_token_ratio(src_lang: str, tgt_lang: str) -> float:
    """Return estimated output-to-input token ratio for batch planning."""
    src = normalize_lang(src_lang, allow_auto=True)
    tgt = normalize_lang(tgt_lang, allow_auto=False)

    if src in ("en", "auto") and tgt == "id":
        return 1.25
    if src == "id" and tgt == "en":
        return 0.90
    if src != "auto" and src == tgt:
        return 1.00

    tgt_prof = profile_for(tgt)
    src_script = "latin" if src == "auto" else profile_for(src).script
    tgt_script = tgt_prof.script

    if tgt_script == "cjk" and src_script != "cjk":
        return 1.10
    if src_script == "cjk" and tgt_script != "cjk":
        return 1.35
    if tgt_script in ("arabic", "hebrew"):
        return 1.20
    if src_script == "latin" and tgt_script == "latin":
        return 1.20
    return 1.20


def has_rtl_chars(text: str) -> bool:
    """Return True if ``text`` contains Arabic, Hebrew, Syriac, or Thaana script characters."""
    return bool(_RTL_RE.search(text))


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _valid_bounds(val: Any) -> bool:
    if not isinstance(val, list) or len(val) != 2:
        return False
    a, b = val
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and 0 < float(a) <= float(b)


def validate_language_pack(pack_dir: Path) -> list[str]:
    """Validate one language pack directory ``languages/<bcp47>/``. Returns error messages."""
    pack_dir = Path(pack_dir)
    errors: list[str] = []
    if not pack_dir.is_dir():
        return [f"{pack_dir}: not a directory"]

    for req_file in ("pack.json", "style-guide.md", "glossary-template.md"):
        fp = pack_dir / req_file
        if not fp.is_file():
            errors.append(f"{pack_dir.name}: missing required file {req_file}")
        elif fp.stat().st_size == 0:
            errors.append(f"{pack_dir.name}: {req_file} is empty")

    pack_json = pack_dir / "pack.json"
    if not pack_json.is_file():
        return errors

    try:
        data = json.loads(pack_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [*errors, f"{pack_dir.name}: invalid pack.json: {exc}"]

    if not isinstance(data, dict):
        return [*errors, f"{pack_dir.name}: pack.json must be a JSON object"]

    code = data.get("code")
    if not _is_non_empty_str(code):
        errors.append(f"{pack_dir.name}: 'code' must be a non-empty string")
    else:
        if code != pack_dir.name:
            errors.append(f"{pack_dir.name}: 'code' {code!r} does not match directory name {pack_dir.name!r}")
        try:
            canon = normalize_lang(code, allow_auto=False)
            if canon != code:
                errors.append(f"{pack_dir.name}: 'code' {code!r} is not canonical BCP-47 ({canon!r})")
        except UsageError as exc:
            errors.append(f"{pack_dir.name}: {exc}")

    for key in ("name", "bcp47_locale", "plural_forms"):
        if not _is_non_empty_str(data.get(key)):
            errors.append(f"{pack_dir.name}: '{key}' must be a non-empty string")

    status = data.get("status")
    if status not in _VALID_STATUSES:
        errors.append(f"{pack_dir.name}: 'status' must be one of {sorted(_VALID_STATUSES)}, got {status!r}")
    elif status == "reviewed":
        if not _is_non_empty_str(data.get("reviewer")):
            errors.append(f"{pack_dir.name}: status 'reviewed' requires non-empty 'reviewer'")
        rev_date = data.get("review_date")
        if not _is_non_empty_str(rev_date) or not _ISO_DATE_RE.match(str(rev_date).strip()):
            errors.append(f"{pack_dir.name}: status 'reviewed' requires 'review_date' in YYYY-MM-DD format")

    if not isinstance(data.get("needs_native_review"), bool):
        errors.append(f"{pack_dir.name}: 'needs_native_review' must be a boolean")

    known_gaps = data.get("known_gaps")
    if not isinstance(known_gaps, list) or not all(isinstance(g, str) for g in known_gaps):
        errors.append(f"{pack_dir.name}: 'known_gaps' must be a list of strings")

    hunspell = data.get("hunspell_dict")
    if hunspell is not None and not _is_non_empty_str(hunspell):
        errors.append(f"{pack_dir.name}: 'hunspell_dict' must be null or a non-empty string")

    script = data.get("script")
    if script not in _VALID_SCRIPTS:
        errors.append(f"{pack_dir.name}: 'script' must be one of {sorted(_VALID_SCRIPTS)}, got {script!r}")

    rtl = data.get("rtl")
    if not isinstance(rtl, bool):
        errors.append(f"{pack_dir.name}: 'rtl' must be a boolean")

    sub = data.get("subtitle")
    if not isinstance(sub, dict):
        errors.append(f"{pack_dir.name}: 'subtitle' must be an object")
    else:
        cps = sub.get("max_cps")
        mlc = sub.get("max_line_chars")
        if not isinstance(cps, (int, float)) or cps <= 0:
            errors.append(f"{pack_dir.name}: 'subtitle.max_cps' must be a positive number")
        if not isinstance(mlc, int) or isinstance(mlc, bool) or mlc <= 0:
            errors.append(f"{pack_dir.name}: 'subtitle.max_line_chars' must be a positive integer")

    exp = data.get("expansion_ratio")
    if not isinstance(exp, dict):
        errors.append(f"{pack_dir.name}: 'expansion_ratio' must be an object")
    else:
        if not _valid_bounds(exp.get("default")):
            errors.append(f"{pack_dir.name}: 'expansion_ratio.default' must be [min, max] with 0 < min <= max")
        pairs = exp.get("pairs")
        if not isinstance(pairs, dict) or not all(
            _is_non_empty_str(k) and _valid_bounds(v) for k, v in pairs.items()
        ):
            errors.append(f"{pack_dir.name}: 'expansion_ratio.pairs' must map language codes to [min, max]")

    typo = data.get("typography")
    if not isinstance(typo, dict):
        errors.append(f"{pack_dir.name}: 'typography' must be an object")
    else:
        for k in _REQUIRED_TYPOGRAPHY_KEYS:
            if k not in typo:
                errors.append(f"{pack_dir.name}: 'typography.{k}' is required")
        qm = typo.get("quotation_marks")
        if not isinstance(qm, dict) or not all(_is_non_empty_str(qm.get(k)) for k in _REQUIRED_QUOTATION_KEYS):
            errors.append(
                f"{pack_dir.name}: 'typography.quotation_marks' must define non-empty {_REQUIRED_QUOTATION_KEYS}"
            )

    sr = data.get("script_rules")
    if not isinstance(sr, dict):
        errors.append(f"{pack_dir.name}: 'script_rules' must be an object")
    else:
        for k in _REQUIRED_SCRIPT_RULE_KEYS:
            if k not in sr:
                errors.append(f"{pack_dir.name}: 'script_rules.{k}' is required")
        if isinstance(rtl, bool) and isinstance(sr.get("rtl"), bool) and sr["rtl"] != rtl:
            errors.append(f"{pack_dir.name}: 'script_rules.rtl' must match top-level 'rtl'")
        if not isinstance(sr.get("no_space_script"), bool):
            errors.append(f"{pack_dir.name}: 'script_rules.no_space_script' must be a boolean")
        fonts = sr.get("font_requirements")
        if not isinstance(fonts, list) or not fonts or not all(_is_non_empty_str(f) for f in fonts):
            errors.append(f"{pack_dir.name}: 'script_rules.font_requirements' must be a non-empty list of strings")

    sw = data.get("stopwords")
    if not isinstance(sw, list) or not all(_is_non_empty_str(w) for w in sw):
        errors.append(f"{pack_dir.name}: 'stopwords' must be a list of non-empty strings")

    dnt = data.get("do_not_translate_rules")
    if not isinstance(dnt, list) or not dnt or not all(_is_non_empty_str(r) for r in dnt):
        errors.append(f"{pack_dir.name}: 'do_not_translate_rules' must be a non-empty list of strings")

    return errors


def check_language_packs(
    codes: list[str] | None = None,
    *,
    languages_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate language packs in ``languages_dir`` (or discovered pack root) and return a structured report."""
    root = Path(languages_dir) if languages_dir else find_languages_dir()
    if root is None or not root.is_dir():
        return {
            "languages_dir": str(root) if root else None,
            "checked": 0,
            "valid": False,
            "packs": [],
            "errors": ["languages directory not found"],
        }

    if codes:
        targets = [root / c for c in codes]
    else:
        targets = [p for p in sorted(root.iterdir()) if p.is_dir()]

    if not targets:
        return {
            "languages_dir": str(root),
            "checked": 0,
            "valid": False,
            "packs": [],
            "errors": [f"no language packs found in {root}"],
        }

    pack_results: list[dict[str, Any]] = []
    all_errors: list[str] = []
    for pdir in targets:
        errs = validate_language_pack(pdir)
        status = "unknown"
        pack_file = pdir / "pack.json"
        if pack_file.is_file():
            try:
                status = str(json.loads(pack_file.read_text(encoding="utf-8")).get("status", "unknown"))
            except Exception:
                status = "invalid"
        pack_results.append(
            {
                "code": pdir.name,
                "status": status,
                "valid": len(errs) == 0,
                "errors": errs,
            }
        )
        all_errors.extend(errs)

    return {
        "languages_dir": str(root),
        "checked": len(pack_results),
        "valid": len(all_errors) == 0,
        "packs": pack_results,
        "errors": all_errors,
    }
