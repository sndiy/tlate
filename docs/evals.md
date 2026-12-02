# Evaluation Report (`docs/evals.md`)

All figures below come from **actual runs** of [evals/run_evals.py](../evals/run_evals.py)
on **December 2, 2026** (Windows, Python `3.13.17` in `.venv313` and Python `3.15.2` in `.venv`
with `lxml`, `PyYAML`, `Pillow`, `pypdfium2`, `PyMuPDF`).

## Methodology
- Consists of **37 synthetic deterministic cases** (no copyrighted documents):
  - **Cases 01–17:** round-trip across core formats using **pseudo-translation** that expands text
    by ~**25%** while preserving protective tokens (`⟦P1⟧`, `⟦S1⟧`).
  - **Case 18:** negative test for the glossary guard (a forbidden term must trigger 1 QA `ERROR`).
  - **Cases 19–21:** multi-language pairs (`id -> en` including `en-US` & `nplurals=2`, `en -> ja`
    for CJK expansion ratios & `12 CPS / 18 chars` subtitle limits, and `en -> ar` for `dir="rtl"`,
    `w:bidi`, and RTL QA inspection).
  - **Cases 22–23:** hybrid OCR pipeline (`pypdfium2` + a temporarily registered deterministic test
    `OcrEngine`) for a pure scanned PDF (`ocr_overlay_replacement`) and a mixed PDF
    (`page_modes[1] == "mixed"`, overlapping OCR box filtering), followed by `apply` and `verify`.
  - **Cases 24–27 (P2 security & archive limits):** `encrypted_open` / `drm` exit `4` refusal on
    `init` without `[pdf]`/`[office]` extras, `signed` DOCX+PDF neutralization + `provenance.json`
    (`--allow-signed`), `edit_restricted` OOXML `word/settings.xml` preservation
    (`--allow-edit-restricted`), and ZIP path-traversal / zip-bomb exit `4` refusal.
  - **Cases 28–29 (P3 adaptive PDF & OCR layout):** `+25%` expansion comparison (`0/4` overflow under
    adaptive engine vs `4/4` under fixed `0.90` baseline) and OCR-derived blocks routed through the
    adaptive PDF layout engine (`role` classification + metrics `(a)–(i)`).
  - **Cases 30–31 (P4 efficiency & human review):** resumable 620-segment extraction (`--resume`),
    resumable batching, strict `--budget-tokens` exit `7` refusal without trimming, and
    `tlate qa --review-csv` generation (`REVIEW_CSV_COLUMNS`, 100% flagged priority, stratified
    sample across thirds, exclusive-write exit `4` on overwrite).
  - **Cases 32–33 (Language packs):** `tlate lang check --json` across all `24` packs
    (`status == "draft"`) and `draft` / `generic` fallback warnings + `unchecked_rules` across
    `en->id`, `id->en`, `en->ja`, `en->ar`, `en->de`, and generic `en->sv-SE`.
  - **Cases 34–37 (P7–P10 Universal Engine):** Voice Bible locking & non-Latin CJK glossary scanning
    (`34`), `tlate.toml` key filtering + multi-file project + 3-way `sync` + `verify` (`35`), RPG
    Maker JSON + Apple `.xcstrings` + `.csv` + `shift_jis` non-UTF-8 round-trip (`36`), and Smart
    QA (`max_chars`, CLDR plural validation, Voice Bible QA) + plugin entry-point group (`37`).

Command to reproduce the evaluation:

```bash
python evals/run_evals.py
```

## Actual run results

Summary: **37/37 cases passed**, total runtime **2975.03 ms** (`3.13.17`) / **2786.72 ms** (`3.15.2`),
**100% of source files unchanged** (verified via SHA-256 before and after).

