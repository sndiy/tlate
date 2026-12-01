# QA Checklist (verify all items before reporting completion)

## 1. Deterministic Automated QA (`tlate qa --from <src> --to <tgt>`)
- [ ] `tlate qa "<source>" "<output>" --result "<result>" --from <src> --to <tgt> --glossary "<result>/glossary.md" --report "<result>/reports/QA_report.md" --review-csv "<result>/reports/review_sheet.csv"` exits cleanly with `ERROR: 0`
- [ ] `language_pack_status` (`reviewed`, `draft`, or `generic`) and `unchecked_rules` reviewed; any `draft`/`generic` gaps disclosed clearly to the user
- [ ] Unit count (pages / slides / sheets / cues) matches source (unless `--allow-extra-pages` was explicitly opted in for PDF continuation pages)
- [ ] Numbers match source (or intentional locale formatting differences are explained)
- [ ] Protected tokens (`⟦P1⟧`, `⟦S1⟧`), placeholders (`{x}`, `%s`), tags, and URLs are 100% intact
- [ ] Zero forbidden translations from `glossary.md`
- [ ] Approved glossary terms appear consistently in the target text
- [ ] Duplicate consistency check passes (`Inconsistent duplicate translations` warnings = 0 when `--result` or `--segments`/`--translations` is passed)
- [ ] No unintended source-language leftover lines (`source_leftovers` for `<src> -> <tgt>`)
- [ ] Length expansion/contraction ratio is within expected bounds for `<src> -> <tgt>`; subtitle CPS and chars/line limits pass
- [ ] Target-script & RTL checks pass (for `ar`/`he`/`fa`/`ur`: RTL characters present, `dir="rtl"` / `w:bidi` applied)
- [ ] Spelling checked when a Hunspell dictionary is available for `--to`

## 2. OCR & Layout Flags (`review_flags`, `risky_layouts`, `layout_metadata`)
- [ ] For PDFs: `risky_layouts` from `inspect` (`multi_column`, `text_over_image`, `rotated_or_vertical_text`, `form_fields`, `fixed_table_cells`) and `layout_metadata.role_changes` reviewed and reported
- [ ] For scanned/mixed PDFs (`tlate ocr`): all `low_ocr_confidence` segments checked against `<result>/work/segments.jsonl`, `<result>/reports/ocr-overlays/` PNGs, and cropped PNGs in `<result>/reports/ocr-crops/` (when `--export-crops` is used)
- [ ] All `ocr_overlay_replacement` pages inspected (solid white redaction fills do not obscure needed content)
- [ ] All `overflow_after_adaptive_fit` and `oversized_segment` items inspected and documented (never truncated)

## 3. Visual Inspection (`tlate compare`) & Images
- [ ] No truncated text, hierarchy inversions (`title > heading > subheading > body > caption >= footnote`), overlapping graphics/lines, or text overflowing page/slide/cell bounds
- [ ] Background fills behind redacted text look clean (and OCR solid-white overlay caveats are noted)
- [ ] Headers, footers, page numbers, hyperlinks, and translated PDF bookmarks / TOC remain valid
- [ ] Image alt-text (`alt_text` segments) and captions translated cleanly; embedded raster media preserved; remaining text inside images listed in `reports/figures_with_text.md`
- [ ] For RTL target languages: mixed LTR tokens (URLs, numbers, placeholders) and punctuation order look right visually
- [ ] 100% of flagged pages + a 10% stratified sample (beginning/middle/end sections) visually checked via `tlate compare` (or cropped low-confidence PNGs)

## 4. Human Review Layer (`review_sheet.csv` & 5-Dimension Rubric)
- [ ] Review sheet generated via `tlate qa ... --review-csv` or `tlate review-sheet` covering 100% of `review_flags` + 10% stratified sample across beginning, middle, and end sections
- [ ] Reviewed segments scored `1–5` across all 5 rubric dimensions (`Accuracy`, `Fluency`, `Terminology`, `Register`, `Formatting`); all scores `<= 3` documented and critical issues (`1–2`) fixed
- [ ] Manual back-translation spot-check shows no meaning drift (10% stratified sample; for large documents `> 1,000` segments, `5–10%` or `>= 50` segments across beginning/middle/end covering headings, tables, and flagged items)
- [ ] If manual MT-comparison is used: **never paste or send confidential, proprietary, or sensitive documents to third-party machine-translation services**
- [ ] Section headings and internal cross-references are synchronized
- [ ] Register, formality, and pronouns/address match `glossary.md` and `languages/<tgt>/style-guide.md` (or `references/style-guides/default.md`)
- [ ] Uncertain terms marked `[?]` in `<result>/reports/review_list.md`

## 5. File Safety, Consent & Verification (`tlate verify`)
- [ ] `tlate verify "<result>"` confirms source and recorded output SHA-256 hashes are unchanged
- [ ] No source files or prior result folders (`tlate-output/`) were overwritten or deleted
- [ ] Explicit user consent was obtained before: `signed` (`--allow-signed` + `reports/provenance.json`), `edit_restricted` (`--allow-edit-restricted`), sensitive/confidential content (warned user text leaves the local machine), any network/API/OCR model/`tessdata`/package download, any write outside `<result>`/workspace, or any `git` command
- [ ] Legal-looking or signed outputs carry an explicit **"not a certified/sworn translation"** notice in `QA_report.md` and the final summary
- [ ] Final report states honest limitations: text inside images (`reports/figures_with_text.md`), untranslated index/bibliography, OCR fidelity caveats, `draft`/`generic` unchecked rules, and pages needing manual review
