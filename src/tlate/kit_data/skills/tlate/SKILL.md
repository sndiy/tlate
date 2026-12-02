---
name: tlate
license: MIT
description: >-
  Multi-language document translation skill for AI agents using the tlate CLI. Translates
  documents across any language pair via --from and --to (e.g., en -> id, id -> en, en -> ja,
  en -> ar) while preserving layout and never overwriting source files. Use whenever a user asks
  to translate, localize, or convert a PDF (including scanned PDFs via tlate ocr), DOCX, PPTX,
  XLSX, EPUB, HTML, Markdown, TXT, SRT/VTT subtitles, or JSON/YAML/PO/ARB/Android XML i18n
  files.
compatibility: >-
  Requires Python >= 3.12 and tlate CLI (pip install tlate). Optional extras: [office]
  (DOCX/PPTX/XLSX via lxml), [yaml] (YAML), [pdf] (PyMuPDF, AGPL-3.0 / Artifex commercial), [ocr]
  (pypdfium2 + Pillow + tesserocr; requires local tessdata), [compare] (Pillow PNG).
---

# tlate — Safe, Layout-Preserving Multi-Language Document Translation

Core principle: **accurate > consistent > clean layout > fast.** `tlate` is a language-neutral
engine (`--from` defaults to `auto`; `--to <tgt>` is **required**). All deterministic logic stays in
the `tlate` CLI (inspection, extraction, placeholder protection `⟦P1⟧`/`⟦S1⟧`, OCR, rewriting,
visual comparison, QA, and SHA-256 verification). The model **ONLY** translates segment text. Follow
all hard rules in `AGENTS.md`.

## Explicit User Consent & Safety Rules

You **MUST** request explicit user consent **BEFORE**:
1. **Processing `signed` files (`--allow-signed`):** warn that the original digital signature
   becomes invalid, is stripped/neutralized in the output, recorded in `reports/provenance.json`,
   and that the output is **not a certified/sworn translation**.
2. **Processing `edit_restricted` files (`--allow-edit-restricted`):** confirm the user is
   authorized to translate; OOXML restriction XML is preserved untouched, while `tlate apply`
   refuses edit-restricted PDFs so `/Encrypt` is never altered.
3. **Processing sensitive or confidential content:** explicitly warn the user that segment text sent
   to the user's chosen AI model **leaves the local machine**.
4. **Any network access, external API calls, or downloading OCR models / `tessdata` / packages**
   (such as `pip install` extras, `tlate[ocr]` `tesserocr` / `tessdata` language data downloads, or
   any remote lookups).
5. **Writing or modifying any file outside the working/result folder** (`<result>/` or the
   designated target workspace).
6. **Touching Git or running any `git` command** (never run `git` commands or modify `.git/`
   unless explicitly permitted by the user).

Never decrypt files, bypass DRM/passwords (`encrypted_open` or `drm`, **exit code 4**), or
overwrite/delete source files or previous result folders. Always include a **"not a certified/sworn
translation"** notice for legal-looking or signed documents.

## Language Packs & Draft/Generic Mode Warnings

- Target rules come from `languages/<bcp47>/pack.json` and `languages/<bcp47>/style-guide.md`, or
  [references/style-guides/default.md](references/style-guides/default.md) when no pack exists
  (generic BCP-47 fallback). Verify pack status with `tlate lang check`.
- Whenever target status is `draft` or `generic`, **tell the user up front what was NOT
  deterministically checked**:
  - **`generic` fallback:** no language-specific stopwords, typography/quotation/spacing checks,
    Hunspell dictionary spellcheck, pair-specific expansion bounds, or target style guide are
    enforced.
  - **`draft` pack:** register, typography, terminology, listed `known_gaps`, and spellcheck (when
    `hunspell_dict` is absent) require manual review.

## Workflow (follow sequentially)

