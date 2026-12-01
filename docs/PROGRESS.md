# PROGRESS — `tlate` Development Roadmap (`docs/PROGRESS.md`)

This file tracks development progress and verification milestones for `tlate` (`0.1.0`).

---

## Phase P0 — Starting-Point Verification (2026-11-29)

### 1. Workspace, Git, PyPI, and Python Support Baseline
- **Workspace (`pwd`):** `E:\coba\Translate\tlate` | **Branch:** `dev` | **Head:** `7d5ba21 Initial commit`
- **Available Python interpreters (`py -0p`):** Python `3.15.2` (default) and Python `3.13.17`.
- **External binaries on `PATH`:** neither `tesseract` nor `hunspell` is installed on the host.
- **Version / `dist/` state (at P0):** `pyproject.toml` and `src/tlate/__init__.py` were at `0.2.0` (target decision: `0.1.0`), and `dist/` held stale `0.2.0` build artifacts.
- **PyPI name availability (`2026-11-29`):**
  - `https://pypi.org/pypi/tlate/json` -> `HTTP 404`
  - `https://pypi.org/simple/tlate/` -> `HTTP 404`
  - `https://test.pypi.org/pypi/tlate/json` -> `HTTP 404`
  - Result: **`tlate` is unclaimed/available on PyPI and TestPyPI.**
- **Python release status (`https://devguide.python.org/versions/`, verified `2026-11-29`):**
  - `3.15` (PEP 790): `bugfix` (released `2026-10-09`, EOL `2031-10`)
  - `3.14` (PEP 745): `bugfix` (released `2025-10-07`, EOL `2030-10`)
  - `3.13` (PEP 719): `security` (released `2024-10-07`, EOL `2029-10`)
  - `3.12` (PEP 693): `security` (released `2023-10-02`, EOL `2028-10`)
  - `3.11` (PEP 664): `security` (released `2022-10-24`, EOL `2027-10`)
  - `3.10` (PEP 619): `end-of-life` (released `2021-10-04`, EOL `2026-10-01`)
  - Mismatch: `pyproject.toml` still declares `requires-python = ">=3.10"` (EOL), classifiers `3.10–3.13`, and `ruff.target-version = "py310"`; `.github/workflows/ci.yml` tests `3.10–3.13` and omits `3.14–3.15` (deferred to P1b).

### 2. Installation, Test, Eval, and Validator Verification
- **Minimal test-blocker fixes applied in P0:**
  1. `tests/test_evals.py`: added `sys.modules[SPEC.name] = MOD` before `SPEC.loader.exec_module(MOD)` to fix Python 3.13 `pytest` collection failure (`AttributeError` in `@dataclass` on `evals/run_evals.py`).
  2. `scripts/check_markdown_links.py`: updated directory filter to skip any `.venv*` directory (such as `.venv313`), preventing `test_markdown_links_check_passes_on_repo` from scanning site-packages Markdown files.
- **`.venv313` (Python `3.13.17`) `pip install -e ".[dev,pdf,ocr]"`:** exit `0`, `pip check` clean (`No broken requirements found.`).
  - `pytest -q -rs`: **`144 passed in 33.57s`** (`0` failed, `0` skipped, exit `0`).
  - `evals/run_evals.py`: **`23/23 passed`** in `1168.84 ms`.
  - `evals/run_layout_metrics.py`: **`6 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL`** (`06_rtl_arabic_en_ar` checks `(a)–(h)` pass, `(i)` `text_match_ratio = 0.9002`).
  - `evals/run_benchmarks.py`: **`7/7 passed`** in `14945.55 ms` (cumulative ablation `273471 -> 124342` tokens, `54.53%` savings).
  - `ruff check src tests scripts evals`: `All checks passed!`
  - `scripts/validate_skill.py --strict-tlate`: `OK: skills\tlate`
  - `scripts/check_markdown_links.py`: `OK: checked 50 Markdown file(s), 0 broken local links.`
  - `scripts/check_licenses.py`: `OK: dependency license inventory and PyMuPDF notices verified.`
- **`.venv` (Python `3.15.2`) `pip install -e ".[dev,pdf,ocr]"`:** exit `0`, `pip check` clean, **with caveats**:
  - `onnxruntime` skipped due to marker `python_version < '3.14'`.
  - `pymupdf` backtracked from `2.2` to `1.28.2` (`DeprecationWarning: 'typing.ByteString'`).
  - `pyclipper 1.4.0` lacked a `cp315` wheel and built from sdist (requires local C++ build tools).
  - `pytest -q -rs`: **`144 passed, 1 warning in 29.57s`** (`0` failed, `0` skipped, exit `0`).

### 3. Real OCR Verification (`.venv313` & `.venv`)
- **Live `RapidOcrEngine` / `tlate ocr` failure on Python 3.13:**
  - Running `RapidOcrEngine().recognize(...)` and `tlate ocr` with `rapidocr 3.10.0` + `onnxruntime 1.32.0` on self-made scanned/mixed PDFs crashed with **`ValueError: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()`** at `src/tlate/ocr/engines.py:94` (`boxes = getattr(raw, "boxes", None) or []`), because `rapidocr 3.10.0` returns `raw.boxes` as a `numpy.ndarray`.
  - Calling `RapidOCR()` directly on a 200 DPI rendered page (`1653x2339`) succeeded in `0.011s` init + `1.392s` inference with **100% character/word accuracy** (mean confidence `0.9920`, min `0.9873`) using 3 ONNX models bundled inside `rapidocr-3.10.0` (**zero network download**).
