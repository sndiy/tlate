# Dependency & Security Audit (`docs/dependencies.md`)

**Verification Date:** `2026-11-30` (PyPI JSON API, GitHub repository metadata & `LICENSE` files, OSV `https://api.osv.dev/v1/querybatch`, and `pip-audit 2.10.1`).

## Acceptance Criteria

Every core, optional, and development dependency is audited against six criteria:

1. **Python `3.12–3.15` & Platform Coverage:** Declares Python `3.12–3.15` (or pure Python / `abi3`) with binary wheels on Windows and Linux.
2. **Active Maintenance:** Release within the last 12 months OR active commits / feature-complete and not archived.
3. **Zero Unpatched Advisories:** `0` known unpatched advisories on OSV / `pip-audit`.
4. **License Hygiene:** OSI-approved SPDX identifier matching the upstream `LICENSE` file (PyMuPDF `AGPL-3.0 / Artifex` is strictly optional `[pdf]` and never vendored).
5. **Footprint:** Minimal transitive dependency graph.
6. **Clean Specifiers:** Maintained lower bounds with no undocumented upper caps or silent Python-version upper markers.

---

## 1. Core & Direct Dependencies

The core `tlate` package has **0 mandatory third-party dependencies** (Python `3.12+` standard library only).

| Package | Extra / Scope | Version | Last Release Date | Supported Pythons | License SPDX (+ Repo LICENSE Check) | Advisories Status | Why Chosen | Alternatives Considered | Verification Date |
|---|---|---|---|---|---|---|---|---|---|
| *(none)* | Core runtime | — | — | `>=3.12` (`3.12–3.15`) | `MIT` (repo `LICENSE`) | `0` advisories | Stdlib-only core keeps CLI lightweight (`json`, `xml.etree`, `html.parser`, `zipfile`, `tomllib`) | Bundling `lxml` or `PyYAML` in core | `2026-11-30` |
| `lxml` | `[office]`, `[all]`, `[dev]` | `6.2.0` (`6.2.1` on `2026-11-29` lacks Win `cp314`/`cp315` wheels yet) | `2026-11-29` (`6.2.1`) / `6.2.0` Win+Linux `cp312–cp315` | `>=3.8` (`3.10–3.15` declared; `cp312–cp315` Win/Linux wheels on `6.2.0`) | `BSD-3-Clause` (repo `lxml/lxml` `BSD-3-Clause`) | `0` advisories (`6.2.0`, `6.2.1`) | Fast C-backed XML parsing/serialization with entity resolution disabled (`resolve_entities=False`) for DOCX/PPTX/XLSX | Stdlib `ElementTree` (loses namespace prefixes/comments); `python-docx`/`python-pptx`/`openpyxl` (stale releases) | `2026-11-30` |
| `PyYAML` | `[yaml]`, `[all]`, `[dev]` | `6.0.4` | `2026-11-20` | `>=3.10` (`3.10–3.15` declared; Win/Linux wheels) | `MIT` (repo `yaml/pyyaml` `MIT`) | `0` advisories | Standard `yaml.safe_load` / `yaml.dump` for YAML localization & CI checks | `ruamel.yaml` (heavier API), `strictyaml` | `2026-11-30` |
| `Pillow` | `[compare]`, `[ocr]`, `[all]`, `[dev]` | `13.0.0` | `2026-10-16` | `>=3.11` (`3.11–3.15` declared; Win/Linux wheels) | `MIT-CMU` (repo `python-pillow/Pillow` `LICENSE` matches) | `0` advisories | Side-by-side PNG compare panels, OCR crops, image size inspection | `opencv-python-headless` (larger footprint), `pyvips` (system lib) | `2026-11-30` |
| `pypdfium2` | `[ocr]`, `[dev]` | `5.15.2` | `2026-11-09` | `>=3.6` (`py3-none` platform wheels Win/Linux `3.12–3.15`) | `BSD-3-Clause` / `Apache-2.0` (`pypdfium2-team/pypdfium2` `LICENSES/` verified; `0` deps) | `0` advisories | Permissive PDFium page rasterization, text-layer inspection, and pixel-diff evaluation without PyMuPDF | `pdf2image` (requires external `poppler`), `pymupdf` (AGPL-3.0) | `2026-11-30` |
| `tesserocr` | `[ocr]` | `2.13.0` | `2026-11-12` | `>=3.10` (`3.10–3.15` declared; `cp312–cp315` Win/Linux wheels bundling `libtesseract 5.5.4` + `leptonica 1.87.0`; `0` deps) | `MIT` (`sirfz/tesserocr` `LICENSE` matches; bundled `tesseract` `Apache-2.0`, `leptonica` BSD-like) | `0` advisories | Passes all 6 criteria across Python `3.12–3.15` on Win & Linux with `0` transitive deps and zero `python_version` markers | `rapidocr` + `onnxruntime` (no `cp315` wheels), `pytesseract` (`2024-08-16` stale, cls `<=3.12`), `easyocr`, `surya-ocr` | `2026-11-30` |
| `pymupdf` | `[pdf]`, `[all]` | `2.2` (`1.28.2` on Python `3.15`) | `2026-11-25` (`2.2`) / `2026-08-06` (`1.28.2`) | `>=3.11` (`2.2` pulls `onnxruntime`, backtracking to `1.28.2` on `3.15`) | `AGPL-3.0` or Artifex commercial (`pymupdf/PyMuPDF` `COPYING`); **strictly optional, never vendored** | `0` advisories (`1.28.2`, `2.2`) | Only Python stack with non-destructive redaction (`fill=None`), MuPDF Story HTML/CSS reflow, and font subsetting | `pikepdf` + `pypdfium2` + `reportlab` + `fonttools` + `pypdf` (see Section 5) | `2026-11-30` |