### 0. Init, Inspect & Extract / OCR
```bash
tlate init "<source_or_dir>" --from <src> --to <tgt>
tlate inspect "<source_or_dir>" --to <tgt> --json "<result>/reports/inventory.json"
```
- Supports both single files and recursive directories (multi-file Project Mode sharing one `glossary.md`, `voice-bible.md`, and `work/tm.jsonl`), plus `--config tlate.toml`, `--profile <preset>` (`rpgmaker`, `unity`, `renpy`, `web`, `mobile`, `docs`), and `--encoding <enc>` (e.g., `shift_jis`, `utf-16-le`, `euc_kr`, `gb18030`, `cp1252`).
- All subsequent artifacts belong strictly under `<result>/{output,work,reports}`.
- **STOP and ask/report before proceeding** if any of these occur:
  - `encrypted_open` or `drm` (**exit code 4**) → **STOP** and report (never attempt decryption or
    DRM removal).
  - `signed` or `edit_restricted` detected without prior explicit authorization (`--allow-signed` /
    `--allow-edit-restricted` per the consent rules above) → **STOP** and ask. Report
    `macros_or_active` warnings without executing them.
  - Draft or generic language pack expectations need user awareness, or content appears
    sensitive/confidential.
- For PDFs, check `risky_layouts` in `inventory.json` (`multi_column`, `text_over_image`,
  `rotated_or_vertical_text`, `form_fields`, `fixed_table_cells`) and report them to the user.
- **Read `cost_preview`** in `inspect` / `extract` / `ocr` output (`segments_total`,
  `segments_pending`, `skipped_by_reason`, `estimated_input_tokens`, `estimated_output_tokens`,
  `estimated_batches`). If `--budget-tokens <N>` is set and exceeded (**exit code 7**), **STOP and
  ask the user** — **never skip, truncate, or summarize segments to save tokens**.
- If the PDF is scanned or mixed (`is_likely_scan: true`, garbled text, or image-only pages):
  ```bash
  tlate ocr "<source>" --result "<result>" --from <src> --to <tgt> --overlays --export-crops
  ```
  - Uses `pypdfium2 + Pillow + tesserocr` (with local `tessdata`). `--overlays` writes color-coded
    page overlays; `--export-crops` exports downscaled (`<= 512 px`, `150` DPI) PNG crops **only**
    for `low_ocr_confidence` / `overflow_after_adaptive_fit` segments (never export all pages).
  - Inform the user that layout fidelity is lower on scanned pages (see
    [references/layout-by-format.md](references/layout-by-format.md) and `docs/formats/ocr.md`),
    and treat OCR segments in `<result>/work/segments.jsonl` (not page images alone) as the source
    of truth.
- Otherwise (text-layer PDF, project directories, or non-PDF formats), extract normally (streaming + checkpointed):
  ```bash
  tlate extract "<source_or_dir>" --result "<result>" --from <src> --to <tgt>
  ```
  Use `--resume` if extraction or OCR was interrupted. When updating an existing translation (`v1 -> v2`), pass `--existing-target <old>` (and `--previous-source <old_src>`) to `extract`, or run `tlate sync "<source_or_dir>" --result "<result>" --existing-target <old>` afterward so unchanged segments are pre-seeded automatically.

### 1. Glossary, Voice Bible & Style (Checkpoint 1 — STOP & wait for approval)
```bash
tlate glossary-scan "<result>/work/segments.jsonl" \
  --from <src> --to <tgt> --out "<result>/reports/glossary-candidates.md"
```
- Copy [assets/glossary-template.md](assets/glossary-template.md) to `<result>/glossary.md` and
  fill in: language pair (`<src> -> <tgt>`), domain, formality/address, key terms, untranslated
  entities, and **Forbidden translations**.
- Copy [assets/voice-bible-template.md](assets/voice-bible-template.md) to `<result>/voice-bible.md`
  (separated default mode; or append `## Style & Register`, `## Characters / Voices`, and
  `## Linguistic Brief` to `glossary.md` for small single-file jobs — `voice-bible.md` takes
  precedence when both exist).