- **Python 3.15 `tlate ocr` behavior:** exited cleanly with exit code `5` (`DependencyMissingError`) because `onnxruntime` is skipped above `< 3.14`.

### 4. Dependency Health Audit (Report Only)
Queried PyPI JSON API and OSV (`https://api.osv.dev/v1/querybatch`) on `2026-11-29` (`0` known OSV advisories on latest versions of all 30 queried packages). Criterion failures / gaps found:
1. **Python matrix & markers:** `pyproject.toml` sets `requires-python = ">=3.10"` (EOL), while latest `pymupdf 2.2`, `Pillow 13.0.0`, `onnxruntime 1.32.0`, and `shapely 2.2.0` require `>=3.11`, and `numpy 2.5.5` requires `>=3.12`.
2. **OCR stack on Python 3.14–3.15:** `onnxruntime>=1.17; python_version < '3.14'` blocks Python 3.14 even though `onnxruntime 1.32.0` has `cp314` wheels on Win/Linux; however, `onnxruntime 1.32.0` and `pyclipper 1.4.0` still lack `cp315` wheels on Win/Linux. `rapidocr 3.10.0` classifiers only list up to `3.13` and crashes `engines.py:94`.
3. **PDF backtracking & license:** `pymupdf 2.2` (`AGPL-3.0 / Artifex`, optional `[pdf]`) backtracked to `1.28.2` on Python 3.15; `pymupdf-layout 2.2`, `pymupdf4llm 2.2`, `omegaconf 2.4.0`, and `colorama 0.4.6` omit `license` metadata in PyPI JSON.
4. **CI & hygiene gaps:** `.github/workflows/ci.yml` tests EOL `3.10` and omits `3.14`/`3.15` and `[ocr]` tests; lacks `pip-audit`, `.github/dependabot.yml`, scheduled audit, and SHA/maintained action pinning; `.pre-commit-config.yaml` pins `ruff-pre-commit v0.8.0` and omits `evals/`.
5. **External reference check (`github.com/Overdue-Lin/pdf-translate-skill`):** GitHub API confirms `license: None` (no `LICENSE` file in root) and no real OCR engine (it uses LLM visual transcription into LaTeX).

---

## Phase P1 — Legacy Purge, Internationalization, and Language Packs (2026-11-30)

### 1. Legacy Purge & Versioning
- Deleted stale `dist/` artifacts, `docs/repo-meta.md`, `docs/releases/v0.2.0.md` (and empty `docs/releases/`), plus superseded style guides (`docs/style-guide-id.md`, `skills/tlate/references/style-guide-id.md`, `skills/tlate/references/style-guides/{id,en,ja,ar}.md`, and `kit_data` mirrors).
- Reset package version to `0.1.0` and set repository URL placeholder `https://github.com/OWNER/tlate` across `pyproject.toml`, `src/tlate/__init__.py`, `CITATION.cff`, docs, and tests; restarted `CHANGELOG.md` fresh at `[0.1.0]` / `[Unreleased]`.

### 2. Required `--to`, `tlate-output/`, and English-Only Tool Code
- Removed implicit `"id"` defaults from `init`, `inspect`, `extract`, `ocr`, `batch`, `apply`, `qa`, `glossary-scan`, `make_result_dir`, `QAResult`, `run_qa`, `source_leftovers`, and `spellcheck` (missing `--to` without `MANIFEST.json`/`segments.meta.json` exits `2`).
- Changed default output directory from `translations/` to `tlate-output/` in `safety.py`, `cli.py`, `.gitignore`, `AGENTS.md`, `skills/tlate/`, docs, and tests.
- Removed hardcoded `ID_STOP`/`EN_STOP` constants, Indonesian glossary headers/aliases, and Indonesian strings/regexes from `languages.py`, `glossary.py`, `qa.py`, `skip_rules.py`, `cli.py`, `scripts/check_licenses.py`, and `scripts/validate_skill.py`.

### 3. Language Packs (`languages/<bcp47>/`), `tlate lang check`, and Tool Language Guard
- Created 24 modular language packs under `languages/<bcp47>/` (`pack.json`, `style-guide.md`, `glossary-template.md`), mirrored into `src/tlate/languages_data/` for wheel/editable packaging, with `status: "draft"` and honest `known_gaps`.
- Moved all Indonesian style rules unchanged in substance into `languages/id/style-guide.md`.
- Implemented `tlate lang check` (`--dir`, `--json`), draft/generic stderr warnings on CLI commands, `language_pack_status` + `unchecked_rules` in `tlate qa` Markdown/JSON output, deterministic typography/script QA checks, and [docs/adding-a-language.md](adding-a-language.md).
- Added [scripts/check_tool_language.py](../scripts/check_tool_language.py) and [scripts/tool_language_allowlist.json](../scripts/tool_language_allowlist.json) (`0` allowlist entries), wired into `.pre-commit-config.yaml` and `.github/workflows/ci.yml`.
- Synced `src/tlate/kit_data/` with `AGENTS.md` and `skills/tlate/**`.

