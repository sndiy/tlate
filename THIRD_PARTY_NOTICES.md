# THIRD_PARTY_NOTICES.md — Third-Party Dependency Notices

The core `tlate` package has **no mandatory third-party dependencies** (Python 3.12+ standard library
only). No third-party libraries are vendored in this repository.

The tables below document all optional dependencies (*extras*), development dependencies (`[dev]`),
optional external binaries/`tessdata`, and build/audit tooling declared in
[pyproject.toml](pyproject.toml) and audited in [docs/dependencies.md](docs/dependencies.md).

## Optional Dependencies (Runtime Extras)

| Package | Extra | Purpose | License | Source |
|---|---|---|---|---|
| `lxml` | `[office]`, `[all]`, `[dev]` | Direct XML manipulation for DOCX, PPTX, XLSX (`resolve_entities=False`) | BSD-3-Clause | https://lxml.de/ |
| `PyYAML` | `[yaml]`, `[all]`, `[dev]` | YAML node parsing (`safe_load`) for in-place edits | MIT | https://pyyaml.org/ |
| `Pillow` | `[compare]`, `[ocr]`, `[all]`, `[dev]` | Side-by-side PNG comparison images, OCR image preprocessing, bbox overlays, and flagged crops | MIT-CMU (HPND) | https://python-pillow.org/ |
| `pypdfium2` | `[ocr]`, `[dev]` | Permissive PDF page rasterization, text-layer inspection, and pixel-diff evaluation (without PyMuPDF) | BSD-3-Clause / Apache-2.0 (PDFium: BSD-3-Clause / Apache-2.0) | https://github.com/pypdfium2-team/pypdfium2 |
| `tesserocr` | `[ocr]` | Local deterministic Tesseract C++ API wrapper (`PyTessBaseAPI`); prebuilt Win/Linux wheels bundle `libtesseract` (`Apache-2.0`) + `leptonica` (`BSD`-like); requires local `tessdata` (`*.traineddata`, `Apache-2.0`) | MIT | https://github.com/sirfz/tesserocr |
| `pymupdf` | `[pdf]`, `[all]` | Strictly optional PDF backend (extraction, redaction, Story rewriting, rendering; `pymupdf 2.x` on Python `3.12–3.14` also pulls `pymupdf-layout` & `pymupdf4llm` companions plus `networkx` `BSD-3-Clause`, `numpy` `BSD-3-Clause`, `onnxruntime` `MIT`, `pyyaml` `MIT`, `psutil` `BSD-3-Clause`, `tabulate` `MIT`; on Python `3.15`, `1.28.2` resolves with `0` transitive deps) | **GNU AGPL-3.0 or Artifex commercial license** | https://pymupdf.readthedocs.io/ |