- Consult `languages/<tgt>/style-guide.md` and `languages/<tgt>/pack.json` when available (and
  [references/style-guides/default.md](references/style-guides/default.md) for universal/generic
  calibration; run `tlate lang check` and note any `draft`/`generic` unchecked rules).
- Present the glossary, voice/style brief, and any `draft`/`generic` expectations to the user, then
  **STOP and wait for explicit user approval** before translating (mandatory for documents > 5
  pages).

### 2. Pilot (Checkpoint 2 — STOP & wait for approval)
- Sample representative segments across document positions, structural types (headings, tables,
  shortest/longest), and speakers using `tlate pilot`:
  ```bash
  tlate pilot "<result>/work/segments.jsonl" --count 10 --out "<result>/work/pilot-segments.jsonl"
  ```
- Apply the **Adaptive 2-Pass Translation Protocol** (`Pass 1: Accuracy Draft` -> `Pass 2: Native
  Grammar & Voice Polish`, see [references/voice-and-quality.md](references/voice-and-quality.md))
  to write pilot translations to `<result>/work/translations/pilot.jsonl` (`{"id": "...", "text": "..."}`),
  keeping every protected token (`⟦P1⟧`, `⟦S1⟧...⟦/S1⟧`) intact.
- Apply partially and render a visual comparison:
  ```bash
  tlate apply --result "<result>" --allow-partial
  tlate compare "<source>" "<output>" --out "<result>/reports/pilot.png" --pages 1
  ```
- Present the **Non-Speaker Pilot Explanation checklist** (side-by-side table, back-translation
  gloss, register/voice rationale, idiom notes), plus `risky_layouts`,
  `layout_metadata.role_changes`, `review_flags` (`overflow_after_adaptive_fit`), job scope, and
  `cost_preview` token estimates, then **STOP and wait for explicit user approval**.

### 3. Full Translation (resumable, voice-locked & prefix-cached)
```bash
tlate batch "<result>/work/segments.jsonl" --max-tokens 1500 \
  --glossary "<result>/glossary.md" --voice-bible "<result>/voice-bible.md" --wire-format compact
```
- (`--voice-bible` is optional when `<result>/voice-bible.md` sits beside `glossary.md` or combined
  sections live inside `glossary.md`; `voice-bible.md` always takes precedence.)
- **Load stable prefix once:** read `<result>/work/stable-prefix.md` (or
  `<result>/work/batches/run-.../stable-prefix.md` on subsequent runs) **once per session** and keep
  it **identical across batches** (enables provider-agnostic prompt caching and locks Voice Bible
  rules; see `docs/efficiency.md`).
- Translate each `batch-NNNN.jsonl` (including extracted PDF `bookmark` segments when present)
  using **Adaptive 2-Pass Polish** for dialogue, narrative/creative prose, game scripts, subtitles,
  editorial text, and long paragraphs (1-pass + quick check for short technical labels/table cells),
  respecting batch-injected `"voices"` and `"glossary"` entries into
  `<result>/work/translations/batch-NNNN.jsonl` (`{"i": "...", "t": "..."}` or
  `{"id": "...", "text": "..."}`). Treat `"context"` entries (`"do_not_translate": true`) as
  read-only reference.
- For long/multi-chapter jobs, maintain `<result>/work/context-summary.md` and update `glossary.md`
  / `voice-bible.md` as new recurring terms or speakers appear, then re-run `tlate batch` (automatically
  skips completed segments, deduplicates identical text, and reuses `<result>/work/tm.jsonl`).
- Optional flags: `--context-segments 0|1|2|3` (default `1`), `--fuzzy-tm` (emits `review_required`
  suggestions without auto-applying), and `--budget-tokens <N>` (exits `7` if exceeded).
- After all batches are translated, write the new output file (never convert through intermediate
  formats such as DOCX→PDF→DOCX):
  ```bash
  tlate apply --result "<result>"
  ```
  Page count matches the source by default; pass `--allow-extra-pages` **only** when the user
  explicitly opts in to appending continuation pages for overflowing trailing PDF text.