### 4. Verification (`.venv313`)
- `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
- `.\.venv313\Scripts\pytest.exe -q -rs` → `148 passed` (`0` failed, `0` skipped)
- `.\.venv313\Scripts\python.exe evals/run_evals.py` → `23/23 passed`
- `.\.venv313\Scripts\python.exe evals/run_layout_metrics.py` → `6 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL`
- `.\.venv313\Scripts\python.exe scripts/validate_skill.py --strict-tlate` → `OK: skills\tlate`
- `.\.venv313\Scripts\python.exe scripts/check_markdown_links.py` → `OK: checked 139 Markdown file(s), 0 broken local links.`
- `.\.venv313\Scripts\python.exe scripts/check_tool_language.py` → `OK: checked 130 tool file(s), 0 disallowed Indonesian words.`
- `.\.venv313\Scripts\python.exe scripts/check_licenses.py` → `OK: dependency license inventory and PyMuPDF notices verified.`
- `.\.venv313\Scripts\tlate.exe lang check` → `24` packs checked, all `OK` (`status=draft`)

---

## Phase P1b — Dependency & Python Modernization (2026-11-30 / 2026-12-01)

### 1. Live Audit & Modernization Results (PyPI, GitHub, OSV, `pip-audit`)
- **Python `>=3.12`:** Python `3.10` reached EOL on `2026-10-01` (`endoflife.date` / `devguide.python.org`). Updated `requires-python = ">=3.12"`, classifiers `3.12–3.15`, `[tool.ruff] target-version = "py312"`, and removed Python `<3.12` compatibility code (`tomllib` fallback in `scripts/check_licenses.py`). Added [docs/python-support.md](python-support.md).
- **Removed stale `[dev]` OOXML packages:** `python-docx 1.2.0` (`2025-06-16`, cls `<=3.11`), `python-pptx 1.0.2` (`2024-08-07`, cls `<=3.12`), and `openpyxl 3.1.5` (`2024-06-28`, cls `<=3.11`) failed Criteria 1–2. Removed them from `[dev]` in `pyproject.toml` and replaced all test/eval usages with stdlib `zipfile + xml.etree.ElementTree` ([tests/ooxml_fixtures.py](../tests/ooxml_fixtures.py)).
- **OCR engine modernized across full `3.12–3.15` matrix (`[ocr]`):**
  - `rapidocr 3.10.0` + `onnxruntime 1.32.0` (`onnxruntime` and `pyclipper 1.4.0` lack `cp315` Win/Linux wheels; `rapidocr` cls `<=3.13`) and `pytesseract 0.3.13` (`2024-08-16` stale, cls `<=3.12`) failed Criteria 1–2.
  - Adopted `tesserocr>=2.13.0` (`2026-11-12`, `MIT`, `0` OSV advisories, `0` Python transitive deps, `cp312–cp315` Win/Linux wheels bundling `libtesseract 5.5.4` + `leptonica 1.87.0`) in `[ocr] = ["pypdfium2>=5.0", "Pillow>=12.0", "tesserocr>=2.13.0"]`, removing `[ocr-tesseract]` and all `python_version < ...` restriction markers.
  - Implemented `TesserocrEngine` (with `TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX` discovery and explicit non-downloading guidance when `tessdata` is missing), direct-CLI `TesseractOcrEngine` (no `pytesseract` required), and fixed `_parse_rapidocr_result` numpy `ndarray` truthiness in [src/tlate/ocr/engines.py](../src/tlate/ocr/engines.py).
- **PDF library audit (`[pdf]`):** `pymupdf 2.2` (`2026-11-25`, `AGPL-3.0 / Artifex`) pulls `onnxruntime` (no `cp315` wheel, causing `pip` on Python `3.15` to backtrack to `pymupdf 1.28.2`, `2026-08-06`, `0` deps) and `pymupdf-layout` / `pymupdf4llm` (empty wheel license metadata). Permissive alternatives (`pypdfium2 5.15.2`, `pikepdf 10.18.3`, `reportlab 5.1.2`, `fonttools 4.69.1`, `pypdf 7.2.0`) pass Criteria 1–6 but lack non-destructive content-stream redaction and HTML/CSS Story box reflow, so `pymupdf` stays strictly optional `[pdf]`.
- **Documentation & Hygiene:** Added [docs/dependencies.md](dependencies.md), updated [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md), extended [scripts/check_licenses.py](../scripts/check_licenses.py) with `importlib.metadata` license validation (and unit tests in [tests/test_repo_checks.py](../tests/test_repo_checks.py)), pinned all GitHub Actions in `.github/workflows/ci.yml` and `.github/workflows/publish.yml` to commit SHAs, updated CI `[ocr]` & monthly `security-audit` (`pip check` + `pip-audit` + license scan), added `.github/dependabot.yml`, and updated `.pre-commit-config.yaml` (`ruff-pre-commit v0.17.6`, covering `evals/`).

### 2. Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `pip install -e ".[dev,pdf,ocr]"` + `pip check` → `No broken requirements found.` (`tesserocr 2.13.0` / `tesseract 5.5.4`)
  - `pip-audit` → `No known vulnerabilities found` (exit `0`)
  - `ruff check src tests scripts evals` → `All checks passed!`
  - `pytest -q -rs` → `151 passed in 36.95s` (`0` failed, `0` skipped)
  - `python evals/run_evals.py` → `23/23 passed in 1174.81 ms`
  - `scripts/check_licenses.py`, `scripts/check_tool_language.py`, `scripts/check_markdown_links.py`, `scripts/validate_skill.py --strict-tlate` → all `OK`
- **`.venv` (`3.15.2`):**
  - `pip install -e ".[dev,pdf,ocr]"` + `pip check` → `No broken requirements found.` (`tesserocr 2.13.0` / `tesseract 5.5.4`, `pymupdf 1.28.2`)
  - `pip-audit` → `No known vulnerabilities found` (exit `0`)
  - `pytest -q -rs` → `151 passed, 1 warning in 35.02s` (`ByteString` warning from `pymupdf 1.28.2`)

---

## Phase P2 — Security, Protection Policy Enforcement, and Signature Neutralization (2026-12-01)

### 1. Shared Protection Detector & Policy Enforcement
- Added [src/tlate/protection.py](../src/tlate/protection.py) with pure-stdlib `detect_protection(path: Path) -> ProtectionReport`, `enforce_protection_policy(...)`, `detect_legal_content(text_or_path)`, and ZIP/XML signature-neutralization helpers. Works even when optional extras (`[pdf]`, `[office]`, `[ocr]`) are missing.
- Wired `enforce_protection_policy` across `init`, `inspect`, `extract`, `ocr`, `apply`, and `compare` in [src/tlate/cli.py](../src/tlate/cli.py), [src/tlate/pipeline.py](../src/tlate/pipeline.py), [src/tlate/ocr/pipeline.py](../src/tlate/ocr/pipeline.py), [src/tlate/compare.py](../src/tlate/compare.py), and format handlers (`ooxml.py`, `epub.py`, `pdf.py`, `safety.py`). Fixed `cmd_init` to refuse encrypted/DRM/unacknowledged protected inputs **before** creating any `tlate-output/` directory or partial files, even when optional extras are absent.
- Enforced exact `encrypted_open` refusal (`exit 4`) with `"File is password-protected. Open it with the official app using your own password, save an unprotected copy, and run tlate on that copy."`, unconditional `drm` refusal (`exit 4`, no override), `--allow-edit-restricted` (preserving OOXML protection XML unchanged; refusing `apply` on edit-restricted PDFs so `/Encrypt` is never altered/stripped), `--allow-signed` (removing/neutralizing signature parts in DOCX/PPTX/XLSX/EPUB/PDF outputs, verifying clean reopen, and writing `reports/provenance.json` with `note: "unsigned derivative translation; not certified"`), and report-only `macros_or_active`.
- Added pure-stdlib image dimension header parsing (`_stdlib_image_size`) and `DecompressionBombError` -> `ResourceLimitError` handling in [src/tlate/images.py](../src/tlate/images.py), plus legal-document marker disclaimers (`"not a certified/sworn translation"`) in CLI output and `QA_report.md` ([src/tlate/qa.py](../src/tlate/qa.py)).
- Added [docs/protected-files.md](protected-files.md) and [docs/design-password-mode.md](design-password-mode.md), updated [SECURITY.md](../SECURITY.md), [docs/security-and-copyright.md](security-and-copyright.md), [README.md](../README.md), [docs/claims.md](claims.md), [skills/tlate/SKILL.md](../skills/tlate/SKILL.md) (mirrored to `src/tlate/kit_data/`), and added 13 collected test cases in [tests/test_protection.py](../tests/test_protection.py).

### 2. Detected vs. Not Handled Summary
- **Detected:** PDF `/Encrypt` (raw scan + `pymupdf` `needs_pass` / `permissions`), Office `OLE_MAGIC` & RMS/IRM streams, ZIP `flag_bits & 0x1`, EPUB `META-INF/rights.xml` and non-font-obfuscation `META-INF/encryption.xml` (while allowing IDPF & Adobe font obfuscation), OOXML `w:documentProtection` / `w:writeProtection` / `w:readOnlyRecommended` / `sheetProtection` / `workbookProtection` / `fileSharing` / `p:modifyVerifier` (pure-stdlib ElementTree, no `lxml` required), PDF/OOXML/EPUB digital signatures, OOXML/PDF macros & active content, ZIP path traversal / zip bombs / image decompression bombs, and legal-document disclaimer markers.
- **Not handled (out of scope):** Password prompting or decryption (`docs/design-password-mode.md` is design-only), DRM removal, `apply` on edit-restricted PDFs, signature preservation/re-signing, macro/JavaScript/form-widget translation or execution, and compressed PDF `/ObjStm` `/Encrypt` parsing without `[pdf]`/`[ocr]`.

### 3. Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv313\Scripts\python.exe -m pytest -q -rs` → `164 passed in 40.11s` (`0` failed, `0` skipped)
  - `.\.venv313\Scripts\python.exe evals/run_evals.py` → `23/23 passed in 1326.93 ms`
  - `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/check_licenses.py`, `scripts/validate_skill.py --strict-tlate` → all `OK`
