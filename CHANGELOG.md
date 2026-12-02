# Changelog

All notable changes to this project will be documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versioning follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-02

### Added
- **Voice & Style Bible (`src/tlate/glossary.py`, `src/tlate/memory.py`, `src/tlate/cli.py`):**
  added `VoiceProfile`, `VoiceBible`, `parse_voice_bible()`, and `load_voice_bible()`, supporting
  separated `voice-bible.md` (default, auto-detected beside `glossary.md` or in
  `<result>/voice-bible.md`, and overriding combined sections when both exist) plus optional
  combined mode inside `glossary.md`, `--voice-bible` on `tlate batch`, `stable-prefix.md` locking,
  per-batch character voice injection (`voices` matched via `style.speaker` or batch text), and
  speaker-diverse `select_pilot_segments()`.
- **Non-Latin & no-space script glossary engine (`src/tlate/glossary.py`):** updated `count_term()`
  for CJK Han/Kana, Thai, Lao, Khmer, Myanmar, and Tibetan alongside space-delimited scripts, and
  expanded `scan_candidates()` across Japanese (Katakana/Kanji), Chinese (Han n-grams + CJK
  brackets), Korean (Hangul), Arabic, Cyrillic, Thai, Devanagari, Greek, and Hebrew.
- **Universal Skill & quality guides:** added `skills/tlate/assets/voice-bible-template.md`,
  `skills/tlate/references/voice-and-quality.md` (Adaptive 2-Pass Translation Protocol, rolling
  `work/context-summary.md`, and Non-Speaker Pilot Explanation checklist), expanded
  `skills/tlate/references/style-guides/default.md` into a Universal Language Calibration Guide,
  and synced `AGENTS.md`, `skills/tlate/SKILL.md`, `src/tlate/setup_ws.py`, and `src/tlate/kit_data/`.
- **Project configuration (`tlate.toml`, `src/tlate/config.py`):** added stdlib `tomllib` config
  loader with `--config` / `--profile` presets (`rpgmaker`, `unity`, `renpy`, `web`, `mobile`,
  `docs`, `generic`), `include_keys` / `exclude_keys` / `include_files` / `exclude_files`, custom
  `protect_patterns`, `max_chars` / `max_lines` / `max_bytes`, `encoding`, default `glossary` /
  `voice_bible` paths, and conservative key-aware skip heuristics (`skip_rules.py`, JSON/YAML).
- **Multi-file / project mode (`src/tlate/project.py`, `src/tlate/safety.py`):** added recursive
  directory workspaces (`tlate init/inspect/extract/batch/apply/qa/verify <dir>`) sharing one
  `glossary.md`, `voice-bible.md`, and `work/tm.jsonl`, cross-file deduplication and duplicate
  consistency QA, mirrored `output/` trees with `xb` non-overwrite `run-N/` fallback, and
  multi-file SHA-256 verification.
- **Incremental / patch sync (`tlate sync`, `extract --existing-target`, `src/tlate/sync.py`):**
  compares updated source files/directories against existing target translations (2-way and 3-way
  with `--previous-source`), seeding unchanged translations into `work/translations/sync-*.jsonl`
  while leaving new, modified, or token-mismatched segments pending.
- **Game/template tag protection & non-UTF-8 encodings (`src/tlate/protect.py`, `textdoc.py`):**
  added protection for RPG Maker codes (`\C[1]`, `\N[1]`, `\V[1]`, `\I[1]`, `\.`, `\|`, `\!`),
  BBCode/Ren'Py/Unity Rich Text (`[b]`, `[player]`, `<color=...>`, `<sprite=0>`, `{w=0.5}`), C#
  numeric format specifiers (`{0:N2}`), web template tags (`{% ... %}`), and literal `\n`/`\r`/`\t`;
  added `--encoding` / `tlate.toml` support for `shift_jis`/`cp932`, `utf-16-le`, `utf-16-be`,
  `euc_kr`, `gb18030`, and `cp1252` with clear encoding error diagnostics.
- **Universal stdlib-only format handlers (`src/tlate/formats/`):** added `.csv`/`.tsv` (`csvfmt.py`),
  `.properties`/`.ini`/`.cfg`/`.toml` (`inifmt.py`), Apple `.strings` & `.xcstrings` (`applefmt.py`),
  `.xliff`/`.xlf` (1.2/2.0) & `.resx` (`xliff.py`), frontmatter-aware `.md` (`markdown.py`) +
  `.mdx`/`.jsonc`/`.json5`/`.js`/`.ts` locale exports (`webfmt.py`), and `.ass`/`.ssa`, Ren'Py
  `.rpy`, RPG Maker MV/MZ JSON, `.lua` tables, `.yarn`/`.ink`, and `tlate.toml`-driven
  `DeclarativeScriptHandler` (`gamefmt.py`).
- **Smart QA (`src/tlate/qa.py`, `src/tlate/project.py`, `src/tlate/cli.py`):** added
  `check_segment_constraints` (`max_chars`/`max_lines`/`max_bytes` with configured encoding checks),
  light `check_voice_consistency` via `--voice-bible` / combined `glossary.md` (with `### Character`
  card parsing in `parse_voice_bible`), cross-language `check_plural_categories` across PO, ARB,
  Android XML, and Apple `.xcstrings`, and unified cross-file Smart QA in `run_project_qa`.
- **Format Plugin Registry (`src/tlate/formats/__init__.py`):** discovers third-party
  `FormatHandler` plugins dynamically via `importlib.metadata.entry_points(group="tlate.formats")`
  with fault isolation and built-in handler precedence.
