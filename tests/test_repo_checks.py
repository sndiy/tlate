"""Tests for repo-level checks: Markdown links, license notices, tool language guard, pack sync, and CI YAML."""

import importlib.util
import json
import tomllib

import yaml
from helpers import ROOT

from tlate import __version__


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_markdown_links_check_passes_on_repo():
    mod = _load("scripts/check_markdown_links.py", "check_markdown_links")
    assert mod.main([]) == 0


def test_markdown_links_detects_broken_link(tmp_path):
    mod = _load("scripts/check_markdown_links.py", "check_markdown_links")
    md = tmp_path / "doc.md"
    md.write_text("See [broken](does-not-exist.md) and `[ignored](nope.md)`.\n", encoding="utf-8")
    errs = mod.check_file(md, tmp_path)
    assert len(errs) == 1 and "does-not-exist.md" in errs[0]


def test_license_notices_check_passes_on_repo():
    mod = _load("scripts/check_licenses.py", "check_licenses")
    assert mod.check_repo(ROOT) == []


def test_license_metadata_scan_rejects_unknown_and_disallowed_copyleft():
    mod = _load("scripts/check_licenses.py", "check_licenses")

    class _FakeMeta:
        def __init__(self, data: dict, classifiers: list[str] | None = None):
            self._d = data
            self._cls = classifiers or []

        def get(self, key: str, default=None):
            return self._d.get(key, default)

        def get_all(self, key: str):
            return list(self._cls) if key == "Classifier" else []

    class _FakeDist:
        def __init__(self, name: str, version: str, data: dict, classifiers: list[str] | None = None):
            self.version = version
            self.metadata = _FakeMeta({"Name": name, **data}, classifiers)

    ok_dists = [
        _FakeDist("good-expr", "1.0", {"License-Expression": "MIT"}),
        _FakeDist("good-cls", "1.0", {"License": "UNKNOWN"}, ["License :: OSI Approved :: BSD License"]),
        _FakeDist("mpl-pkg", "1.0", {"License-Expression": "MPL-2.0"}),
        _FakeDist("pymupdf", "2.2", {"License": "AGPL-3.0"}),
        _FakeDist("pymupdf_layout", "2.2", {}),
    ]
    assert mod.check_installed_distributions(ok_dists) == []

    bad_empty = [_FakeDist("mystery-pkg", "0.1", {"License": "UNKNOWN"})]
    errs_empty = mod.check_installed_distributions(bad_empty)
    assert len(errs_empty) == 1 and "mystery-pkg" in errs_empty[0]

    bad_copyleft = [
        _FakeDist("gpl-pkg", "1.0", {"License-Expression": "GPL-3.0-only"}),
        _FakeDist("lgpl-pkg", "1.0", {"License": "LGPLv3"}),
    ]
    errs_gpl = mod.check_installed_distributions(bad_copyleft)
    assert len(errs_gpl) == 2
    assert any("gpl-pkg" in e for e in errs_gpl) and any("lgpl-pkg" in e for e in errs_gpl)


def test_tool_language_guard_passes_on_repo_and_validates_allowlist(tmp_path):
    mod = _load("scripts/check_tool_language.py", "check_tool_language")
    assert mod.check_repo(ROOT) == []
    assert mod.main([]) == 0

    # Unallowlisted Indonesian word in tool docs/code fails
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "languages" / "id").mkdir(parents=True)
    (repo / "tests" / "fixtures").mkdir(parents=True)
    sample_word = "unt" + "uk"
    (repo / "src" / "bad.py").write_text(f"# komentar {sample_word} pengujian\n", encoding="utf-8")
    # Excluded directories (languages/**, tests/fixtures/**) are allowed to hold target-language text
    (repo / "languages" / "id" / "style-guide.md").write_text(
        f"Panduan {sample_word} bahasa Indonesia.\n", encoding="utf-8"
    )
    (repo / "tests" / "fixtures" / "sample.md").write_text(
        f"Teks {sample_word} pengujian.\n", encoding="utf-8"
    )
    al = repo / "allow.json"
    al.write_text("[]", encoding="utf-8")
    errs = mod.check_repo(repo, allowlist_path=al)
    assert len(errs) == 1 and "src/bad.py:1" in errs[0] and repr(sample_word) in errs[0]

    # Allowlist entry WITHOUT a non-empty reason MUST fail
    al.write_text(json.dumps([{"path": "src/bad.py", "word": sample_word, "reason": "  "}]), encoding="utf-8")
    errs_no_reason = mod.check_repo(repo, allowlist_path=al)
    assert any("MUST have a non-empty 'reason'" in e for e in errs_no_reason)

    # Allowlist entry WITH a valid reason suppresses the hit cleanly
    al.write_text(
        json.dumps([{"path": "src/bad.py", "word": sample_word, "reason": "Intentional test fixture"}]),
        encoding="utf-8",
    )
    assert mod.check_repo(repo, allowlist_path=al) == []


