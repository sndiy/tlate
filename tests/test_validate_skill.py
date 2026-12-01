"""Tests for scripts/validate_skill.py and thin runtime rule pointers."""

import importlib.util
import shutil

from helpers import ROOT

SPEC = importlib.util.spec_from_file_location("validate_skill", ROOT / "scripts" / "validate_skill.py")
MOD = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MOD)


def _copy_repo_tlate_skill(tmp_path):
    dst = tmp_path / "tlate"
    shutil.copytree(ROOT / "skills" / "tlate", dst)
    return dst


def test_repo_skill_is_valid():
    assert MOD.main([str(ROOT / "skills")]) == 0
    assert MOD.validate_skill_dir(ROOT / "skills" / "tlate", strict_tlate=True) == []


def test_invalid_names_and_folder_mismatch_fail(tmp_path):
    bad = tmp_path / "my-skill"
    bad.mkdir()
    (bad / "SKILL.md").write_text("---\nname: Bad--Name\ndescription: ok\n---\n# Hi\n", encoding="utf-8")
    errs = MOD.validate_skill_dir(bad)
    assert any("lowercase" in e for e in errs)
    assert any("folder name" in e for e in errs)


def test_long_description_and_over_500_lines_fail(tmp_path):
    d = tmp_path / "ok-name"
    d.mkdir()
    long_desc = "a" * 1025
    body = "\n".join(["line"] * 505)
    (d / "SKILL.md").write_text(f"---\nname: ok-name\ndescription: {long_desc}\n---\n{body}\n", encoding="utf-8")
    errs = MOD.validate_skill_dir(d)
    assert any("1024" in e for e in errs)
    assert any("500" in e for e in errs)


def test_broken_relative_link_fails(tmp_path):
    d = tmp_path / "link-test"
    d.mkdir()
    (d / "SKILL.md").write_text(
        "---\nname: link-test\ndescription: test\n---\nSee [ref](references/missing.md)\n",
        encoding="utf-8",
    )
    errs = MOD.validate_skill_dir(d)
    assert any("broken relative link" in e for e in errs)


def test_tlate_missing_consent_rules_fail(tmp_path):
    d = _copy_repo_tlate_skill(tmp_path)
    skill_md = d / "SKILL.md"
    raw = skill_md.read_text(encoding="utf-8")
    # Remove the Explicit User Consent section entirely
    stripped = raw.split("## Explicit User Consent")[0] + "## Workflow" + raw.split("## Workflow", 1)[1]
    skill_md.write_text(stripped, encoding="utf-8")
    errs = MOD.validate_skill_dir(d)
    assert any("consent" in e.lower() for e in errs)

    # Restore consent section but drop the outside-folder write clause
    d2 = _copy_repo_tlate_skill(tmp_path / "partial")
    sm2 = d2 / "SKILL.md"
    raw2 = sm2.read_text(encoding="utf-8")
    lines = [
        ln
        for ln in raw2.splitlines()
        if "outside the working/result folder" not in ln and "designated target workspace" not in ln
    ]
    sm2.write_text("\n".join(lines) + "\n", encoding="utf-8")
    errs2 = MOD.validate_skill_dir(d2)
    assert any("outside the working/result folder" in e.lower() for e in errs2)

    # Drop signed consent rule
    d3 = _copy_repo_tlate_skill(tmp_path / "no-signed")
    sm3 = d3 / "SKILL.md"
    sm3.write_text(
        raw2.replace("--allow-signed", "--allow-other")
        .replace("`signed` files", "`other` files")
        .replace("signed files", "other files"),
        encoding="utf-8",
    )
    errs3 = MOD.validate_skill_dir(d3)
    assert any("signed" in e.lower() and "consent" in e.lower() for e in errs3)

    # Drop edit_restricted consent rule
    d4 = _copy_repo_tlate_skill(tmp_path / "no-edit-restricted")
    sm4 = d4 / "SKILL.md"
    sm4.write_text(
        raw2.replace("--allow-edit-restricted", "--allow-other")
        .replace("edit_restricted", "other_flag")
        .replace("edit-restricted", "other-flag"),
        encoding="utf-8",
    )
    errs4 = MOD.validate_skill_dir(d4)
    assert any("edit_restricted" in e.lower() and "consent" in e.lower() for e in errs4)

    # Drop sensitive-content model egress warning
    d5 = _copy_repo_tlate_skill(tmp_path / "no-egress")
    sm5 = d5 / "SKILL.md"
    sm5.write_text(
        raw2.replace("leaves the local machine", "is processed"),
        encoding="utf-8",
    )
    errs5 = MOD.validate_skill_dir(d5)
    assert any("leaves the local machine" in e.lower() for e in errs5)