| Case | Format | Segments | Overflow flags | Glossary violations | Number mismatches | QA errors | Time 3.13 (ms) | Time 3.15 (ms) | Status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `01_md_placeholders_urls` | markdown | 2 | 0 | 0 | 0 | 0 | 45.2 | 41.0 | PASS |
| `02_md_tables_nested_lists` | markdown | 9 | 0 | 0 | 0 | 0 | 23.8 | 24.0 | PASS |
| `03_md_long_prose` | markdown | 8 | 0 | 0 | 0 | 0 | 30.6 | 23.4 | PASS |
| `04_txt_bom_crlf_numbers` | text | 2 | 0 | 0 | 0 | 0 | 18.3 | 17.7 | PASS |
| `05_srt_dense_subtitles` | srt | 2 | 0 | 0 | 0 | 0 | 20.3 | 19.6 | PASS |
| `06_vtt_voice_tags_styles` | vtt | 1 | 0 | 0 | 0 | 0 | 19.2 | 17.4 | PASS |
| `07_json_nested_placeholders` | json | 2 | 0 | 0 | 0 | 0 | 29.2 | 18.3 | PASS |
| `08_arb_icu_plurals` | arb | 1 | 0 | 0 | 0 | 0 | 24.0 | 24.7 | PASS |
| `09_yaml_comments_colons` | yaml | 2 | 0 | 0 | 0 | 0 | 39.1 | 40.0 | PASS |
| `10_po_plurals_context` | po | 3 | 0 | 0 | 0 | 0 | 19.4 | 19.1 | PASS |
| `11_android_xml_escapes` | android-xml | 2 | 0 | 0 | 0 | 0 | 19.9 | 19.4 | PASS |
| `12_docx_tables_headers_bold` | docx | 7 | 0 | 0 | 0 | 0 | 81.8 | 82.2 | PASS |
| `13_pptx_slides_notes` | pptx | 4 | 0 | 0 | 0 | 0 | 45.6 | 42.9 | PASS |
| `14_xlsx_formulas_numbers` | xlsx | 6 | 0 | 0 | 0 | 0 | 45.6 | 44.2 | PASS |
| `15_html_code_and_attrs` | html | 5 | 0 | 0 | 0 | 0 | 19.8 | 18.6 | PASS |
| `16_epub_mimetype_lang` | epub | 3 | 0 | 0 | 0 | 0 | 43.8 | 43.6 | PASS |
| `17_pdf_colored_box_image` | pdf | 4 | 0 | 0 | 0 | 0 | 110.2 | 113.8 | PASS |
| `18_glossary_forbidden_guard` | markdown | 1 | 0 | 1 | 0 | 1 *(expected)* | 24.4 | 23.4 | PASS |
| `19_multilang_id_to_en` | md+po+docx | 11 | 0 | 0 | 0 | 0 | 88.6 | 108.1 | PASS |
| `20_multilang_en_to_ja_cjk` | md+srt | 3 | 0 | 0 | 0 | 0 | 37.8 | 35.1 | PASS |
| `21_multilang_en_to_ar_rtl` | html+docx | 10 | 0 | 0 | 0 | 0 | 70.3 | 68.9 | PASS |
| `22_ocr_scanned_pdf` | pdf-ocr | 1 | 1 | 0 | 0 | 0 | 180.0 | 175.9 | PASS |
| `23_ocr_mixed_pdf` | pdf-mixed | 2 | 2 | 0 | 0 | 0 | 132.8 | 132.1 | PASS |
| `24_p2_encrypted_drm_refusal` | pdf+ooxml+epub | 0 | 0 | 0 | 0 | 0 | 45.2 | 38.6 | PASS |
| `25_p2_signed_neutralization` | docx+pdf | 3 | 0 | 0 | 0 | 0 | 281.6 | 262.6 | PASS |
| `26_p2_edit_restricted_ooxml` | docx | 1 | 0 | 0 | 0 | 0 | 132.4 | 118.6 | PASS |
| `27_p2_zip_safety_limits` | docx-zip | 0 | 0 | 0 | 0 | 0 | 98.0 | 84.9 | PASS |
| `28_p3_pdf_adaptive_vs_fixed_090` | pdf | 4 | 0 | 0 | 0 | 0 | 129.8 | 138.2 | PASS |
| `29_p3_ocr_adaptive_layout` | pdf-ocr | 4 | 4 | 0 | 0 | 0 | 158.9 | 162.6 | PASS |
| `30_p4_resume_and_budget_tokens` | markdown | 620 | 0 | 0 | 0 | 0 | 278.7 | 252.1 | PASS |
| `31_p4_review_csv_generation` | csv+md | 30 | 0 | 0 | 0 | 0 | 107.8 | 93.5 | PASS |
| `32_lang_packs_check_24` | lang-packs | 0 | 0 | 0 | 0 | 0 | 13.9 | 11.3 | PASS |
| `33_lang_draft_generic_warnings` | md+lang | 6 | 0 | 0 | 0 | 0 | 76.7 | 59.6 | PASS |
| `34_p7_voice_bible_nonlatin` | renpy+vb | 3 | 0 | 0 | 0 | 0 | 64.4 | 51.0 | PASS |
| `35_p8_project_config_sync` | project+sync | 3 | 0 | 0 | 0 | 0 | 121.8 | 106.5 | PASS |
| `36_p9_game_web_formats_encoding` | rpg+xcs+csv+sjis | 4 | 0 | 0 | 0 | 0 | 235.5 | 195.5 | PASS |
| `37_p10_smart_qa_plurals_plugins` | qa+plugins | 1 | 0 | 0 | 0 | 0 | 60.8 | 58.1 | PASS |