- **`.venv` (`3.15.2`):**
  - `.\.venv\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv\Scripts\python.exe -m pytest -q -rs` → `164 passed, 1 warning in 40.11s` (`ByteString` `DeprecationWarning` from `pymupdf 1.28.2`, `0` failed, `0` skipped)
  - `scripts/check_tool_language.py`, `scripts/check_markdown_links.py`, `scripts/check_licenses.py`, `scripts/validate_skill.py --strict-tlate` → all `OK`

---

---

## Phase P3 — Adaptive PDF Layout Alignment, OCR Parity, `--allow-extra-pages`, & `+25%` Evidence (2026-12-01)

### 1. Adaptive PDF Layout Alignment & Deliverables
- **Per-role font minimums & hierarchy ([src/tlate/pdf/layout.py](../src/tlate/pdf/layout.py), [src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py), [src/tlate/pdf/metrics.py](../src/tlate/pdf/metrics.py)):**
  - Added `role_min_ratios` (`0.75x` source size for `title`, `0.70x` source size for `heading`, `subheading`, `body`, `caption`, and `footnote`) and `compute_role_min_size()` combining relative ratios with absolute floors (`title: 12.0`, `heading: 10.0`, `subheading: 9.0`, `body: 7.0`, `caption: 6.5`, `footnote: 6.0` pt), never enlarging above source size when the source block is already smaller.
  - Updated `classify_roles` so a distinct page-1 document title (`>= 1.65x` body size) does not pull smaller section headings into `title`, and guarded role harmonization against violating per-block `compute_role_min_size()` floors while preserving `ROLE_HIERARCHY` (`title > heading > subheading > body > caption >= footnote`) and never enlarging shorter translations.