def test_tlate_missing_non_certified_prefix_cost_or_no_skip_fail(tmp_path):
    d = _copy_repo_tlate_skill(tmp_path)
    sm = d / "SKILL.md"
    raw = sm.read_text(encoding="utf-8")

    sm.write_text(
        raw.replace("not a certified/sworn\ntranslation", "informational translation")
        .replace("not a certified/sworn translation", "informational translation"),
        encoding="utf-8",
    )
    errs = MOD.validate_skill_dir(d)
    assert any("certified/sworn" in e.lower() for e in errs)

    d2 = _copy_repo_tlate_skill(tmp_path / "no-prefix")
    sm2 = d2 / "SKILL.md"
    sm2.write_text(raw.replace("stable-prefix.md", "session.md"), encoding="utf-8")
    errs2 = MOD.validate_skill_dir(d2)
    assert any("stable-prefix.md" in e.lower() for e in errs2)

    d3 = _copy_repo_tlate_skill(tmp_path / "no-cost")
    sm3 = d3 / "SKILL.md"
    sm3.write_text(
        raw.replace("cost_preview", "summary_info").replace("never skip, truncate, or summarize", "avoid omitting"),
        encoding="utf-8",
    )
    errs3 = MOD.validate_skill_dir(d3)
    assert any("cost_preview" in e.lower() for e in errs3)
    assert any("save tokens" in e.lower() for e in errs3)


def test_tlate_missing_checkpoints_fail(tmp_path):
    d = _copy_repo_tlate_skill(tmp_path)
    sm = d / "SKILL.md"
    raw = sm.read_text(encoding="utf-8")
    # Remove STOP/approval language from both Glossary and Pilot sections
    no_checkpoints = (
        raw.replace("Checkpoint 1 — STOP & wait for approval", "Checkpoint 1")
        .replace("STOP and wait for explicit user approval", "proceed directly")
        .replace("Checkpoint 2 — STOP & wait for approval", "Checkpoint 2")
        .replace("STOP and\n  wait for explicit user approval", "proceed directly")
    )
    sm.write_text(no_checkpoints, encoding="utf-8")
    errs = MOD.validate_skill_dir(d)
    assert any("glossary" in e.lower() and "checkpoint" in e.lower() for e in errs)
    assert any("pilot" in e.lower() and "checkpoint" in e.lower() for e in errs)


def test_tlate_missing_ocr_or_lang_flags_fail(tmp_path):
    d = _copy_repo_tlate_skill(tmp_path)
    sm = d / "SKILL.md"
    raw = sm.read_text(encoding="utf-8")
    sm.write_text(
        raw.replace("tlate ocr", "tlate scan").replace("--from", "--src").replace("--to", "--dst"),
        encoding="utf-8",
    )
    errs = MOD.validate_skill_dir(d)
    assert any("tlate ocr" in e for e in errs)
    assert any("--from" in e and "--to" in e for e in errs)


def test_agents_md_is_single_source_with_git_rules():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Git Rules" in agents and "pre-commit install" in agents
    assert "Never touch Git or run any `git` command unless the user explicitly permits it" in agents
    assert "--from" in agents and "--to" in agents and "tlate ocr" in agents
    assert "rapidocr" not in agents.lower()
    assert "tesserocr" in agents and "tessdata" in agents
    assert "--allow-signed" in agents and "provenance.json" in agents
    assert "--allow-edit-restricted" in agents
    assert "leaves the local machine" in agents
    assert "not a certified/sworn translation" in agents
    assert "--allow-extra-pages" in agents
    assert "stable-prefix.md" in agents and "cost_preview" in agents
    assert "--review-csv" in agents and "tlate review-sheet" in agents
    assert "languages/<tgt>/pack.json" in agents and "skills/tlate/references/style-guides/default.md" in agents
    for rel in ("CLAUDE.md", "GEMINI.md", ".cursor/rules/tlate.mdc", ".github/copilot-instructions.md"):
        p = ROOT / rel
        assert p.is_file(), rel
        content = p.read_text(encoding="utf-8")
        assert "AGENTS.md" in content
        assert "skills/tlate/SKILL.md" in content
        assert len(content.splitlines()) <= 12  # thin pointer only
