# tlate (`0.1.1`)

[![PyPI](https://img.shields.io/pypi/v/tlate)](https://pypi.org/project/tlate/)
[![Python](https://img.shields.io/pypi/pyversions/tlate)](https://pypi.org/project/tlate/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/sndiy/tlate/blob/main/LICENSE)
[![CI](https://github.com/sndiy/tlate/actions/workflows/ci.yml/badge.svg)](https://github.com/sndiy/tlate/actions/workflows/ci.yml)

**Deterministic extract, OCR, apply, and QA plumbing so AI coding agents translate documents across any language pair without ever overwriting source files.**

`tlate` pairs an `agentskills.io`-compliant Agent Skill ([skills/tlate/SKILL.md](https://github.com/sndiy/tlate/blob/main/skills/tlate/SKILL.md)) and single-source agent ruleset ([AGENTS.md](https://github.com/sndiy/tlate/blob/main/AGENTS.md)) with a zero-dependency Python CLI (`tlate`), so AI agents (Codex, Claude Code, Cursor, Antigravity, GitHub Copilot) focus solely on translating text while deterministic code handles parsing, layout, and QA. `tlate` performs **no LLM API calls** inside the CLI; translation quality depends on your AI agent's model and human review.

[Quick Start](#quick-start) · [Supported Formats](#supported-formats) · [How It Works](#how-it-works) · [Honest Limitations](#honest-limitations) · [Documentation](#documentation)

---

## Why `tlate`?

| Problem when AI agents translate files directly | How `tlate` solves it |
|---|---|
| Agents write fragile one-off parsing scripts every session, wasting tokens and breaking formatting. | **The model only translates segment text**; the deterministic `tlate` CLI handles inspection, extraction, OCR, token protection, rewriting, visual diffing, and QA. |
| Source files or prior outputs get overwritten accidentally. | Every write uses exclusive creation (`open(..., "xb")`) in a fresh `tlate-output/<stem>_<LANG>_<timestamp>/` folder with SHA-256 verification (`tlate verify`). |
| Placeholders (`{name}`, `%1$s`), URLs, code spans, or Excel formulas break. | Protected tokens (`⟦P1⟧`, `⟦S1⟧…⟦/S1⟧`) are masked before translation and strictly validated before any output file is written. |
| Encrypted or DRM-protected files are mishandled. | Password-protected PDFs, OLE/RMS Office files, encrypted ZIPs, and DRM EPUBs are refused upfront (exit `4`, even without extras); signed and edit-restricted inputs require explicit flags (`--allow-signed`, `--allow-edit-restricted`). `tlate` contains zero decryption or DRM-removal code. |
| Scanned PDFs fail text extraction or force copyleft PDF dependencies everywhere. | `tlate ocr` uses permissive `pypdfium2` + pluggable `OcrEngine` (`[ocr]` via `tesserocr` or system `tesseract` CLI) for per-page `text_layer` / `ocr` / `mixed` routing; PyMuPDF (`[pdf]`) remains strictly optional. |

---

## Quick Start

### 1. Install

```bash
# Core CLI (Python >= 3.12; zero mandatory third-party dependencies)
pip install tlate

# Optional extras as needed:
pip install "tlate[office,yaml,compare]"   # DOCX/PPTX/XLSX (lxml), YAML, PNG visual comparison
pip install "tlate[ocr]"                   # Hybrid OCR (pypdfium2 + Pillow + tesserocr>=2.13.0 MIT + local tessdata Apache-2.0)
pip install "tlate[pdf]"                   # Optional PyMuPDF PDF rewrite backend (AGPL-3.0 / Artifex commercial)
```

See [Getting Started](https://github.com/sndiy/tlate/blob/main/docs/getting-started.md) for local editable installs and `tessdata` setup.

### 2. Use with an AI Agent (Recommended)

```bash
tlate setup ./my-translations
```

Place your files in `./my-translations/documents/`, open `./my-translations` in your AI coding agent (with `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursor/rules/tlate.mdc`, or `.github/copilot-instructions.md`), and prompt:

> Translate `documents/guide.docx` from English to Japanese (`--from en --to ja`) using the `tlate` skill and `AGENTS.md`. Stop after the glossary and after the pilot for my approval.

### 3. Manual CLI Workflow

`--to` is required (no default target language); `--from` defaults to `auto`:

```bash
tlate init documents/guide.md --from en --to ja
tlate inspect documents/guide.md --to ja --json tlate-output/guide_JA_<timestamp>/reports/inventory.json
tlate extract documents/guide.md --result tlate-output/guide_JA_<timestamp>
# Or for scanned / mixed PDFs:
tlate ocr documents/scan.pdf --result tlate-output/scan_ID_<timestamp> --overlays

tlate batch tlate-output/guide_JA_<timestamp>/work/segments.jsonl --max-tokens 1500
# After writing translations to work/translations/*.jsonl:
tlate apply --result tlate-output/guide_JA_<timestamp>
tlate qa documents/guide.md tlate-output/guide_JA_<timestamp>/output/guide_JA.md --from en --to ja --review-csv tlate-output/guide_JA_<timestamp>/reports/review_sheet.csv
tlate verify tlate-output/guide_JA_<timestamp>
```

---

## Key Capabilities

- **Any language pair (`--from auto`, required `--to`):** Ships `24` built-in packs under `languages/` (verified by `tlate lang check`) plus generic BCP-47 fallback (`sv-SE`, `ks-Arab`). Both `draft` packs and `generic` fallback emit a stderr warning and list `unchecked_rules` (stopwords, locale typography/quotation/spacing, spellcheck, pair-specific expansion overrides, and style-guide rules) in QA reports. See [Adding a Language Pack](https://github.com/sndiy/tlate/blob/main/docs/adding-a-language.md).
- **Format-aware language metadata:** Updates DOCX (`w:lang`, `w:bidi` for RTL), PPTX (`lang`), HTML/EPUB (`lang`, `dir="rtl"`, `<dc:language>`), PO (`Language`, CLDR `Plural-Forms`), and ARB (`@@locale`).
- **Adaptive QA & human review sheet:** Pair-specific expansion bounds (including compact CJK ratios), language-aware subtitle limits (`12 CPS / 18 chars` CJK vs. `17 CPS / 42 chars` Latin/other), stopword/leftover checks, RTL script validation, and `--review-csv` / `tlate review-sheet` (100% of flagged segments + stratified unflagged sample).
- **Permissive hybrid OCR (`tlate ocr`):** Per-page `text_layer` / `ocr` / `mixed` classification via `pypdfium2` + `Pillow` + `tesserocr>=2.13.0` (requiring local `tessdata`) or system `tesseract` CLI, IoU/coverage deduplication, `low_ocr_confidence` flags, color-coded `--overlays`, flagged-only `--export-crops` (`150` DPI, `<= 512 px`), and white-fill redaction (`ocr_overlay_replacement`).
- **Adaptive PDF layout & bookmarks:** Adapts font size, line-height, wrapping, and collision-free box expansion per role within measured metrics while preserving page count by default (`--allow-extra-pages` is opt-in for trailing overflow). See [PDF Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/pdf.md) and [PDF Layout Metrics](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md).
- **Streaming, safety guards & token efficiency:** Resumable JSONL extraction/OCR (`--resume`), zip-bomb/path-traversal/pixel/size/page/segment guards (`--max-file-mb`, `--max-pages`, `--max-segments`, exit `4`), strict `--budget-tokens` refusal without trimming (exit `7`), `skip_rules`, exact dedup + TM, relevant-only `--glossary` batch injection, `stable-prefix.md`, `--wire-format compact` / `--fuzzy-tm`, `tlate pilot`, image `alt_text`, and duplicate-consistency QA. See [Efficiency & Benchmarks](https://github.com/sndiy/tlate/blob/main/docs/efficiency.md).
- **Explicit consent & checkpoints:** [skills/tlate/SKILL.md](https://github.com/sndiy/tlate/blob/main/skills/tlate/SKILL.md) requires user approval after glossary and pilot, and explicit consent before network access, model/package downloads, sensitive data leaving the local machine, `signed`/`edit_restricted` processing, writes outside `<result>`, or Git operations.

### Visual PDF Comparison (`tlate compare`)

Actual `tlate compare` output on a synthetic PDF fixture (preserving colored callout boxes, raster images, `{app_name}` placeholders, and URLs):

![Side-by-side comparison of source PDF and translated PDF](https://raw.githubusercontent.com/sndiy/tlate/main/docs/demo/pdf-compare.png)

---

## Supported Formats

| Format | Extensions | Status | Optional Extra | Notes & Docs |
|---|---|---|---|---|
| Markdown & plain text | `.md`, `.markdown`, `.txt` | **beta** | *(core, stdlib)* | Preserves fences, tables, BOM/CRLF ([markdown-text.md](https://github.com/sndiy/tlate/blob/main/docs/formats/markdown-text.md)) |
| Subtitles | `.srt`, `.vtt` | **beta** | *(core, stdlib)* | Keeps cues/timestamps; language-aware line/CPS QA ([subtitles.md](https://github.com/sndiy/tlate/blob/main/docs/formats/subtitles.md)) |
| i18n localization | `.json`, `.arb`, `.po`, `.pot`, Android `strings.xml` | **beta** | *(core, stdlib)* | Protects ICU plurals, escapes, CLDR `Plural-Forms` ([i18n.md](https://github.com/sndiy/tlate/blob/main/docs/formats/i18n.md)) |
| YAML | `.yaml`, `.yml` | **beta** | `[yaml]` (`PyYAML`) | In-place value edits, comments preserved ([i18n.md](https://github.com/sndiy/tlate/blob/main/docs/formats/i18n.md)) |
| Office OOXML | `.docx`, `.pptx`, `.xlsx` | **beta** | `[office]` (`lxml`) | Direct XML; formulas preserved & OLE-encrypted refused ([office.md](https://github.com/sndiy/tlate/blob/main/docs/formats/office.md)) |
| Web & e-book | `.html`, `.htm`, `.xhtml`, `.epub` | **beta** | *(core, stdlib)* | Refuses DRM; stores `mimetype` uncompressed; sets `dir="rtl"` ([html-epub.md](https://github.com/sndiy/tlate/blob/main/docs/formats/html-epub.md)) |
| PDF (text layer) | `.pdf` | **beta** | `[pdf]` (`PyMuPDF`) | Adaptive role-harmonized layout, bookmarks, risky-layout flags ([pdf.md](https://github.com/sndiy/tlate/blob/main/docs/formats/pdf.md), [layout-metrics.md](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md)) |
| PDF (scanned / mixed) | `.pdf` | **beta** | `[ocr]` + `[pdf]` | `tlate ocr` via `pypdfium2` + pluggable `OcrEngine` ([ocr.md](https://github.com/sndiy/tlate/blob/main/docs/formats/ocr.md)) |
| Planned formats | `.doc`, `.ppt`, `.xls`, `.odt`, `.idml`, `.ass`, `.strings` | **planned** | — | Not yet supported |

---

## How It Works

```text
Source file (read-only, SHA-256)
  │
  ▼  tlate init / inspect
Inventory + protection checks (refuses encrypted/DRM, flags risky layouts)
  │
  ▼  tlate extract  OR  tlate ocr
work/segments.jsonl (masked with ⟦Pn⟧ / ⟦Sn⟧ tokens) + work/tm.jsonl
  │
  ▼  tlate batch  -->  AI Agent translates text only  -->  work/translations/*.jsonl
  │
  ▼  tlate apply (exclusive write xb)
output/<stem>_<LANG>.<ext>
  │
  ▼  tlate qa / compare / verify
reports/QA_report.md + review_sheet.csv + SHA-256 verification
```

See [Architecture](https://github.com/sndiy/tlate/blob/main/docs/architecture.md) for the `tlate/segments@1` schema, `PdfEngine` / `OcrEngine` abstractions, and CLI exit codes (`0`–`7`).

---

## Honest Limitations

- **Does not guarantee error-free translations.** `tlate qa` is heuristic; manual visual inspection and back-translation sampling remain essential.
- **Scanned/mixed PDF OCR fidelity is lower:** Original raster fonts, textured/colored backgrounds behind OCR boxes (replaced by solid white `(1, 1, 1)` fill during `apply`), kerning, skewed/handwritten text, and complex multi-column tables are not preserved verbatim ([ocr.md](https://github.com/sndiy/tlate/blob/main/docs/formats/ocr.md)).
- **Raster image text (non-OCR flows), OOXML chart titles, and SmartArt:** Not edited automatically.
- **Dense PDF overflow & risky layouts:** Overflowing boxes after adaptive fit are rendered unclipped (never truncated) and flagged (`overflow_after_adaptive_fit`), while `inspect` flags `multi_column`, `text_over_image`, `rotated_or_vertical_text`, `form_fields`, and `fixed_table_cells`. Arabic (`ar`) PDF text extraction emits ToUnicode CMap ligature artifacts (`LIMITED_FOR_PDF`; see [layout-metrics.md](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md)).
- **RTL visual verification:** `tlate` sets `dir="rtl"` / `w:bidi` and checks RTL script presence, but mixed bidirectional punctuation and number ordering require manual visual review.
- **No built-in LLM API client:** `tlate` intentionally has no CLI `translate` command calling remote LLM APIs; translation quality depends on your agent's chosen model and human review.
- **Approximate token estimates & unmeasured provider caching:** `cost_preview` and `--budget-tokens` use a `~4 chars/token` Latin heuristic rather than provider tokenizers, and prompt-cache hit rates on `stable-prefix.md` or multimodal image token costs vary by provider ([efficiency.md](https://github.com/sndiy/tlate/blob/main/docs/efficiency.md)).
- **Protected files & legal disclaimers:** `tlate` never decrypts password-protected files, never removes DRM, refuses `apply` on edit-restricted PDFs (to avoid stripping `/Encrypt`), and never produces certified/sworn legal translations ([protected-files.md](https://github.com/sndiy/tlate/blob/main/docs/protected-files.md)).

---

## License & PyMuPDF Notice

- This repository is licensed under the **MIT License** ([LICENSE](https://github.com/sndiy/tlate/blob/main/LICENSE)), and the core `tlate` package has **zero mandatory third-party dependencies**.
- The default PDF rewriting backend uses **PyMuPDF** as an **optional** extra (`[pdf]`), **never vendored** in this repository. PyMuPDF is dual-licensed under **GNU AGPL-3.0** or an **Artifex commercial license**. Users who install, distribute, or run `[pdf]` (including as a network service) are solely responsible for complying with PyMuPDF's license terms. See [THIRD_PARTY_NOTICES.md](https://github.com/sndiy/tlate/blob/main/THIRD_PARTY_NOTICES.md) and [Security, Privacy & Licensing](https://github.com/sndiy/tlate/blob/main/docs/security-and-copyright.md).

---

## Documentation

| Area | Guides |
|---|---|
| **Setup & Usage** | [Getting Started](https://github.com/sndiy/tlate/blob/main/docs/getting-started.md) · [Glossary Guide](https://github.com/sndiy/tlate/blob/main/docs/glossary-howto.md) · [QA Guide](https://github.com/sndiy/tlate/blob/main/docs/qa.md) · [Troubleshooting](https://github.com/sndiy/tlate/blob/main/docs/troubleshooting.md) |
| **Languages** | [Adding a Language Pack](https://github.com/sndiy/tlate/blob/main/docs/adding-a-language.md) · [Indonesian Style Guide](https://github.com/sndiy/tlate/blob/main/languages/id/style-guide.md) |
| **Architecture & Evals** | [Architecture](https://github.com/sndiy/tlate/blob/main/docs/architecture.md) · [Evaluations (33/33)](https://github.com/sndiy/tlate/blob/main/docs/evals.md) · [PDF Layout Metrics](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md) · [Efficiency & Benchmarks](https://github.com/sndiy/tlate/blob/main/docs/efficiency.md) · [Known Issues](https://github.com/sndiy/tlate/blob/main/docs/known-issues.md) |
| **Security & Governance** | [Security, Privacy & Licensing](https://github.com/sndiy/tlate/blob/main/docs/security-and-copyright.md) · [Protected Files](https://github.com/sndiy/tlate/blob/main/docs/protected-files.md) · [Password Mode Design](https://github.com/sndiy/tlate/blob/main/docs/design-password-mode.md) · [Python Support](https://github.com/sndiy/tlate/blob/main/docs/python-support.md) · [Dependencies Audit](https://github.com/sndiy/tlate/blob/main/docs/dependencies.md) · [Claims Map](https://github.com/sndiy/tlate/blob/main/docs/claims.md) · [Credits](https://github.com/sndiy/tlate/blob/main/docs/credits.md) |
| **Community & Releases** | [Contributing](https://github.com/sndiy/tlate/blob/main/CONTRIBUTING.md) · [Code of Conduct](https://github.com/sndiy/tlate/blob/main/CODE_OF_CONDUCT.md) · [Security Policy](https://github.com/sndiy/tlate/blob/main/SECURITY.md) · [Changelog](https://github.com/sndiy/tlate/blob/main/CHANGELOG.md) · [Release Checklist](https://github.com/sndiy/tlate/blob/main/docs/release-checklist.md) |
