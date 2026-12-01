# Release Checklist v0.1.0 (for the Repository Owner)

> **Release status (`2026-12-01`):** Local pre-release checks, artifact build (`sdist` + `wheel`),
> `twine check`, and wheel smoke testing are prepared for owner verification. **Git tagging,
> pushing, TestPyPI/PyPI publishing, and GitHub Release creation have NOT been executed** — they
> remain strictly gated on explicit owner approval.

## 1. Metadata, license & documentation sync
- [x] MIT License (`LICENSE`), `license = "MIT"` in [pyproject.toml](../pyproject.toml) and [skills/tlate/SKILL.md](../skills/tlate/SKILL.md).
- [x] Python support `requires-python = ">=3.12"` (classifiers `3.12`–`3.15`) and zero mandatory core dependencies (`dependencies = []`).
- [x] Version `0.1.0` consistent across [pyproject.toml](../pyproject.toml), [src/tlate/__init__.py](../src/tlate/__init__.py), and [CITATION.cff](../CITATION.cff).
- [x] Repository URL set to `https://github.com/sndiy/tlate` and author set to `Sendy` in [pyproject.toml](../pyproject.toml), [CITATION.cff](../CITATION.cff), and [README.md](../README.md).
- [x] [README.md](../README.md) includes honest scope (no CLI LLM calls), dynamic-layout wording, `draft`/generic language pack explanation, `[ocr]` (`tesserocr>=2.13.0` + local `tessdata`), and the PyMuPDF license notice (**AGPL-3.0** / **Artifex**).
- [x] [CHANGELOG.md](../CHANGELOG.md), [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md), [docs/claims.md](claims.md), and [docs/evals.md](evals.md) are up to date.

## 2. Local verification before tagging (DO NOT publish from an agent)
- [ ] `.\.venv313\Scripts\ruff.exe check src tests scripts evals` and `.\.venv\Scripts\ruff.exe check src tests scripts evals` → exit `0`.
- [ ] `.\.venv313\Scripts\python.exe scripts/validate_skill.py --strict-tlate` → exit `0`.
- [ ] `.\.venv313\Scripts\python.exe scripts/check_markdown_links.py` → exit `0`.
- [ ] `.\.venv313\Scripts\python.exe scripts/check_licenses.py` → exit `0`.
- [ ] `.\.venv313\Scripts\python.exe scripts/check_tool_language.py` → exit `0`.
- [ ] `.\.venv313\Scripts\tlate.exe lang check` → `24` packs checked (`status=draft`), exit `0`.
- [ ] `.\.venv313\Scripts\python.exe evals/run_evals.py` & `.\.venv\Scripts\python.exe evals/run_evals.py` → `33/33 passed`, exit `0`.
- [ ] `.\.venv313\Scripts\python.exe evals/run_layout_metrics.py` & `.\.venv\Scripts\python.exe evals/run_layout_metrics.py` → `8 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL`, exit `0`.
- [ ] `.\.venv313\Scripts\python.exe evals/run_benchmarks.py` & `.\.venv\Scripts\python.exe evals/run_benchmarks.py` → `7/7 passed`, exit `0`.
- [ ] `.\.venv313\Scripts\python.exe -m pytest -q -rs` & `.\.venv\Scripts\python.exe -m pytest -q -rs` → all tests pass (`0` failed, `0` skipped), exit `0`.
- [ ] `pip check` and `pip-audit` clean across both `.venv313` and `.venv`.
- [ ] Build & validate local distribution artifacts (without uploading):
  ```powershell
  .\.venv313\Scripts\python.exe -m build
  .\.venv313\Scripts\python.exe -m twine check dist/*
  ```
- [ ] Isolated wheel smoke test (`tlate --version`, `tlate --help`, `tlate lang check`, `tlate setup` in a clean temp venv with no editable source checkout).
- [ ] Working tree is clean of copyrighted documents, `tlate-output/`, and temporary files (`dist/` is gitignored).

## 3. PyPI Trusted Publishing setup (OIDC — NOT executed; owner action required)
1. Repository URL (`https://github.com/sndiy/tlate`) and author (`Sendy`) are set in [pyproject.toml](../pyproject.toml), [CITATION.cff](../CITATION.cff), and [README.md](../README.md).
2. On **PyPI** (`pypi.org` → `tlate` project → *Publishing* → *Add a new publisher*):
   - GitHub owner / repository: `sndiy/tlate` (`https://github.com/sndiy/tlate`).
   - Workflow name: `publish.yml` (referring to [.github/workflows/publish.yml](../.github/workflows/publish.yml)).
   - Environment name: `pypi`.
3. In **GitHub Repository Settings → Environments**:
   - Create an environment named `pypi` (recommended: enable *Required reviewers* and restrict deployment branches/tags to `v*`).

## 4. Commit, CI, and release tag (NOT executed; run only by repository owner)
- [ ] Review diff and commit changes on your branch / `main`.
- [ ] Push to the remote and verify [.github/workflows/ci.yml](../.github/workflows/ci.yml) passes across all jobs (`lint-and-checks`, `test` `3.12–3.15` Windows/Linux, `test-pdf-and-ocr-optional`, `security-audit`).
- [ ] Only after explicit approval, create and push the release tag (`git tag v0.1.0 && git push origin v0.1.0`) to trigger [.github/workflows/publish.yml](../.github/workflows/publish.yml) (`build` -> `twine check` -> `pypa/gh-action-pypi-publish`), then publish the GitHub Release.