- **Page count parity default + `--allow-extra-pages` opt-in ([src/tlate/formats/base.py](../src/tlate/formats/base.py), [src/tlate/formats/pdf.py](../src/tlate/formats/pdf.py), [src/tlate/cli.py](../src/tlate/cli.py), [src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py)):**
  - Strict equal page count remains the default (`ApplyOptions.allow_extra_pages: bool = False`), rendering overflowing blocks unclipped (`scale_low=0.0`) with `overflow_after_adaptive_fit` flags.
  - Added `--allow-extra-pages` on `tlate apply` and `ApplyOptions.allow_extra_pages`, spilling overflowing trailing text via `pymupdf.Story` + `DocumentWriter` onto appended continuation pages (recording `spilled_to_extra_pages: True`, `continuation_pages`, and `extra_pages_added`).
- **OCR-derived blocks through the SAME adaptive layout engine ([src/tlate/ocr/pipeline.py](../src/tlate/ocr/pipeline.py), [src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py), [src/tlate/pdf/metrics.py](../src/tlate/pdf/metrics.py)):**
  - Classified OCR and hybrid segments using `classify_roles()` in `run_ocr` (with multi-line OCR bbox height normalization) and removed the isolated OCR font-sizing branch in `PyMuPdfEngine.apply_edits` so `ocr_overlay_replacement` segments pass through the exact same 5-step fitting, role harmonization, hierarchy enforcement, collision-free expansion, and overflow flagging.
- **Conservative risky layout handling ([src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py)):**
  - `inspect` detects `multi_column`, `text_over_image`, `rotated_or_vertical_text`, `fixed_table_cells`, and `form_fields`; `apply_edits` emits `rotated_or_vertical_text` in `review_flags` for rotated blocks and notes non-translated interactive form widgets.
- **`+25%` expansion comparison, OCR eval, & docs ([evals/run_layout_metrics.py](../evals/run_layout_metrics.py), [docs/layout-metrics.md](layout-metrics.md), [docs/formats/pdf.md](formats/pdf.md)):**
  - Extended `evals/run_layout_metrics.py` from 7 to 9 cases (`08_plus25_expansion_comparison` proving **`4/4`** blocks overflowed under the old fixed `0.90` rule vs **`0/4`** overflow under the adaptive engine, and `09_ocr_derived_blocks` verifying OCR blocks pass all metrics `(a)–(i)`, plus `fixed_table_cells` in `07_risky_layouts_inspect`).
  - Added unit/integration coverage in [tests/test_pdf_layout.py](../tests/test_pdf_layout.py), [tests/test_format_pdf.py](../tests/test_format_pdf.py), and [tests/test_pdf_adaptive_layout.py](../tests/test_pdf_adaptive_layout.py).

### 2. Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv313\Scripts\pytest.exe -q -rs` → `168 passed in 43.36s` (`0` failed, `0` skipped)
  - `.\.venv313\Scripts\python.exe evals\run_evals.py` → `23/23 passed in 1195.67 ms`
  - `.\.venv313\Scripts\python.exe evals\run_layout_metrics.py` → `8 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL` (`08_plus25_expansion_comparison`: `old_fixed_090=4/4 overflowed` vs `adaptive=0/4 overflowed`; `09_ocr_derived_blocks`: `PASS`; `06_rtl_arabic_en_ar`: `(a)–(h)` pass, `(i)` `0.9002` `ToUnicode` CMap)
  - `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/validate_skill.py --strict-tlate` → all `OK`
- **`.venv` (`3.15.2`):**
  - `.\.venv\Scripts\pytest.exe -q -rs` → `168 passed, 1 warning in 42.95s` (`ByteString` `DeprecationWarning` from `pymupdf 1.28.2`, `0` failed, `0` skipped)
  - `.\.venv\Scripts\python.exe evals\run_layout_metrics.py` → `8 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL`

---

## Phase P4 — Efficiency Audit, Streaming QA, & Human Review Layer (2026-12-01)

### 1. Streaming Extraction & QA Audit
- Added incremental `iter_segments()` and `iter_translations()` in [src/tlate/segments.py](../src/tlate/segments.py), streaming `LegalContentScanner` in [src/tlate/protection.py](../src/tlate/protection.py) (replacing full-document `"\n".join(...)` scans in `pipeline.py` and `ocr/pipeline.py`), `collect=False` in `stream_extract_to` for `tlate extract`, and streaming `build_cost_preview(Iterable[Segment])` in [src/tlate/memory.py](../src/tlate/memory.py).
- Added incremental `iter_qa_chunks()` across [src/tlate/formats/base.py](../src/tlate/formats/base.py), [src/tlate/formats/plaintext.py](../src/tlate/formats/plaintext.py) (plus streaming `PlainTextHandler.iter_extract`), [src/tlate/formats/subtitles.py](../src/tlate/formats/subtitles.py) (streaming `_iter_cues_file` for `iter_extract`, `unit_count`, and `extra_qa`), [src/tlate/formats/pdf.py](../src/tlate/formats/pdf.py) / [src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py) (`iter_plain_text`), [src/tlate/formats/androidxml.py](../src/tlate/formats/androidxml.py), and [src/tlate/formats/po.py](../src/tlate/formats/po.py).
- Refactored `run_qa`, `source_leftovers` (`_LeftoverScanner`), `_TypographyScanner`, and `check_duplicate_consistency` in [src/tlate/qa.py](../src/tlate/qa.py) to process chunks and `iter_segments()` incrementally with bounded memory (skipping hunspell buffering when `hunspell` is absent).
- Added `"format"` metadata to embedded image inspection entries in [src/tlate/images.py](../src/tlate/images.py).
- Removed stale `overflow_after_10pct_shrink` references from [docs/efficiency.md](efficiency.md), [docs/qa.md](qa.md), [docs/formats/ocr.md](formats/ocr.md), [docs/troubleshooting.md](troubleshooting.md), [docs/evals.md](evals.md), [docs/known-issues.md](known-issues.md), and [skills/tlate/references/qa-checklist.md](../skills/tlate/references/qa-checklist.md) (mirrored to `src/tlate/kit_data/`).

