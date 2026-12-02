# Getting Started

## 1. Prerequisites
- Python 3.12 or newer (see [Python Version Support Policy](python-support.md)).
- Core CLI dependencies: **none** (Python standard library only for Markdown/MDX/TXT, SRT/VTT/ASS/SSA, JSON/JSONC/JS-TS/ARB, CSV/TSV, `.properties`/`.ini`/`.cfg`/`.toml`, Apple `.strings`/`.xcstrings`, XLIFF/RESX, PO/POT, Android XML, HTML, EPUB, Ren'Py, RPG Maker JSON, Lua, Yarn/Ink, `tlate.toml` config, Project Mode, and Patch Sync).

## 2. Installation

```bash
# From PyPI (recommended, no git clone required)
pip install tlate

# Add format or OCR support as needed
pip install "tlate[office]"         # DOCX, PPTX, XLSX (lxml)
pip install "tlate[yaml]"           # YAML (PyYAML)
pip install "tlate[compare]"        # PNG comparison images (Pillow)
pip install "tlate[ocr]"            # Permissive hybrid OCR (pypdfium2 + Pillow + tesserocr)
pip install "tlate[pdf]"            # PDF rewriting (PyMuPDF — AGPL-3.0 / Artifex commercial)
```

For development from a local repository clone, use `pip install -e ".[dev]"` (or
`pip install -e ".[dev,pdf,ocr]"` for full PDF/OCR testing).

> **Note on `tessdata` & `[pdf]` on Python 3.15:** `tesserocr` prebuilt wheels bundle
> `libtesseract` and `leptonica` across Python `3.12–3.15` (Windows and Linux), but require local
> `tessdata` (`*.traineddata`) files via `TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX` (or explicit user
> consent before downloading Apache-2.0 `tessdata_fast`). On Python `3.15`, `pip install "tlate[pdf]"`
> automatically resolves `pymupdf 1.28.2` (`cp310-abi3` wheels with zero transitive dependencies)
> because `pymupdf 2.2` declares `onnxruntime`.

## 3. Setting up an agent workspace (without `git clone`)

Run a single command to prepare an isolated translation workspace anywhere:

```bash
tlate setup ./my-translations
```

This command copies [AGENTS.md](../AGENTS.md), the following thin runtime pointers, the
`skills/tlate/` directory (including the default multi-language style guide under `references/style-guides/`),
and an empty `documents/` directory — without ever overwriting existing files:

| Agent | File |
|---|---|
| Codex / general | `AGENTS.md` |
| Claude Code | `CLAUDE.md` (uses `@AGENTS.md`) |
| Antigravity / Gemini | `GEMINI.md` and `AGENTS.md` |
| Cursor | `.cursor/rules/tlate.mdc` |
| GitHub Copilot | `.github/copilot-instructions.md` |

Open `./my-translations` in your AI agent, place source documents in `documents/`, and ask the
agent to translate while specifying the language pair (`--from` / `--to`; `--to` is required).
The main skill is located at `skills/tlate/` ([SKILL.md](../skills/tlate/SKILL.md)).

## 4. The 5-stage workflow (single file or directory project)

1. **Initialization, inspection & extraction / OCR:**
   - `tlate init <file_or_dir> --from <src> --to <tgt>` (optionally `--config tlate.toml` / `--profile rpgmaker` / `--encoding shift_jis`)
   - `tlate inspect <file_or_dir> --to <tgt> --json <folder>/reports/inventory.json`
   - For scanned or mixed PDFs: `tlate ocr <file> --result <folder> --overlays`
   - For all other formats, project directories, or text-layer PDFs: `tlate extract <file_or_dir> --result <folder>` (or add `--existing-target <old_dir>` / `tlate sync` when updating an existing translation)
2. **Glossary & Voice Bible (Checkpoint 1):** `tlate glossary-scan <folder>/work/segments.jsonl --from <src> --to <tgt>`
   → fill in `<folder>/glossary.md` and `<folder>/voice-bible.md` (or combined inside `glossary.md`) → **ask for user approval**.
3. **Pilot (Checkpoint 2):** `tlate pilot <folder>/work/segments.jsonl --count 10`, translate representative samples into `<folder>/work/translations/pilot.jsonl` using **Adaptive 2-Pass Polish**,
   run `tlate apply --result <folder> --allow-partial` and `tlate compare` → present back-translation gloss & voice rationale → **ask for user approval**.
4. **Full translation:** `tlate batch <folder>/work/segments.jsonl --glossary <folder>/glossary.md --voice-bible <folder>/voice-bible.md`, load `work/stable-prefix.md` once per session, translate batch by batch
   (resumable at any time), then run `tlate apply --result <folder>`.
5. **QA & verification:** `tlate qa <source> <output> --result <folder> --report <folder>/reports/QA_report.md --review-csv <folder>/reports/review_sheet.csv` (or `tlate qa --result <folder>` for project directories), visually inspect +
   review `review_flags` + back-translate samples, then run `tlate verify <folder>`.

See [Voice Bible & Quality](voice-and-quality.md) and [Project Mode, `tlate.toml`, Patch Sync & Plugins](project-mode.md) for detailed workflows.