def test_bundled_languages_data_matches_repo_sources():
    canon_root = ROOT / "languages"
    pkg_root = ROOT / "src" / "tlate" / "languages_data"
    assert canon_root.is_dir() and pkg_root.is_dir()
    canon_files = sorted(p.relative_to(canon_root) for p in canon_root.rglob("*") if p.is_file())
    pkg_files = sorted(p.relative_to(pkg_root) for p in pkg_root.rglob("*") if p.is_file())
    assert canon_files == pkg_files
    for rel in canon_files:
        assert (pkg_root / rel).read_bytes() == (canon_root / rel).read_bytes(), f"drift in {rel}"


def test_ci_precommit_and_citation_yaml_are_valid():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert "jobs" in ci and {"lint-and-checks", "test", "test-pdf-and-ocr-optional", "security-audit"} <= set(
        ci["jobs"]
    )
    on_cfg = ci.get("on") or ci.get(True) or {}
    assert "schedule" in on_cfg and any("cron" in item for item in on_cfg["schedule"])

    lint_runs = "\n".join(str(s.get("run", "")) for s in ci["jobs"]["lint-and-checks"]["steps"])
    assert "ruff check src tests scripts evals" in lint_runs
    assert "scripts/validate_skill.py" in lint_runs
    assert "scripts/check_markdown_links.py" in lint_runs
    assert "scripts/check_licenses.py" in lint_runs
    assert "scripts/check_tool_language.py" in lint_runs
    assert "tlate lang check" in lint_runs
    assert "evals/run_evals.py" in lint_runs

    audit_runs = "\n".join(str(s.get("run", "")) for s in ci["jobs"]["security-audit"]["steps"])
    assert "pip check" in audit_runs
    assert "pip-audit" in audit_runs
    assert "scripts/check_licenses.py" in audit_runs

    matrix = ci["jobs"]["test"]["strategy"]["matrix"]
    assert matrix["os"] == ["ubuntu-latest", "windows-latest"]
    assert matrix["python-version"] == ["3.12", "3.13", "3.14", "3.15"]

    # Every GitHub Action in ci.yml and publish.yml must be pinned to a 40-char commit SHA
    for wf_rel in (".github/workflows/ci.yml", ".github/workflows/publish.yml"):
        wf = yaml.safe_load((ROOT / wf_rel).read_text(encoding="utf-8"))
        for job in wf["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses:
                    ref = uses.split("@", 1)[1]
                    assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref), (wf_rel, uses)

    pub = yaml.safe_load((ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))
    assert pub["permissions"]["contents"] == "read"
    assert {"build", "publish-pypi"} <= set(pub["jobs"])
    build_runs = "\n".join(str(s.get("run", "")) for s in pub["jobs"]["build"]["steps"])
    assert "python -m build" in build_runs
    assert "twine check" in build_runs
    pub_job = pub["jobs"]["publish-pypi"]
    assert pub_job["permissions"]["id-token"] == "write"
    assert pub_job["environment"] == "pypi"
    uses_list = [str(s.get("uses", "")) for s in pub_job["steps"]]
    assert any("pypa/gh-action-pypi-publish" in u for u in uses_list)

    dep = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    ecosystems = {u["package-ecosystem"] for u in dep["updates"]}
    assert {"pip", "github-actions"} <= ecosystems

    pc = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    assert "repos" in pc and len(pc["repos"]) >= 2
    assert "evals" in pc["repos"][0]["hooks"][0]["files"]

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__

    cff = yaml.safe_load((ROOT / "CITATION.cff").read_text(encoding="utf-8"))
    assert cff["cff-version"] == "1.2.0" and cff["title"] == "tlate" and cff["version"] == __version__
    assert cff["repository-code"] == "https://github.com/sndiy/tlate"
    assert cff["authors"] == [{"given-names": "Sendy", "alias": "sndiy"}]