### 2. Quality Definition & Human Review Layer
- Added `generate_review_csv(...)` in [src/tlate/qa.py](../src/tlate/qa.py), `--review-csv <path>` on `tlate qa`, and `tlate review-sheet` in [src/tlate/cli.py](../src/tlate/cli.py) writing deterministic RFC 4180 CSV templates (exclusive `write_new_text`, never overwrites) prioritizing 100% of flagged segments (`low_ocr_confidence`, `overflow_after_adaptive_fit`, `ocr_overlay_replacement`, `fuzzy_tm_suggestion`, etc.) followed by a stratified sample across beginning, middle, and end thirds.
- Documented deterministic vs. human review layers, the 5-dimension Human Review Rubric (`Accuracy`, `Fluency`, `Terminology`, `Register`, `Formatting`, `1–5` scale), the sampling guide (`100%` flagged + `10%` stratified), manual back-translation sampling, and the manual MT-comparison confidentiality warning in [docs/qa.md](qa.md), [skills/tlate/references/qa-checklist.md](../skills/tlate/references/qa-checklist.md), and [skills/tlate/SKILL.md](../skills/tlate/SKILL.md) (mirrored to `src/tlate/kit_data/`).

### 3. Benchmarks & Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv313\Scripts\python.exe -m pytest -q -rs` → `170 passed in 50.51s` (`0` failed, `0` skipped; `tests/test_setup.py`: `3 passed in 0.72s`)
  - `.\.venv313\Scripts\python.exe evals/run_benchmarks.py` → `7/7 passed in 19828.47 ms` (`272943 -> 124314` tokens, `54.45%` savings; peak memory `1.41–11.27 MB`)
  - `.\.venv313\Scripts\python.exe evals/run_evals.py` → `23/23 passed in 1423.89 ms`
  - `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/validate_skill.py --strict-tlate` → all `OK`
- **`.venv` (`3.15.2`):**
  - `.\.venv\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv\Scripts\python.exe -m pytest -q -rs` → `170 passed, 1 warning in 51.59s` (`ByteString` `DeprecationWarning` from `pymupdf 1.28.2`, `0` failed, `0` skipped; `tests/test_setup.py`: `3 passed in 0.95s`)
  - `.\.venv\Scripts\python.exe evals/run_benchmarks.py` → `7/7 passed in 15467.47 ms` (`272943 -> 124314` tokens, `54.45%` savings; peak memory `1.64–11.27 MB`)
  - `.\.venv\Scripts\python.exe evals/run_evals.py` → `23/23 passed in 1355.09 ms`
  - `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/validate_skill.py --strict-tlate` → all `OK`

---

---

## Phase P5 — Skill, `AGENTS.md`, Reference Sync, & Validator Hardening (2026-12-01)