### 4. QA
```bash
tlate qa "<source_or_dir>" "<output_or_dir>" --result "<result>" --from <src> --to <tgt> \
  --glossary "<result>/glossary.md" --voice-bible "<result>/voice-bible.md" \
  --report "<result>/reports/QA_report.md" --review-csv "<result>/reports/review_sheet.csv"
```
- Inspect `language_pack_status` and `unchecked_rules`, per-segment constraints (`max_chars`/`max_lines`/`max_bytes`), Voice Bible warnings, CLDR plural category validation (PO/ARB/Android XML/XCStrings), all `review_flags` (`low_ocr_confidence`, `ocr_overlay_replacement`, RTL/bidi layout, `rotated_or_vertical_text`, and `overflow_after_adaptive_fit`), `layout_metadata.role_changes`, single/cross-file duplicate-consistency warnings, cropped PNGs in `<result>/reports/ocr-crops/`, and `tlate compare` samples.
- Complete human review scoring in `review_sheet.csv` (or regenerate via `tlate review-sheet`),
  perform a back-translation spot-check, and verify
  [references/qa-checklist.md](references/qa-checklist.md). Repeat fixes until `ERROR: 0` and
  explain any remaining warnings.

### 5. Verify & Final Report
```bash
tlate verify "<result>"
```
- Confirm source and recorded output SHA-256 hashes are unchanged.
- Report: output file location, segment count, QA summary, `language_pack_status` /
  `unchecked_rules`, `reports/provenance.json` (when `--allow-signed` was used),
  `layout_metadata.role_changes`, pages/segments requiring manual review (`risky_layouts`,
  `overflow_after_adaptive_fit`), untranslated elements (text inside images, form fields,
  bibliography/index), honest layout/OCR caveats, and the **"not a certified/sworn translation"**
  notice when translating legal-looking or signed content.

## Very Large Documents (Sectioned Workflow)
- For very large documents (e.g., `> 1,000` segments or multi-chapter books), work in **sections**
  (for example, 5–15 batch files per section), using `--resume` on `extract`/`ocr` if interrupted:
  1. Translate a section's batches into `<result>/work/translations/batch-NNNN.jsonl`.
  2. Run `tlate apply --result "<result>" --allow-partial` (writes a new timestamped/suffixed
     output), run streaming `tlate qa --result "<result>" --review-csv ...` + `tlate compare` on
     sampled/flagged pages, and fix issues before continuing.
  3. Resume remaining batches anytime with `tlate batch "<result>/work/segments.jsonl" ...`; `apply`
     propagates duplicate/TM translations cleanly without overwriting prior outputs.
  4. Finish with a complete `tlate apply --result "<result>"`, full `tlate qa` + `--review-csv`, and
     `tlate verify`.

## Issue Handling
- **Text overflow:** adaptive PDF 5-step fitting (`line-height tightening -> bounded per-role shrink
  (0.75x title / 0.70x other roles, 7.0pt body floor) -> role harmonization -> collision-free
  expansion -> unclipped fallback` with `overflow_after_adaptive_fit` flag, or opt-in
  `--allow-extra-pages`); never truncate.
- **Ambiguous meaning:** mark `[?]` in `<result>/reports/review_list.md` with possible readings.
- **Text inside images:** do not edit automatically; list in `<result>/reports/figures_with_text.md`.
- **Interrupted run:** keep finished translation batches and resume via `tlate batch` / `--resume`.

## References
- [references/layout-by-format.md](references/layout-by-format.md) — format-specific layout & OCR rules
- [references/qa-checklist.md](references/qa-checklist.md) — pre-completion QA & safety checklist
- [references/voice-and-quality.md](references/voice-and-quality.md) — Voice Bible, Adaptive 2-Pass Polish & Pilot checklist
- [references/style-guides/default.md](references/style-guides/default.md) — universal multi-language calibration guide
- [assets/glossary-template.md](assets/glossary-template.md) — glossary template (parsed by QA)
- [assets/voice-bible-template.md](assets/voice-bible-template.md) — Voice & Style Bible template (parsed by `tlate batch`)
