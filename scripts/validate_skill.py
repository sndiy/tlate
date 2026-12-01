#!/usr/bin/env python3
"""Validate Agent Skills directories against the agentskills.io specification.

Usage:
    python scripts/validate_skill.py [--strict-tlate] [skills_dir_or_skill_path ...]

Checks per skill directory:
  - SKILL.md exists and has valid YAML frontmatter delimited by ``---``
  - ``name``: required, 1-64 chars, lowercase a-z/0-9/single hyphen, matches folder name
  - ``description``: required, 1-1024 chars, non-empty
  - ``compatibility`` (optional): 1-500 chars
  - Only specification-defined top-level keys are used
  - SKILL.md is under 500 lines (progressive disclosure guideline)
  - Relative Markdown links in SKILL.md resolve to existing files
  - For ``tlate`` (or ``--strict-tlate``): checks ``--from``/``--to``, ``tlate ocr``,
    explicit user consent rules (``signed``, ``edit_restricted``, sensitive content leaving the
    local machine, network/downloads/``tessdata``, and writes outside working/result folder),
    non-certified/sworn translation notice, ``stable-prefix.md`` once-per-session rule,
    ``cost_preview`` + no-skip/truncate/summarize rule, and glossary/pilot checkpoint stops.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ALLOWED_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
SECTION_SPLIT_RE = re.compile(r"(?m)^#{1,3}\s+")
CONSENT_RE = re.compile(r"(?:user\s+consent|explicit\s+(?:user\s+)?consent)")
NETWORK_RE = re.compile(r"(?:network|external\s+api|download|ocr\s+model|tessdata|pip\s+install)")
OUTSIDE_WRITE_RE = re.compile(r"outside.{0,80}(?:working|result|folder|directory|workspace)", re.DOTALL)
SIGNED_CONSENT_RE = re.compile(r"(?:--allow-signed|signed\s+files?)")
EDIT_RESTRICTED_CONSENT_RE = re.compile(r"(?:--allow-edit-restricted|edit_restricted|edit-restricted)")
SENSITIVE_EGRESS_RE = re.compile(
    r"(?:sensitive|confidential)[\s\S]{0,180}leaves\s+(?:the\s+)?(?:local\s+)?machine"
)
NON_CERTIFIED_RE = re.compile(r"not\s+(?:a\s+)?certified\s*/\s*sworn\s+translation")
STABLE_PREFIX_RE = re.compile(
    r"stable-prefix\.md[\s\S]{0,200}(?:once\s+(?:per\s+session|at\s+the\s+start)|single\s+time)"
)
COST_PREVIEW_RE = re.compile(r"\bcost_preview\b")
NO_SKIP_TOKENS_RE = re.compile(
    r"never\s+(?:skip|omit)[\s\S]{0,80}(?:truncate|summarize)[\s\S]{0,80}save\s+tokens"
)
STOP_APPROVAL_RE = re.compile(
    r"(?:stop|wait\s+for).{0,80}approval|approval.{0,80}(?:stop|wait)",
    re.DOTALL,
)
MAX_NAME_LEN = 64
MAX_DESC_LEN = 1024
MAX_COMPAT_LEN = 500
MAX_LINES = 500


def _parse_frontmatter(raw: str) -> tuple[dict | None, str, str | None]:
    """Return (frontmatter_dict, body, error_message)."""
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "", "SKILL.md must begin with YAML frontmatter delimiter '---'"
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return None, "", "unterminated YAML frontmatter (missing closing '---')"
    fm_text = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :])
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(fm_text)
    except ImportError:
        data = _minimal_yaml_load(fm_text)
    except Exception as exc:
        return None, "", f"invalid YAML frontmatter: {exc}"
    if not isinstance(data, dict):
        return None, "", "YAML frontmatter must be a mapping"
    return data, body, None


def _minimal_yaml_load(text: str) -> dict:
    """Fallback parser for simple key: value and folded/literal blocks when PyYAML is absent."""
    result: dict = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip() or ln.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in ln or ln[0].isspace():
            i += 1
            continue
        k, v = ln.split(":", 1)
        key = k.strip()
        val = v.strip()
        if val in (">", ">-", "|", "|-"):
            block: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            joiner = " " if val.startswith(">") else "\n"
            result[key] = joiner.join(b for b in block if b).strip()
        else:
            result[key] = val.strip("\"'")
            i += 1
    return result


def validate_tlate_rules(skill_md: Path, body: str) -> list[str]:
    """Validate tlate-specific multi-language, OCR, consent, caching, cost, and checkpoint rules."""
    errors: list[str] = []
    low = body.lower()

    if "--from" not in low or "--to" not in low:
        errors.append(f"{skill_md}: tlate skill must document '--from' and '--to' language parameters")

    if "tlate ocr" not in low:
        errors.append(f"{skill_md}: tlate skill must document the 'tlate ocr' workflow step")

    sections = [s.strip() for s in SECTION_SPLIT_RE.split(low) if s.strip()]
    consent_sections = [s for s in sections if CONSENT_RE.search(s)]
    if not consent_sections:
        errors.append(
            f"{skill_md}: tlate skill must state explicit user consent rules "
            "(before signed/edit_restricted files, sensitive content egress, network/downloads, "
            "and outside working/result folder writes)"
        )
    else:
        consent_blob = "\n".join(consent_sections)
        if not NETWORK_RE.search(consent_blob):
            errors.append(
                f"{skill_md}: explicit user consent rules must cover network access, external APIs, "
                "or downloading OCR models / tessdata / packages"
            )
        if not OUTSIDE_WRITE_RE.search(consent_blob):
            errors.append(
                f"{skill_md}: explicit user consent rules must cover writing/modifying files "
                "outside the working/result folder"
            )
        if not SIGNED_CONSENT_RE.search(consent_blob):
            errors.append(
                f"{skill_md}: explicit user consent rules must cover signed files (--allow-signed)"
            )
        if not EDIT_RESTRICTED_CONSENT_RE.search(consent_blob):
            errors.append(
                f"{skill_md}: explicit user consent rules must cover edit_restricted files "
                "(--allow-edit-restricted)"
            )
        if not SENSITIVE_EGRESS_RE.search(consent_blob):
            errors.append(
                f"{skill_md}: explicit user consent rules must warn that sensitive/confidential "
                "content leaves the local machine when sent to the AI model"
            )

    if not NON_CERTIFIED_RE.search(low):
        errors.append(
            f"{skill_md}: tlate skill must state the 'not a certified/sworn translation' notice"
        )

    if not STABLE_PREFIX_RE.search(low):
        errors.append(
            f"{skill_md}: tlate skill must document loading stable-prefix.md once per session "
            "and keeping it identical across batches"
        )

    if not COST_PREVIEW_RE.search(low):
        errors.append(f"{skill_md}: tlate skill must document reading cost_preview")

    if not NO_SKIP_TOKENS_RE.search(low):
        errors.append(
            f"{skill_md}: tlate skill must explicitly forbid skipping, truncating, or summarizing "
            "segments to save tokens"
        )

    glossary_sections = [
        s for s in sections if re.search(r"^(?:\d+\.\s*)?.*\bglossary\b", s.splitlines()[0])
    ]
    if not glossary_sections or not any(STOP_APPROVAL_RE.search(s) for s in glossary_sections):
        errors.append(
            f"{skill_md}: glossary workflow step must include an explicit checkpoint STOP / wait for approval"
        )

    pilot_sections = [s for s in sections if re.search(r"^(?:\d+\.\s*)?.*\bpilot\b", s.splitlines()[0])]
    if not pilot_sections or not any(STOP_APPROVAL_RE.search(s) for s in pilot_sections):
        errors.append(
            f"{skill_md}: pilot workflow step must include an explicit checkpoint STOP / wait for approval"
        )

    return errors


def validate_skill_dir(skill_dir: Path, *, strict_tlate: bool | None = None) -> list[str]:
    """Validate one skill folder. Returns a list of error strings (empty = valid)."""
    errors: list[str] = []
    skill_dir = Path(skill_dir)
    if not skill_dir.is_dir():
        return [f"{skill_dir}: not a directory"]
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return [f"{skill_dir}: missing SKILL.md"]

    raw = skill_md.read_text(encoding="utf-8")
    line_count = len(raw.splitlines())
    if line_count > MAX_LINES:
        errors.append(f"{skill_md}: {line_count} lines exceeds limit of {MAX_LINES}")

    fm, body, err = _parse_frontmatter(raw)
    if err:
        return [*errors, f"{skill_md}: {err}"]
    assert fm is not None

    unknown = sorted(set(fm.keys()) - ALLOWED_KEYS)
    if unknown:
        errors.append(f"{skill_md}: unsupported frontmatter key(s): {', '.join(unknown)}")

    name = fm.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"{skill_md}: missing or empty 'name'")
    else:
        if len(name) > MAX_NAME_LEN:
            errors.append(f"{skill_md}: 'name' length {len(name)} > {MAX_NAME_LEN}")
        if not NAME_RE.match(name):
            errors.append(
                f"{skill_md}: 'name' {name!r} must be lowercase alphanumeric with single hyphens"
            )
        if name != skill_dir.name:
            errors.append(f"{skill_md}: 'name' {name!r} does not match folder name {skill_dir.name!r}")

    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append(f"{skill_md}: missing or empty 'description'")
    elif len(desc.strip()) > MAX_DESC_LEN:
        errors.append(f"{skill_md}: 'description' length {len(desc.strip())} > {MAX_DESC_LEN}")

    compat = fm.get("compatibility")
    if compat is not None:
        if not isinstance(compat, str) or not compat.strip():
            errors.append(f"{skill_md}: 'compatibility' must be a non-empty string if present")
        elif len(compat.strip()) > MAX_COMPAT_LEN:
            errors.append(f"{skill_md}: 'compatibility' length {len(compat.strip())} > {MAX_COMPAT_LEN}")

    # Check relative links inside SKILL.md body
    for target in LINK_RE.findall(body):
        href = target.split("#", 1)[0].strip()
        if not href or href.startswith(("http://", "https://", "mailto:")):
            continue
        if not (skill_dir / href).exists():
            errors.append(f"{skill_md}: broken relative link '{target}'")

    should_check_tlate = strict_tlate is True or (strict_tlate is None and name == "tlate")
    if should_check_tlate:
        errors.extend(validate_tlate_rules(skill_md, body))

    return errors


def discover_skill_dirs(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for p in paths:
        if (p / "SKILL.md").is_file():
            found.append(p)
        elif p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_dir() and not child.name.startswith("."):
                    found.append(child)
        else:
            found.append(p)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--strict-tlate",
        action="store_true",
        help="enforce tlate workflow, OCR, consent, and checkpoint rules regardless of skill name",
    )
    ap.add_argument("paths", nargs="*", help="skill directories or parent skills/ folders (default: skills)")
    args = ap.parse_args(argv)
    roots = [Path(x) for x in args.paths] if args.paths else [Path("skills")]
    skill_dirs = discover_skill_dirs(roots)
    if not skill_dirs:
        print("ERROR: no skill directories found", file=sys.stderr)
        return 1
    strict_opt: bool | None = True if args.strict_tlate else None
    all_errors: list[str] = []
    for sd in skill_dirs:
        errs = validate_skill_dir(sd, strict_tlate=strict_opt)
        if errs:
            all_errors.extend(errs)
        else:
            print(f"OK: {sd}")
    for e in all_errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