### 1. `AGENTS.md` & `skills/tlate/SKILL.md` Alignment
- Updated [AGENTS.md](../AGENTS.md) as the 100% English, language-neutral single source of truth pointing to `languages/<tgt>/pack.json`, `languages/<tgt>/style-guide.md`, and [skills/tlate/references/style-guides/default.md](../skills/tlate/references/style-guides/default.md) (with explicit `draft` / `generic` warnings stating what is NOT deterministically checked).
- Removed stale `rapidocr model downloads` wording in favor of OCR model / `tessdata` downloads (`tlate[ocr]` uses `tesserocr` + `tessdata`).
- Expanded Hard Rule 5 and `Explicit User Consent & Safety Rules` in [AGENTS.md](../AGENTS.md) and [skills/tlate/SKILL.md](../skills/tlate/SKILL.md) (kept at `209` lines, well under the `500`-line limit, with accurate Python `>= 3.12` / `[ocr]` `tesserocr` / `[pdf]` `PyMuPDF AGPL-3.0 / Artifex` frontmatter) to require explicit user consent BEFORE:
  - processing `signed` files (`--allow-signed`, warning original signatures become invalid, are stripped/neutralized, and recorded in `reports/provenance.json`),
  - processing `edit_restricted` files (`--allow-edit-restricted`, confirming authorization; OOXML restrictions preserved untouched, edit-restricted PDFs refused on `apply`),
  - processing sensitive/confidential content (explicitly warning that segment text sent to the user's chosen AI model **leaves the local machine**),
  - network access, external API calls, or downloading OCR models / `tessdata` / packages (`pip install`),
  - writing/modifying files outside the working/result folder, and
  - running any `git` command or touching `.git/`.
- Added explicit `"not a certified/sworn translation"` notices for legal-looking/signed content, `--allow-extra-pages` opt-in rule (page count matches source by default), `stable-prefix.md` once-per-session loading rule, `cost_preview` guidance (`segments_total`, `segments_pending`, `skipped_by_reason`, `estimated_input_tokens`, `estimated_output_tokens`, `estimated_batches`) paired with `"never skip, truncate, or summarize segments to save tokens"`, `--review-csv` / `tlate review-sheet`, and large-document sectioned/resumable workflows.

### 2. Reference Consistency & `kit_data` Byte-for-Byte Sync
- Updated [skills/tlate/references/layout-by-format.md](../skills/tlate/references/layout-by-format.md) to align with P1–P4 (`tlate-output/`, `zipfile + lxml` for `[office]`, `tesserocr` + local `tessdata`, `compute_role_min_size()` `0.75x`/`0.70x`/`7.0pt` body floor, `--allow-extra-pages`, `--allow-signed`/`--allow-edit-restricted`/`provenance.json`, and `"not a certified/sworn translation"`).
- Updated [skills/tlate/references/qa-checklist.md](../skills/tlate/references/qa-checklist.md) to include `language_pack_status`/`unchecked_rules`, `--allow-extra-pages` caveat, expanded consent gates, `provenance.json`, and the non-certified/sworn notice.
- Verified thin runtime pointers ([CLAUDE.md](../CLAUDE.md), [GEMINI.md](../GEMINI.md), [.cursor/rules/tlate.mdc](../.cursor/rules/tlate.mdc), [.github/copilot-instructions.md](../.github/copilot-instructions.md)) and synced all 10 `KIT_FILES` byte-for-byte into `src/tlate/kit_data/`.

### 3. Strict Validator & Tests
- Extended `validate_tlate_rules` in [scripts/validate_skill.py](../scripts/validate_skill.py) (`--strict-tlate`) to enforce `signed`, `edit_restricted`, sensitive-content machine-egress warning (`leaves the local machine`), network/downloads/`tessdata`, outside-folder writes, `"not a certified/sworn translation"`, `stable-prefix.md` once-per-session rule, `cost_preview`, no-skip/truncate/summarize rule, and glossary/pilot `STOP` checkpoints.
- Expanded [tests/test_validate_skill.py](../tests/test_validate_skill.py) with negative tests for every new rule and updated `AGENTS.md` single-source assertions.

### 4. Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv313\Scripts\python.exe -m pytest -q -rs` → `171 passed in 57.58s` (`0` failed, `0` skipped)
  - `.\.venv313\Scripts\python.exe evals/run_evals.py` → `23/23 passed in 1850.26 ms`
  - `scripts/validate_skill.py --strict-tlate` (`OK: skills\tlate`), `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/check_licenses.py` → all `OK`
- **`.venv` (`3.15.2`):**
  - `.\.venv\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv\Scripts\python.exe -m pytest -q -rs` → `171 passed, 1 warning in 65.38s` (`ByteString` `DeprecationWarning` from `pymupdf 1.28.2`, `0` failed, `0` skipped)
  - `.\.venv\Scripts\python.exe evals/run_evals.py` → `23/23 passed in 1922.77 ms`
  - `scripts/validate_skill.py --strict-tlate`, `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/check_licenses.py` → all `OK`

---

## Phase P6 — Evals and Release Prep (2026-12-01)

### 1. Extended Evaluation Suite (`evals/run_evals.py`, `tests/test_evals.py`, `docs/evals.md`)
- Extended [evals/run_evals.py](../evals/run_evals.py) from `23` to **`33` deterministic cases** adding:
  - **P2 security & archive limits (`24`–`27`):** `encrypted_open` / `drm` exit `4` refusal on `init` without `[pdf]`/`[office]` extras, `signed` DOCX+PDF neutralization + `provenance.json` (`--allow-signed`), `edit_restricted` OOXML `word/settings.xml` verbatim preservation (`--allow-edit-restricted`), and ZIP path-traversal / zip-bomb exit `4` refusal.
  - **P3 adaptive PDF & OCR layout (`28`–`29`):** `+25%` expansion comparison (`0/4` overflow under adaptive engine vs `4/4` under fixed `0.90` baseline) and OCR-derived blocks routed through the adaptive PDF layout engine (`role` classification, `ocr_overlay_replacement`, and layout metrics `(a)–(i)`).
  - **P4 efficiency & human review (`30`–`31`):** resumable 620-segment extraction (`--resume`), resumable batching, strict `--budget-tokens` exit `7` refusal without trimming, and `tlate qa --review-csv` generation (`REVIEW_CSV_COLUMNS`, flagged priority, stratified sample, exclusive-write exit `4`).
  - **Language packs (`32`–`33`):** `tlate lang check --json` across all `24` packs (`status == "draft"`, keeping `id` and `en` at `"draft"`) and `draft` / `generic` fallback warnings + `unchecked_rules` across `en->id`, `id->en`, `en->ja`, `en->ar`, `en->de`, and generic `en->sv-SE`.
- Updated [tests/test_evals.py](../tests/test_evals.py) (`assert len(results) >= 33`) and [docs/evals.md](evals.md) with observed `33/33` counts and timings for Python `3.13.17` and `3.15.2`.

### 2. Release Documentation, License Notices, & Artifact Build
- Audited and finalized [README.md](../README.md) (honest scope with zero CLI LLM calls, exact dynamic-layout wording, `All languages` `draft`/generic BCP-47 explanation, `[ocr]` `tesserocr>=2.13.0` + local `tessdata`, strictly optional `[pdf]` `AGPL-3.0 / Artifex`, Python `>=3.12`, `0.1.0`, `tlate-output/`, required `--to`, `--allow-signed`/`--allow-edit-restricted`/`--allow-extra-pages`/`--review-csv`, and `https://github.com/OWNER/tlate`), [CHANGELOG.md](../CHANGELOG.md) (clean `[Unreleased]` + `[0.1.0] - 2026-12-01` without prototype history), [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) (full alignment with `pyproject.toml`, `docs/dependencies.md`, external binaries/`tessdata`, PDF fonts, and `build`/`twine`/`docutils`/`pip-audit`), [docs/claims.md](claims.md), [docs/release-checklist.md](release-checklist.md) (PyPI Trusted Publishing OIDC checklist marked NOT executed until owner approves), and [scripts/check_licenses.py](../scripts/check_licenses.py) (`docutils` release-check-only allowlist entry for `twine` -> `readme-renderer`).
- Installed `build 1.6.1` and `twine 7.0.0` in `.venv313`, rebuilt fresh `0.1.0` distributions (`dist/tlate-0.1.0-py3-none-any.whl` `259,688` bytes, `dist/tlate-0.1.0.tar.gz` `242,811` bytes), verified both with `twine check dist/*` (`PASSED`), and passed an isolated temp-venv wheel smoke test (`tlate --version`, `--help`, `lang check`, `setup`). No PyPI/TestPyPI upload, tag, or git operation was performed.

### 3. Final Verification (`.venv313` Python `3.13.17` & `.venv` Python `3.15.2`)
- **`.venv313` (`3.13.17`):**
  - `.\.venv313\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv313\Scripts\python.exe -m pytest -q -rs` → `171 passed in 110.95s` (`0` failed, `0` skipped)
  - `.\.venv313\Scripts\python.exe evals/run_evals.py` → `33/33 passed in 5539.16 ms`
  - `.\.venv313\Scripts\python.exe evals/run_layout_metrics.py` → `8 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL` (`old_fixed_090=4/4 overflowed` vs `adaptive=0/4 overflowed`)
  - `.\.venv313\Scripts\python.exe evals/run_benchmarks.py` → `7/7 passed in 25104.94 ms` (`272,943 -> 124,314` tokens, `54.45%` savings; `1.41–11.28 MB` peak heap)
  - `scripts/validate_skill.py --strict-tlate` (`OK: skills\tlate`), `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_licenses.py` (`OK`), `tlate lang check` (`24` packs `OK`, `status=draft`), `pip check` (`No broken requirements found.`), `pip-audit` (`No known vulnerabilities found`) → all `OK`
- **`.venv` (`3.15.2`):**
  - `.\.venv\Scripts\ruff.exe check src tests scripts evals` → `All checks passed!`
  - `.\.venv\Scripts\python.exe -m pytest -q -rs` → `171 passed, 1 warning in 111.02s` (`ByteString` `DeprecationWarning` from `pymupdf 1.28.2`, `0` failed, `0` skipped)
  - `.\.venv\Scripts\python.exe evals/run_evals.py` → `33/33 passed in 6320.36 ms`
  - `.\.venv\Scripts\python.exe evals/run_layout_metrics.py` → `8 PASS, 1 LIMITED_FOR_PDF, 0 unexpected FAIL`
  - `.\.venv\Scripts\python.exe evals/run_benchmarks.py` → `7/7 passed in 22252.29 ms` (`272,943 -> 124,314` tokens, `54.45%` savings; `1.64–11.26 MB` peak heap)
  - `scripts/validate_skill.py --strict-tlate`, `scripts/check_markdown_links.py` (`143` files, `0` broken links), `scripts/check_tool_language.py` (`138` files, `0` issues), `scripts/check_licenses.py` (`OK`), `tlate lang check` (`24` packs `OK`, `status=draft`), `pip check` (`No broken requirements found.`), `pip-audit` (`No known vulnerabilities found`) → all `OK`

---

## Suggested commit (for the repository owner to run)
- Changed files: `CHANGELOG.md`, `CITATION.cff`, `README.md`, `THIRD_PARTY_NOTICES.md`, `docs/PROGRESS.md`, `docs/claims.md`, `docs/evals.md`, `docs/release-checklist.md`, `evals/run_evals.py`, `pyproject.toml`, `scripts/check_licenses.py`, `tests/test_evals.py`, `tests/test_repo_checks.py`
- Message:
  ```text
  release(v0.1.0): finalize P6 evals, release metadata, license checks, and wheel verification

  Extend evals/run_evals.py from 23 to 33 deterministic cases covering P2 protection/archive
  limits, P3 adaptive PDF/OCR layout (+25% 0/4 vs 4/4 fixed 0.90 baseline), P4 resume/budget/
  review-csv, and 24-pack + draft/generic language QA; update tests/test_evals.py and
  docs/evals.md; audit README.md, CHANGELOG.md, THIRD_PARTY_NOTICES.md, docs/claims.md, and
  docs/release-checklist.md for v0.1.0; set GitHub URLs to https://github.com/sndiy/tlate and
  author metadata to Sendy across pyproject.toml, CITATION.cff, README.md,
  docs/release-checklist.md, and tests/test_repo_checks.py; allowlist twine's release-check
  docutils dependency in scripts/check_licenses.py; and verify sdist/wheel build, twine check,
  isolated wheel smoke test, and full test/eval/audit suites across Python 3.13.17 and 3.15.2.
  ```