### Observed findings
- **`17_pdf_colored_box_image` & `28_p3_pdf_adaptive_vs_fixed_090`:** under the adaptive layout
  engine (5-step fitting down to per-role minimums instead of the old fixed `0.90` rule), all four
  blocks in `28_p3_pdf_adaptive_vs_fixed_090` fit with **`0/4`** `overflow_after_adaptive_fit` flags
  compared to **`4/4`** overflowing under the fixed `0.90` baseline, passing metrics `(a)–(i)`.
- **`24_p2_encrypted_drm_refusal` – `27_p2_zip_safety_limits`:** pure-stdlib protection checks
  refuse encrypted PDFs, OLE/RMS Office containers, encrypted ZIPs, and DRM EPUBs with exit `4`
  even when `[pdf]` and `[office]` are absent; `--allow-signed` neutralizes DOCX and PDF signatures
  and writes `reports/provenance.json`; `--allow-edit-restricted` preserves `word/settings.xml`
  byte-for-byte; and ZIP path-traversal / zip-bomb payloads exit `4`.
- **`29_p3_ocr_adaptive_layout`:** OCR-derived blocks (`title`, `heading`, `body`, `caption`) route
  through the same adaptive PDF layout engine (`role` classification, `ocr_overlay_replacement`
  flags, and passing layout metrics `(a)–(i)`).
- **`30_p4_resume_and_budget_tokens` & `31_p4_review_csv_generation`:** resumable extraction
  completes `620` unique segments across checkpoints, batch resume excludes already-translated items,
  `--budget-tokens` exits `7` without trimming, and `tlate qa --review-csv` writes RFC 4180 CSV
  prioritizing flagged segments plus a stratified unflagged sample without overwriting existing files.
- **`32_lang_packs_check_24` & `33_lang_draft_generic_warnings`:** `tlate lang check --json`
  validates all `24` packs (`status == "draft"`), and `en->id`, `id->en`, `en->ja`, `en->ar`,
  `en->de` (`draft`) plus generic `en->sv-SE` (`generic`) surface stderr warnings and populate
  `language_pack_status` + `unchecked_rules` in QA reports.
- **`34_p7_voice_bible_nonlatin` – `37_p10_smart_qa_plurals_plugins`:** non-Latin Japanese term
  scanning, separated `voice-bible.md` locking + speaker-diverse pilot sampling, `tlate.toml`
  key filtering + multi-file project + 3-way `tlate sync`, RPG Maker JSON / Apple `.xcstrings` /
  `.csv` / `shift_jis` round-trip, Smart QA (`max_chars`, CLDR plurals, Voice Bible), and plugin
  entry-point discovery all pass cleanly on Python `3.13.17` and `3.15.2`.

## Honest limitations of this evaluation
1. **Not a measure of linguistic quality or semantic accuracy:** because it uses pseudo-translation
   and fixed deterministic samples, this suite does not evaluate fluency, idiomatic accuracy, or the
   translation quality of any specific LLM.
2. **OCR cases use a deterministic test `OcrEngine`:** cases `22`, `23`, and `29` exercise real
   `pypdfium2` rasterization, text-layer/image detection, non-overlapping merging, white-overlay
   `apply`, adaptive layout, and `verify`, but do **not** benchmark character-recognition accuracy of
   `tesserocr` (which requires local `tessdata`), `tesseract` CLI, or optional `rapidocr`.
3. **Small synthetic fixtures:** test cases are compact, purpose-built fixtures rather than
   hundred-page books or skewed real-world multi-column scanned PDFs.
4. **No Office/EPUB visual rendering or full visual RTL inspection:** DOCX, PPTX, XLSX, EPUB, and
   `dir="rtl"` / `w:bidi` markers are verified at the XML/ZIP and re-extraction level, not via
   LibreOffice/Word/browser rendering.
5. **Machine-dependent timings:** the millisecond timings above are from a single local development
   run, not an official benchmark.