- **Expanded tests, evals & docs overhaul:** added `tests/test_smart_qa_and_plugins.py`, expanded
  `evals/run_evals.py` from `33` to `37` cases, overhauled `README.md` with universal format matrix
  and non-technical user prompt recipes, and added `docs/voice-and-quality.md`,
  `docs/project-mode.md`, `docs/formats/games.md`, and `docs/formats/web-and-config.md`.

## [0.1.1] - 2026-12-02

### Fixed
- Guard optional `pymupdf` imports with `pytest.importorskip` in `tests/test_format_pdf.py`,
  `tests/test_pdf_layout.py`, and `tests/test_pdf_adaptive_layout.py` so non-PDF CI jobs pass cleanly.
- Use absolute GitHub URLs for documentation links and the demo image in `README.md` so PyPI
  project page links and images resolve cleanly.

### Changed
- Added Section G (Semantic Versioning & Release Notification Rules) to `AGENTS.md` and synced
  `src/tlate/kit_data/AGENTS.md`.
- Updated repository URL metadata to `https://github.com/sndiy/tlate` and author metadata to `Sendy`.

## [0.1.0] - 2026-12-01

### Added
- **Zero-dependency core engine & CLI (`tlate`):** Python `>=3.12` CLI providing `setup`, `init`,
  `inspect`, `extract`, `ocr`, `pilot`, `batch`, `apply`, `compare`, `qa`, `review-sheet`, `verify`,
  `glossary-scan`, and `lang check`, with `--dry-run`, structured exit codes (`0`–`7`), exclusive
  file creation (`open(..., "xb")`), `MANIFEST.json` + source/output SHA-256 verification under
  `tlate-output/<stem>_<LANG>_<timestamp>/`, and JSONL segment contract (`tlate/segments@1`) with
  placeholder/span masking (`⟦P1⟧`, `⟦S1⟧…⟦/S1⟧`).
- **Format handlers (`beta`):** Markdown, plain text (BOM/CRLF preservation), SRT, WebVTT, JSON,
  Flutter ARB, YAML (`[yaml]`), Gettext PO/POT, Android `strings.xml`, DOCX/PPTX/XLSX (`[office]` via
  `lxml`), HTML/XHTML, EPUB (uncompressed `mimetype` + `<dc:language>`), and PDF (`[pdf]` via
  strictly optional `pymupdf`).
- **Multi-language architecture (`--from` / `--to`):** requires explicit `--to <lang>` (`--from auto`
  by default); ships `24` built-in language packs under `languages/<bcp47>/` (`pack.json`,
  `style-guide.md`, `glossary-template.md`, mirrored in `tlate.languages_data`) starting at
  `status: "draft"`, plus generic BCP-47 fallback (`sv-SE`, `ks-Arab`) with draft/generic stderr
  warnings and `unchecked_rules` in `tlate qa` reports; updates format language metadata across DOCX,
  PPTX, HTML, EPUB, PO, and ARB.
- **Protection policy & archive safety:** pure-stdlib shared detector (`src/tlate/protection.py`)
  enforced across `init`, `inspect`, `extract`, `ocr`, `apply`, and `compare` even without optional
  extras — refuses `encrypted_open` and `drm` inputs upfront (exit `4`), requires explicit
  `--allow-edit-restricted` (preserving OOXML restriction XML untouched; refusing `apply` on
  edit-restricted PDFs) and `--allow-signed` (neutralizing output signatures and recording
  `reports/provenance.json`), emits `"not a certified/sworn translation"` notices on legal-looking
  or signed documents, and enforces ZIP path-traversal, zip-bomb, image pixel, and size/page/segment
  limits (exit `4`).
- **Adaptive PDF layout & bookmark preservation:** role classification and per-role harmonization
  (`0.75x` title / `0.70x` other roles, `7.0pt` body floor), 5-step adaptive fitting order,
  bookmark translation, `risky_layouts` detection (`multi_column`, `text_over_image`,
  `rotated_or_vertical_text`, `form_fields`, `fixed_table_cells`), strict page-count parity by
  default with opt-in `--allow-extra-pages`, and `tlate compare` side-by-side PNG diffs.
- **Permissive hybrid OCR (`tlate ocr`):** per-page `text_layer` / `ocr` / `mixed` routing via
  `pypdfium2` + `Pillow` + `tesserocr>=2.13.0` (`[ocr]`, requiring local `tessdata`) or system
  `tesseract` CLI, IoU/coverage deduplication, `low_ocr_confidence` flagging, `--overlays`,
  flagged-only `--export-crops` (`150` DPI, `<= 512 px`), and adaptive white-overlay redaction
  (`ocr_overlay_replacement`) during `tlate apply`.
- **Streaming, token efficiency & human review layer:** incremental JSONL extraction/OCR/QA with
  `--resume` checkpoints, conservative `skip_rules`, exact dedup + append-only TM, structure-aware
  batching with bounded context, relevant-only `--glossary` injection, `stable-prefix.md`, optional
  `--wire-format compact` / `--fuzzy-tm`, strict `--budget-tokens` refusal without trimming (exit `7`),
  `tlate pilot`, and `--review-csv` / `tlate review-sheet` RFC 4180 CSV templates.
- **Agent Skill, rules & workspace setup:** `agentskills.io`-compliant `skills/tlate/SKILL.md`,
  single-source English-only `AGENTS.md` with thin pointers (`CLAUDE.md`, `GEMINI.md`,
  `.cursor/rules/tlate.mdc`, `.github/copilot-instructions.md`), `tlate setup` workspace bootstrap,
  and deterministic evaluation/benchmark/layout-metric suites.
