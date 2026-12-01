#!/usr/bin/env python3
"""Ensure tool code, docs, skills, scripts, evals, and tests stay English-only outside language packs.

Usage:
    python scripts/check_tool_language.py [--allowlist scripts/tool_language_allowlist.json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

INDONESIAN_WORDS = (
    "ya" + "ng",
    "da" + "n",
    "unt" + "uk",
    "tid" + "ak",
    "deng" + "an",
    "ada" + "lah",
    "da" + "ri",
    "in" + "i",
    "it" + "u",
    "ak" + "an",
    "at" + "au",
    "pa" + "da",
    "dal" + "am",
    "sud" + "ah",
)
# Avoid flagging file extensions such as `.ini`.
WORD_RE = re.compile(r"(?<!\.)\b(" + "|".join(INDONESIAN_WORDS) + r")\b", re.IGNORECASE)

SCAN_DIRS = ("src", "scripts", "skills", "docs", "evals", "tests", ".github", ".cursor")
ROOT_FILES = (
    "AGENTS.md",
    "README.md",
    "CHANGELOG.md",
    "CITATION.cff",
    "CLAUDE.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "GEMINI.md",
    "SECURITY.md",
    "THIRD_PARTY_NOTICES.md",
)
SKIP_DIR_NAMES = {"__pycache__", ".git", ".pytest_cache", ".ruff_cache", "build", "dist", "tlate-output"}
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
    ".cff",
    ".mdc",
    ".txt",
    ".html",
    ".xml",
}


def _is_excluded(rel_parts: tuple[str, ...]) -> bool:
    if any(part in SKIP_DIR_NAMES or part.startswith(".venv") or part.endswith(".egg-info") for part in rel_parts):
        return True
    if rel_parts and rel_parts[0] == "languages":
        return True
    if rel_parts[:2] == ("tests", "fixtures"):
        return True
    if rel_parts[:3] == ("src", "tlate", "languages_data"):
        return True
    return False


def discover_files(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    for name in ROOT_FILES:
        p = repo_root / name
        if p.is_file():
            files.append(p)
    for dname in SCAN_DIRS:
        d = repo_root / dname
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(repo_root)
            if _is_excluded(rel.parts):
                continue
            if p.suffix.lower() in TEXT_SUFFIXES or p.name.endswith("-template.md"):
                files.append(p)
    return sorted(set(files))


def load_allowlist(allowlist_path: Path) -> tuple[dict[tuple[str, str], str], list[str]]:
    if not allowlist_path.is_file():
        return {}, [f"missing allowlist file: {allowlist_path}"]
    try:
        raw = json.loads(allowlist_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"invalid allowlist JSON {allowlist_path}: {exc}"]
    if not isinstance(raw, list):
        return {}, [f"allowlist {allowlist_path} must be a JSON array"]

    entries: dict[tuple[str, str], str] = {}
    errors: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"{allowlist_path}[{idx}]: allowlist entry must be a JSON object")
            continue
        path_val = str(item.get("path", "")).replace("\\", "/").strip()
        word_val = str(item.get("word", "")).lower().strip()
        reason = item.get("reason")
        if not path_val or not word_val:
            errors.append(f"{allowlist_path}[{idx}]: allowlist entry must specify non-empty 'path' and 'word'")
            continue
        if not isinstance(reason, str) or not reason.strip():
            errors.append(
                f"{allowlist_path}[{idx}] ({path_val}:{word_val}): allowlist entry MUST have a non-empty 'reason'"
            )
            continue
        entries[(path_val, word_val)] = reason.strip()
    return entries, errors


def check_repo(repo_root: Path, allowlist_path: Path | None = None) -> list[str]:
    al_path = allowlist_path or (repo_root / "scripts" / "tool_language_allowlist.json")
    allowed, errors = load_allowlist(al_path)
    for path in discover_files(repo_root):
        rel_str = path.relative_to(repo_root).as_posix()
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(lines, 1):
            for match in WORD_RE.finditer(line):
                word = match.group(1).lower()
                if (rel_str, word) in allowed:
                    continue
                errors.append(f"{rel_str}:{lineno}: disallowed Indonesian tool word '{match.group(1)}'")
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--allowlist", help="path to JSON allowlist file")
    args = ap.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[1]
    al_path = Path(args.allowlist).resolve() if args.allowlist else None
    errors = check_repo(repo_root, allowlist_path=al_path)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"OK: checked {len(discover_files(repo_root))} tool file(s), 0 disallowed Indonesian words.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
