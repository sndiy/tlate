#!/usr/bin/env python3
"""Check dependency license hygiene, installed metadata, and THIRD_PARTY_NOTICES.md completeness.

Verifies:
  1. Core ``dependencies`` in pyproject.toml has no copyleft/PyMuPDF requirement.
  2. ``pymupdf`` only appears in optional extras (``[pdf]`` / ``[all]``), never vendored.
  3. Every optional/dev dependency declared in pyproject.toml is documented in THIRD_PARTY_NOTICES.md.
  4. THIRD_PARTY_NOTICES.md, README.md, and docs/security-and-copyright.md clearly state the
     PyMuPDF AGPL-3.0 / Artifex commercial license notice.
  5. Every installed distribution in the active Python environment declares a non-empty,
     non-copyleft license (outside the explicit optional, non-vendored ``[pdf]`` allowlist).
"""

from __future__ import annotations

import importlib.metadata as importlib_metadata
import re
import sys
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# Explicit, documented allowlist of strictly optional, never-vendored packages.
# - pymupdf: Dual-licensed AGPL-3.0 / Artifex commercial; optional [pdf] extra only.
# - pymupdf-layout / pymupdf4llm: Transitive companion packages pulled by pymupdf 2.x ([pdf] only)
#   whose upstream wheels omit PEP 639 / License / Classifier metadata.
OPTIONAL_NON_VENDORED_ALLOWLIST: dict[str, str] = {
    "pymupdf": "Optional [pdf] extra only (AGPL-3.0 / Artifex commercial); never vendored.",
    "pymupdf-layout": "Optional [pdf] transitive companion of pymupdf 2.x; never vendored.",
    "pymupdf4llm": "Optional [pdf] transitive companion of pymupdf 2.x; never vendored.",
    "docutils": (
        "Release-check tooling only (twine -> readme-renderer -> docutils; never runtime or [dev]); "
        "multi-classifier Public Domain / BSD-2-Clause / optional GPL scripts."
    ),
}

_DISALLOWED_COPYLEFT_RE = re.compile(
    r"\b(?:a?gpl(?:v?\d)?|lgpl(?:v?\d)?|sspl)\b|gnu\s+(?:affero|general|lesser)\s+public\s+license",
    re.IGNORECASE,
)


def _norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _pkg_name(spec: str) -> str:
    return _norm_name(re.split(r"[<>=!~;\[\s]", spec.strip(), maxsplit=1)[0])


def _parse_pyproject(path: Path) -> tuple[list[str], dict[str, list[str]]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    proj = data.get("project", {})
    return list(proj.get("dependencies", [])), dict(proj.get("optional-dependencies", {}))


def extract_dist_license(dist: Any) -> str:
    """Return a non-empty license string from PEP 639 / Core Metadata fields, or ``""``."""
    meta = dist.metadata
    for key in ("License-Expression", "License"):
        val = (meta.get(key) or "").strip()
        if val and val.upper() not in {"NONE", "UNKNOWN"}:
            return val
    classifiers = meta.get_all("Classifier") or []
    lic_cls = [c.split("::", 1)[1].strip() for c in classifiers if c.startswith("License ::")]
    return "; ".join(lic_cls)


def check_installed_distributions(
    dists: Iterable[Any] | None = None,
    *,
    allowlist: dict[str, str] = OPTIONAL_NON_VENDORED_ALLOWLIST,
) -> list[str]:
    """Validate licenses of installed distributions via ``importlib.metadata``."""
    errors: list[str] = []
    seen: set[str] = set()
    entries = importlib_metadata.distributions() if dists is None else dists
    for dist in entries:
        raw_name = dist.metadata.get("Name") or ""
        norm = _norm_name(raw_name)
        if not norm or norm == "tlate" or norm in seen:
            continue
        seen.add(norm)
        if norm in allowlist:
            continue
        lic = extract_dist_license(dist)
        if not lic:
            errors.append(
                f"installed package '{raw_name}' ({dist.version}) has empty/unknown license metadata "
                "and is not in OPTIONAL_NON_VENDORED_ALLOWLIST"
            )
            continue
        if _DISALLOWED_COPYLEFT_RE.search(lic):
            errors.append(
                f"installed package '{raw_name}' ({dist.version}) has disallowed copyleft license {lic!r} "
                "and is not in OPTIONAL_NON_VENDORED_ALLOWLIST"
            )
    return errors


def check_repo(repo_root: Path, *, check_installed: bool = True) -> list[str]:
    errors: list[str] = []
    pp = repo_root / "pyproject.toml"
    notices = repo_root / "THIRD_PARTY_NOTICES.md"
    if not pp.is_file():
        return ["missing pyproject.toml"]
    if not notices.is_file():
        return ["missing THIRD_PARTY_NOTICES.md"]

    deps, extras = _parse_pyproject(pp)
    core_pkgs = {_pkg_name(d) for d in deps}
    if "pymupdf" in core_pkgs or "fitz" in core_pkgs:
        errors.append("pymupdf must remain an optional extra, never a core dependency")

    all_opt_pkgs = {_pkg_name(spec) for specs in extras.values() for spec in specs if spec.strip()}
    notices_text = notices.read_text(encoding="utf-8").lower()
    for pkg in sorted(all_opt_pkgs):
        if pkg and pkg not in notices_text:
            errors.append(f"dependency '{pkg}' from pyproject.toml is missing in THIRD_PARTY_NOTICES.md")

    for rel in ("THIRD_PARTY_NOTICES.md", "README.md", "docs/security-and-copyright.md"):
        p = repo_root / rel
        if not p.is_file():
            errors.append(f"missing {rel}")
            continue
        txt = p.read_text(encoding="utf-8")
        if "AGPL-3.0" not in txt or "Artifex" not in txt:
            errors.append(f"{rel} must state PyMuPDF AGPL-3.0 and Artifex commercial license notice")
        if "license-free" in txt.lower():
            errors.append(f"{rel} must not claim 'license-free'")

    # Ensure PyMuPDF is not vendored in src/
    for hit in (repo_root / "src").rglob("*fitz*"):
        errors.append(f"unexpected vendored fitz file: {hit}")

    if check_installed:
        errors.extend(check_installed_distributions())
    return errors


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    errors = check_repo(repo_root, check_installed=True)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("OK: dependency license inventory, installed metadata, and PyMuPDF notices verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