---

## 2. Development, Build, Publish & Audit Dependencies

`python-docx` (`1.2.0`, released `2025-06-16`, classifiers `3.7–3.11`), `python-pptx` (`1.0.2`, released `2024-08-07`, classifiers `3.8–3.12`), and `openpyxl` (`3.1.5`, released `2024-06-28`, classifiers `3.6–3.11`) failed Criteria 1 & 2 and were **removed from `[dev]`**; tests and evals now build/inspect OOXML fixtures via stdlib `zipfile + xml.etree.ElementTree` ([tests/ooxml_fixtures.py](../tests/ooxml_fixtures.py)).

| Package | Scope | Version | Last Release Date | Supported Pythons | License SPDX (+ Repo Check) | Advisories Status | Why Chosen | Alternatives Considered | Verification Date |
|---|---|---|---|---|---|---|---|---|---|
| `pytest` | `[dev]` | `9.2.0` | `2026-10-27` | `>=3.10` (`3.10–3.15` declared; `py3-none-any`) | `MIT` (`pytest-dev/pytest` `MIT`) | `0` advisories | Standard test runner | `unittest` (stdlib, less ergonomic fixtures) | `2026-11-30` |
| `ruff` | `[dev]` | `0.17.6` | `2026-11-19` | `>=3.7` (`3.7–3.15` declared; Win/Linux wheels) | `MIT` (`astral-sh/ruff` `MIT`) | `0` advisories | Fast single-binary linter/formatter (`py312`) | `flake8` + `isort` + `black` | `2026-11-30` |
| `setuptools` | `[build-system]` | `84.2.1` | `2026-10-20` | `>=3.10` (`py3-none-any`) | `MIT` (`pypa/setuptools` `MIT`) | `0` advisories | PEP 639 `license` / `license-files` support (`>=77`) | `hatchling`, `flit-core` | `2026-11-30` |
| `build` | CI publish | `1.6.1` | `2026-09-10` | `>=3.10` (`3.10–3.15` declared; `py3-none-any`) | `MIT` (`pypa/build` `MIT`) | `0` advisories | Standard PEP 517 sdist/wheel builder | `uv build` | `2026-11-30` |
| `twine` | CI publish | `7.0.0` | `2026-07-27` | `>=3.10` (`3.10–3.14` declared; `py3-none-any`) | `Apache-2.0` (`pypa/twine` `Apache-2.0`) | `0` advisories | Distribution metadata check (`twine check dist/*`) | Manual metadata check | `2026-11-30` |
| `pip-audit` | CI security audit | `2.10.1` | `2026-06-10` | `>=3.10` (`3.10–3.14` declared; `py3-none-any`) | `Apache-2.0` (`pypa/pip-audit` `LICENSE` + OSI classifier; PyPI `license` header omitted) | `0` advisories | PyPA OSV/PyPI vulnerability scanner | `safety` (commercial DB), raw `osv` queries | `2026-11-30` |