### PyMuPDF (`[pdf]`) Special License Notice
**PyMuPDF** (MuPDF) is dual-licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**
or an **Artifex Software commercial license** (https://artifex.com/licensing). PyMuPDF is strictly
**optional**, **never vendored**, and only used when the user installs the `[pdf]` extra. Users who
install, distribute, or run `tlate[pdf]` (including as a network service) are solely responsible for
complying with the AGPL-3.0 terms or obtaining an Artifex commercial license. This notice is not
legal advice.

## Optional External Binaries, OCR Models, & `tessdata`

| Asset / Binary | Scope | Purpose | License | Source |
|---|---|---|---|---|
| `tessdata` (`*.traineddata`) | Required at runtime for `tesserocr` (`[ocr]`) / `tesseract` | Language training data supplied locally via `TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX` (or downloaded only with explicit user consent) | Apache-2.0 | https://github.com/tesseract-ocr/tessdata_fast |
| `Tesseract` CLI binary | Optional external (`--engine tesseract`) | Direct CLI fallback invoked via `subprocess` (`tsv`), no `pytesseract` required | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| `RapidOCR` ONNX models | Optional user-installed fallback (`--engine rapidocr`, not declared in `pyproject.toml`) | PaddleOCR PP-OCR models bundled inside `rapidocr` if installed separately by the user | Apache-2.0 | https://github.com/RapidAI/RapidOCR |
| `Hunspell` CLI | Optional external (`tlate qa`) | System `hunspell` subprocess spellcheck when installed on `PATH`; never linked or vendored | MPL-1.1 / GPL-2.0 / LGPL-2.1 (CLI subprocess only) | https://hunspell.github.io/ |

## PDF Library Evaluation Summary

| Library | License | Scope / Capability in `tlate` | Architectural Decision |
|---|---|---|---|
| `pymupdf` | **GNU AGPL-3.0 or Artifex commercial license** | Full block/style extraction, safe non-image/non-vector redaction (`fill=None`), MuPDF Story HTML/CSS layout fitting, bookmark updates, font subsetting | Kept strictly **optional** (`[pdf]` extra only, never vendored) behind `PdfEngine` |
| `pypdfium2` | BSD-3-Clause / Apache-2.0 | PDFium page rasterization and text-layer inspection | Powers `[ocr]` and `150` DPI pixel-diff evaluation in `tlate.pdf.metrics` without requiring PyMuPDF |
| `pikepdf` | MPL-2.0 | Low-level PDF object/content-stream manipulation (QPDF) | Not used as primary rewrite backend (no built-in HTML/CSS reflow, font subsetting, or Story layout engine) |
| `reportlab` | BSD | Programmatic PDF generation from scratch | Creation-only library; cannot inspect, redact, or adaptively rewrite existing PDF pages |
| `fonttools` | MIT | Font table parsing and subsetting | Font utility only; not a PDF parser, redactor, or layout renderer |
| `pypdf` | BSD-3-Clause | Pure-Python PDF merging, splitting, and object traversal | Object-level utility only; lacks layout extraction, redaction, and adaptive box reflow |

## PDF Font Licenses

When `[pdf]` (`PyMuPDF` / MuPDF Story) rewrites translated text, embedded fonts come from MuPDF's
bundled font set or the optional `pymupdf-fonts` extra (see [src/tlate/pdf/fonts.py](src/tlate/pdf/fonts.py)):

| Font / Package | Source | License | Target Script Coverage |
|---|---|---|---|
| `Nimbus Sans` (`helv`), `Nimbus Roman` (`tiro`), `Nimbus Mono` (`cour`) | MuPDF bundled Base-14 | **URW / GNU AGPL-3.0** (bundled in MuPDF) | Latin scripts (`en`, `id`, European languages) |
| `Droid Sans Fallback` (`cjk` / `japan`) | MuPDF bundled CJK | **Apache-2.0** (bundled in MuPDF) | CJK (`ja`, `zh`, `ko`) |
| `Noto Naskh Arabic`, `Noto Serif Hebrew`, `Noto Serif Thai` | MuPDF Story bundled fonts | **SIL OFL-1.1** (bundled in MuPDF Story) | Arabic/Persian/Urdu (`ar`, `fa`, `ur`), Hebrew (`he`), Thai (`th`) |
| `Charis SIL` | MuPDF Story bundled font | **SIL OFL-1.1** (bundled in MuPDF Story) | Cyrillic & extended Latin (`ru`, `uk`, `bg`, `sr`, `be`) |
| `pymupdf-fonts` *(optional extra)* | External optional package | **SIL OFL-1.1** | Additional Noto/CJK/international glyphs if installed separately by the user |

## Development, Build & Security Audit Dependencies (`[dev]` & CI)

OOXML test and evaluation fixtures are generated directly with Python stdlib `zipfile` +
`xml.etree.ElementTree` ([tests/ooxml_fixtures.py](tests/ooxml_fixtures.py)), with zero dependency
on `python-docx`, `python-pptx`, or `openpyxl`.

| Package | Purpose | License | Source |
|---|---|---|---|
| `pytest` | Running the test suite (pulls `iniconfig` MIT, `pluggy` MIT, `packaging` Apache-2.0/BSD-2-Clause, `Pygments` BSD-2-Clause, `colorama` BSD-3-Clause) | MIT | https://docs.pytest.org/ |
| `ruff` | Python linting and formatting checks | MIT | https://docs.astral.sh/ruff/ |
| `lxml` | Testing OOXML handlers (`[office]` / `[dev]`) | BSD-3-Clause | https://lxml.de/ |
| `PyYAML` | Testing YAML handler and CI YAML checks (`[yaml]` / `[dev]`) | MIT | https://pyyaml.org/ |
| `Pillow` | Testing compare/OCR image helpers (`[compare]` / `[dev]`) | MIT-CMU (HPND) | https://python-pillow.org/ |
| `pypdfium2` | Creating and testing PDF/OCR fixtures in tests | BSD-3-Clause / Apache-2.0 | https://github.com/pypdfium2-team/pypdfium2 |
| `setuptools` | PEP 517 build backend (`[build-system]`) | MIT | https://setuptools.pypa.io/ |
| `build` *(release build)* | Building sdist and wheel artifacts (pulls `pyproject_hooks` MIT) | MIT | https://build.pypa.io/ |
| `twine` *(release check)* | Validating distribution metadata (`twine check dist/*`; pulls `readme-renderer` Apache-2.0, `docutils` Public Domain / BSD-2-Clause / optional GPL scripts, `keyring` MIT, `nh3` MIT, `rfc3986` Apache-2.0, `requests-toolbelt` Apache-2.0, `id` Apache-2.0) | Apache-2.0 | https://twine.readthedocs.io/ |
| `pip-audit` *(CI/release audit)* | Auditing installed packages against PyPI/OSV advisories (pulls `CacheControl`, `cyclonedx-python-lib`, `pip-api`, `pip-requirements-parser`, `rich`, `tomli`, `tomli-w`, `platformdirs`, `requests`, etc.) | Apache-2.0 | https://github.com/pypa/pip-audit |

## External Reference Note

- `Overdue-Lin/pdf-translate-skill` was reviewed solely as a workflow-idea reference (hybrid
  planning); that repository lacked a `LICENSE` file, so **zero code and zero assets** were copied
  from it.