---

## 3. Transitive Dependencies

Core `tlate`, `[office]` (`lxml`), `[yaml]` (`PyYAML`), `[compare]` (`Pillow`), `[ocr]` (`pypdfium2` + `Pillow` + `tesserocr`), and `pypdfium2` have **zero runtime transitive dependencies**. Transitive dependencies appear only in `[dev]` (`pytest`), `[pdf]` (`pymupdf 2.x`), and CI tooling (`pip-audit`). *(Note: `rapidocr`, `onnxruntime`, and `pytesseract` are no longer declared in `pyproject.toml`; rows below record packages audited during `[ocr]` evaluation and `pymupdf 2.2` transitive deps.)*

| Package | Pulled By | Version | Last Release Date | Supported Pythons | License SPDX (+ Repo Check) | Advisories Status | Why Chosen | Alternatives Considered | Verification Date |
|---|---|---|---|---|---|---|---|---|---|
| `iniconfig` | `pytest` (`[dev]`) | `2.3.1` | `2026-10-06` | `>=3.10` (`3.10–3.15`) | `MIT` | `0` advisories | Required by `pytest` | — | `2026-11-30` |
| `pluggy` | `pytest` (`[dev]`) | `1.7.0` | `2026-10-15` | `>=3.10` (`3.10–3.14`) | `MIT` | `0` advisories | Required by `pytest` | — | `2026-11-30` |
| `packaging` | `pytest`, `pytesseract`, `onnxruntime`, `pip-audit`, `build`, `twine` | `26.4` | `2026-11-23` | `>=3.10` (`3.10–3.15`) | `Apache-2.0 OR BSD-2-Clause` | `0` advisories | Required by upstream packages | — | `2026-11-30` |
| `Pygments` | `pytest` (`[dev]`), `rich` | `2.21.0` | `2026-08-17` | `>=3.9` (`3.9–3.15`) | `BSD-2-Clause` | `0` advisories | Required by `pytest` | — | `2026-11-30` |
| `colorama` | `pytest` (`[dev]`, Win), `rapidocr` | `0.4.6` | `2022-10-25` | `>=2.7` (`3.7–3.10` cls; `py3-none-any`) | `BSD-3-Clause` (OSI BSD classifier + `LICENSE.txt`; PyPI `license` omitted) | `0` advisories | Required on Windows by `pytest`/`rapidocr` | — | `2026-11-30` |
| `pymupdf-layout` | `pymupdf 2.2` (`[pdf]` on `3.12–3.14`) | `2.2` | `2026-11-25` | `>=3.11` | *Omitted in wheel metadata* (companion of `pymupdf`, `AGPL-3.0 / Artifex`) | `0` advisories | Pulled automatically by `pymupdf 2.0–2.2` | `pymupdf 1.28.2` (0 deps) | `2026-11-30` |
| `pymupdf4llm` | `pymupdf 2.2` (`[pdf]` on `3.12–3.14`) | `2.2` | `2026-11-25` | `>=3.11` | *Omitted in wheel metadata* (companion of `pymupdf`, `AGPL-3.0 / Artifex`) | `0` advisories | Pulled automatically by `pymupdf 2.0–2.2` | `pymupdf 1.28.2` (0 deps) | `2026-11-30` |
| `networkx` | `pymupdf 2.2` | `3.7` | `2026-09-21` | `!=3.14.1,>=3.12` (`3.12–3.15`) | `BSD-3-Clause` | `0` advisories | Pulled by `pymupdf 2.x` | — | `2026-11-30` |
| `numpy` | `pymupdf 2.2`, `rapidocr`, `onnxruntime`, `opencv` | `2.5.5` | `2026-11-15` | `>=3.12` (`3.12–3.15` Win/Linux) | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | `0` advisories | Pulled by `pymupdf 2.x` / `rapidocr` | — | `2026-11-30` |
| `psutil` | `pymupdf 2.2` | `7.2.2` | `2026-01-28` | `>=3.6` | `BSD-3-Clause` | `0` advisories | Pulled by `pymupdf 2.x` | — | `2026-11-30` |
| `tabulate` | `pymupdf 2.2` | `0.10.0` | `2026-03-04` | `>=3.10` (`3.10–3.14`) | `MIT` | `0` advisories | Pulled by `pymupdf 2.x` | — | `2026-11-30` |
| `pyclipper` | `rapidocr` | `1.4.0` | `2025-12-01` | `>=3.10` (`cp310–cp314` only; **no `cp315`**) | `MIT` (`fonttools/pyclipper` `MIT`) | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `shapely` | `rapidocr` | `2.2.0` | `2026-10-07` | `>=3.11` (`3.11–3.15` Win/Linux) | `BSD-3-Clause` | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `opencv-python-headless` | `rapidocr` | `5.1.0.95` | `2026-11-17` | `>=3.6` (`cp37-abi3` Win/Linux) | `Apache-2.0` | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `omegaconf` | `rapidocr` | `2.4.0` | `2026-10-09` | `>=3.10` (`3.10–3.14`) | `BSD-3-Clause` (OSI BSD classifier + `omry/omegaconf` `LICENSE`; PyPI `license` omitted) | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `six` | `rapidocr` | `1.17.0` | `2024-12-04` | `>=2.7` | `MIT` | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `tqdm` | `rapidocr` | `4.70.1` | `2026-09-11` | `>=3.8` (`3.8–3.14`) | `MPL-2.0 AND MIT` | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `colorlog` | `rapidocr` | `6.12.0` | `2026-07-23` | `>=3.6` (`3.6–3.13`) | `MIT` | `0` advisories | Pulled by `rapidocr` | — | `2026-11-30` |
| `requests` | `rapidocr`, `pip-audit`, `twine` | `2.34.2` | `2026-05-14` | `>=3.10` (`3.10–3.15`) | `Apache-2.0` | `0` advisories | Pulled by `rapidocr`/`pip-audit` | — | `2026-11-30` |
| `certifi` | `requests` | `2026.11.20` | `2026-11-20` | `>=3.7` (`3.7–3.15`) | `MPL-2.0` | `0` advisories | CA bundle for `requests` | — | `2026-11-30` |
| `charset-normalizer` | `requests` | `3.5.3` | `2026-11-23` | `>=3.7` (`3.7–3.15`) | `MIT` | `0` advisories | Pulled by `requests` | — | `2026-11-30` |
| `idna` | `requests` | `3.20` | `2026-09-17` | `>=3.9` (`3.9–3.15`) | `BSD-3-Clause` | `0` advisories | Pulled by `requests` | — | `2026-11-30` |
| `urllib3` | `requests`, `twine` | `2.8.0` | `2026-09-15` | `>=3.10` (`3.10–3.15`) | `MIT` | `0` advisories | Pulled by `requests` | — | `2026-11-30` |
| `flatbuffers` | `onnxruntime` | `25.12.19` | `2025-12-19` | `any` | `Apache-2.0` | `0` advisories | Pulled by `onnxruntime` | — | `2026-11-30` |
| `protobuf` | `onnxruntime` | `7.36.2` | `2026-09-17` | `>=3.10` (`3.10–3.14`) | `BSD-3-Clause` | `0` advisories | Pulled by `onnxruntime` | — | `2026-11-30` |
| `CacheControl` | `pip-audit` (CI) | `0.15.0` | `2026-11-16` | `>=3.10` (`3.10–3.14`) | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `cyclonedx-python-lib` | `pip-audit` (CI) | `11.13.0` | `2026-11-26` | `<4,>=3.9` (`3.9–3.15`) | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `pip-api` | `pip-audit` (CI) | `0.0.35` | `2026-09-08` | `>=3.9` (`3.9–3.15`) | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `pip-requirements-parser` | `pip-audit` (CI) | `32.0.1` | `2022-12-21` | `>=3.6` | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `rich` | `pip-audit` (CI), `twine` | `15.0.0` | `2026-04-12` | `>=3.9` (`3.9–3.14`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `tomli` | `pip-audit` (CI) | `2.5.0` | `2026-10-07` | `>=3.8` | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `tomli-w` | `pip-audit` (CI) | `1.2.0` | `2025-01-15` | `>=3.9` | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `platformdirs` | `pip-audit` (CI) | `4.14.9` | `2026-11-27` | `>=3.11` (`3.11–3.15`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `boolean.py` | `pip-audit` -> `license-expression` | `5.0` | `2025-04-03` | `any` | `BSD-2-Clause` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `license-expression` | `pip-audit` -> `cyclonedx-python-lib` | `30.4.4` | `2025-07-22` | `>=3.9` | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `packageurl-python` | `pip-audit` -> `cyclonedx-python-lib` | `0.17.6` | `2025-11-24` | `>=3.8` (`3.8–3.13`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `py-serializable` | `pip-audit` -> `cyclonedx-python-lib` | `2.2.0` | `2026-11-06` | `<4,>=3.8` (`3.8–3.15`) | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `sortedcontainers` | `pip-audit` -> `cyclonedx-python-lib` | `2.4.0` | `2021-05-16` | `any` | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `defusedxml` | `pip-audit` -> `py-serializable` | `0.7.1` | `2021-03-08` | `>=2.7` | `PSF-2.0` (`PSFL`) | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `msgpack` | `pip-audit` -> `CacheControl` | `1.2.4` | `2026-10-26` | `>=3.10` | `Apache-2.0` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `filelock` | `pip-audit` -> `CacheControl` | `4.3.2` | `2026-11-27` | `>=3.11` (`3.11–3.15`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `pyparsing` | `pip-audit` -> `pip-requirements-parser` | `3.3.3` | `2026-09-20` | `>=3.9` (`3.9–3.15`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `markdown-it-py` | `pip-audit` -> `rich` | `4.3.0` | `2026-11-10` | `>=3.10` (`3.10–3.14`) | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |
| `mdurl` | `pip-audit` -> `markdown-it-py` | `0.1.2` | `2022-08-14` | `>=3.7` | `MIT` | `0` advisories | Pulled by `pip-audit` | — | `2026-11-30` |

---

## 4. External Binaries, OCR Models, `tessdata`, & Bundled Fonts

| Asset / Binary | Scope | Version / Source | Last Release Date | Supported Platforms | License SPDX | Advisories / Notes | Why Chosen | Alternatives Considered | Verification Date |
|---|---|---|---|---|---|---|---|---|---|
| `Tesseract` binary | Optional external (`--engine tesseract` CLI fallback) | `5.5.5` (`tesseract-ocr/tesseract`) | `2026-11-26` | Windows, Linux, macOS | `Apache-2.0` | Active upstream; invoked directly via `subprocess` (`tsv`), no `pytesseract` required | Direct CLI fallback when `tesseract` is on `PATH` | Bundled via `tesserocr` wheels (`[ocr]`) | `2026-11-30` |
| `tessdata` (`*.traineddata`) | Required for `tesserocr` (`[ocr]`) / `tesseract` | `tesseract-ocr/tessdata_fast` | Continuous | Cross-platform | `Apache-2.0` | Not bundled in `tesserocr` wheels; supply locally (`TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX`) or request user consent before download | Language models for Tesseract | RapidOCR bundled ONNX models | `2026-11-30` |
| RapidOCR ONNX models | Bundled only if optional `rapidocr` is installed separately | `rapidocr 3.10.0` | `2026-10-08` | Cross-platform | `Apache-2.0` (PaddleOCR PP-OCR models, `MODEL_LICENSES.md`) | Unsupported on Python `3.15` (`onnxruntime` / `pyclipper` lack `cp315` wheels) | Historical / optional user-installed fallback (`--engine rapidocr`) | `tesserocr` (`[ocr]`) + local `tessdata` | `2026-11-30` |
| `Hunspell` CLI | Optional external (`tlate qa`) | System `hunspell` | — | Windows, Linux, macOS | `MPL-1.1 / GPL-2.0 / LGPL-2.1` (CLI subprocess only; never linked/vendored) | Skipped automatically when absent | Optional spellcheck without Python C-extension build issues | `spylls` (`2022-01-23`, stale), `hunspell` PyPI (`2018-08-06`, LGPLv3), `cyhunspell` (`2021-02-16`) | `2026-11-30` |
| MuPDF Base-14 & Story fonts | Bundled inside optional `pymupdf` (`[pdf]`) | `pymupdf` (`Nimbus`, `Droid Sans Fallback`, `Noto Naskh Arabic`, `Noto Serif Hebrew/Thai`, `Charis SIL`) | `2026-11-25` | Cross-platform | URW `AGPL-3.0` (`Nimbus`), `Apache-2.0` (`Droid`), `SIL OFL-1.1` (`Noto`, `Charis SIL`) | Only present if user installs optional `[pdf]` | Covers Latin, CJK, RTL, Thai, Cyrillic without extra downloads | Optional `pymupdf-fonts` (`SIL OFL-1.1`) | `2026-11-30` |

---

## 5. Live Candidate Evaluations

### A. OCR Candidates Across Python `3.12–3.15` (Windows & Linux)

| Candidate | Latest Version & Release | C1: Py `3.12–3.15` + Win/Linux Wheels | C2: Active (<=12 mo) | C3: OSV Advisories | C4: License (SPDX + Repo) | C5: Footprint | C6: Specifiers | Outcome |
|---|---|---|---|---|---|---|---|---|
| `rapidocr` + `onnxruntime` | `3.10.0` (`2026-10-08`) + `1.32.0` (`2026-11-13`) | **FAIL** (`rapidocr` cls `<=3.13`; `onnxruntime` & `pyclipper 1.4.0` lack `cp315` Win/Linux wheels) | PASS | PASS (`0`) | PASS (`Apache-2.0` + `MIT`; note `omegaconf`/`colorama` omit PyPI `license` header, have OSI BSD cls) | Moderate (`numpy`, `opencv`, `shapely`, `pyclipper`, `omegaconf`) | **FAIL** (uses `< '3.14'` marker) | **Blocked on Python `3.15`** (plus `engines.py:94` `raw.boxes` numpy bug on `3.10.0`) |
| `rapidocr` + `openvino` | `3.10.0` + `2026.4.1` (`2026-10-01`) | **FAIL** (`openvino` & `pyclipper` lack `cp315` Win/Linux wheels) | PASS | PASS (`0`) | PASS (`Apache-2.0`) | Heavy | — | **Blocked on Python `3.15`** |
| `rapidocr` + `torch` | `3.10.0` + `2.15.0` (`2026-10-28`) | **FAIL** (`pyclipper` lacks `cp315` wheel; `rapidocr` cls `<=3.13`) | PASS | PASS (`0`) | PASS (`Apache-2.0`) | **FAIL** (hundreds of MB / GB `torch`) | — | **FAIL** |
| `pytesseract` | `0.3.13` (`2024-08-16`) | **FAIL** (classifiers only `3.8–3.12`) | **FAIL** (release `2024-08-16`, last commit `2025-02-17`) | PASS (`0`) | PASS (`Apache-2.0`) | Tiny (`Pillow`, `packaging`) + external `tesseract` binary | — | **FAIL** |
| `tesserocr` | `2.13.0` (`2026-11-12`) | **PASS** (`3.10–3.15` cls; `cp312–cp315` Win/Linux wheels bundling `libtesseract 5.5.4`) | **PASS** (`2026-11-12` release & commits) | **PASS** (`0` OSV on PyPI pkg) | **PASS** (`MIT` + `sirfz/tesserocr/LICENSE`) | **PASS** (`0` Python deps; ~23 MB wheel) | **PASS** | **ADOPTED for `[ocr]`** (`TesserocrEngine`; requires local `tessdata` or user-consented `tessdata_fast` download) |
| `easyocr` | `1.7.2` (`2024-09-24`) | **FAIL** (no classifiers) | **FAIL** (>26 mo) | PASS (`0`) | `Apache-2.0` | **FAIL** (`torch` + `torchvision`) | — | **FAIL** |
| `python-doctr` | `1.2.0` (`2026-11-24`) | **FAIL** (classifiers `3.11–3.14` only) | PASS | PASS (`0`) | `Apache-2.0` | **FAIL** (heavy DL stack) | — | **FAIL** |
| `surya-ocr` | `0.24.0` (`2026-11-13`) | **FAIL** (no Python classifiers) | PASS | PASS (`0`) | `Apache-2.0` | **FAIL** (`torch` + `transformers`) | — | **FAIL** |
| `paddleocr` | `3.7.0` (`2026-06-11`) | **FAIL** (classifiers `<=3.13`) | PASS | PASS (`0`) | `Apache-2.0` | **FAIL** (`paddlepaddle`) | — | **FAIL** |
| `rapidocr-onnxruntime` | `1.4.4` (`2025-01-17`) | **FAIL** (`requires_python <3.13`) | **FAIL** (>22 mo) | PASS (`0`) | `Apache-2.0` | Moderate | — | **FAIL** |
| `ocrmac` | `1.0.1` (`2026-01-08`) | **FAIL** (macOS-only; cls `<=3.12`) | PASS | PASS (`0`) | `MIT` | Light | — | **FAIL** |

### B. PDF Library Comparison (`pymupdf` vs Permissive Alternatives)

| Library | Version & Release | Py `3.12–3.15` (Win/Linux) | License | OSV | Capability & Architectural Decision |
|---|---|---|---|---|---|
| `pymupdf` | `2.2` (`2026-11-25`) / `1.28.2` (`2026-08-06`) | `2.2` pulls `onnxruntime` (backtracks to `1.28.2` on `3.15`); `1.28.2` has `cp310-abi3` Win/Linux wheels & `0` deps | **AGPL-3.0 / Artifex commercial** (`2.2` companions `pymupdf-layout` & `pymupdf4llm` omit wheel license metadata) | `0` | Only library offering non-destructive redaction (`fill=None`), MuPDF Story HTML/CSS adaptive reflow, and font subsetting; kept **strictly optional** (`[pdf]`) behind `PdfEngine` |
| `pypdfium2` | `5.15.2` (`2026-11-09`) | PASS (`py3-none` platform wheels Win/Linux, `0` deps) | `BSD-3-Clause` / `Apache-2.0` | `0` | Already used by `[ocr]`, `[ocr-tesseract]`, and `tlate.pdf.metrics` (`150` DPI pixel-diff) without PyMuPDF; lacks Story HTML/CSS reflow & content-stream redaction |
| `pikepdf` | `10.18.3` (`2026-11-26`) | PASS (`cp312–cp315` Win/Linux wheels) | `MPL-2.0` | `0` | QPDF object/content-stream manipulation; lacks built-in HTML/CSS reflow, Story layout, and font subsetting |
| `reportlab` | `5.1.2` (`2026-11-25`) | PASS (`py3-none-any`, `3.10–3.15`) | `BSD` | `0` | Creation-only PDF library; cannot inspect, redact, or adaptively rewrite existing PDF pages |
| `fonttools` | `4.69.1` (`2026-11-25`) | PASS (`cp312–cp315` Win/Linux + `py3-none-any`) | `MIT` | `0` | Font inspection/subsetting utility only; not a PDF parser/renderer |
| `pypdf` | `7.2.0` (`2026-11-26`) | PASS (`py3-none-any`, `3.10–3.15`) | `BSD-3-Clause` | `0` | Pure-Python PDF merging/splitting/object traversal; lacks layout extraction, redaction, and adaptive box reflow |
