# Layout Preservation by Format (Multi-Language `tlate`)

Contents: General Rules · PDF (Text Layer & `tlate ocr`) · DOCX · PPTX · XLSX · EPUB/HTML ·
Markdown/TXT · SRT/VTT · JSON/YAML/i18n · Text Inside Images

## General Rules
- Translate **text only**; keep document structure, styles, IDs, and references intact, and write all
  outputs into a new `tlate-output/<name>_<LANG>_<timestamp>/` folder.
- Plan for **language-pair expansion or contraction**:
  - Latin-to-Latin / English → Indonesian/Romance/Germanic often expands ~15–30%.
  - Latin → CJK (`ja`, `zh`, `ko`) typically contracts in character count (`~0.20–1.00` ratio),
    while CJK → Latin often expands substantially (`~1.20–4.50` ratio).
  - Measure actual fit during the Pilot step (`tlate apply --allow-partial` + `tlate compare`).
- Use fonts that support the target script (`--to`): Latin, CJK, Arabic/Hebrew, Cyrillic, Thai, or
  Devanagari. Do not assume unembedded source fonts exist on the system.
- For **RTL target languages** (`ar`, `he`, `fa`, `ur`), preserve bidirectional (`dir="rtl"`,
  `w:bidi`) metadata (handled automatically by `tlate apply` unless `--keep-lang` is passed) and
  visually inspect mixed LTR tokens (URLs, numbers, placeholders).
- Never alter page dimensions, margins, orientation, or element order; never export via another
  format (e.g. DOCX→PDF→DOCX). Always render and compare visually after applying translations.
- **Protected / signed files:** `encrypted_open` and `drm` are always refused (`exit 4`).
  `edit_restricted` requires explicit user consent (`--allow-edit-restricted`; OOXML protection XML
  is preserved untouched, while `tlate apply` refuses edit-restricted PDFs). `signed` requires
  explicit user consent (`--allow-signed`; signatures are stripped/neutralized in the output,
  recorded in `reports/provenance.json`, and the output is **not a certified/sworn translation**).

## PDF (Text Layer vs Scanned/Mixed `tlate ocr`)
- **Digital text-layer PDF (`tlate inspect` + `tlate extract` + `tlate apply`, extra `[pdf]` / PyMuPDF):**
  1. `tlate inspect` checks `risky_layouts` (`multi_column`, `text_over_image`,
     `rotated_or_vertical_text`, `form_fields`, `fixed_table_cells`) and reports affected pages.
  2. `tlate extract` classifies block roles (`title > heading > subheading > body > caption >=
     footnote`) via character-weighted median body size, preserves alignment/indent/rotation, and
     extracts document bookmarks/outlines (`type: "bookmark"`) for translation.
  3. Redacts text bounding boxes using `fill=None` with `images=PDF_REDACT_IMAGE_NONE` and
     `graphics=PDF_REDACT_LINE_ART_NONE` (where supported) so images and vector art remain intact,
     and restores hyperlinks preserved across redaction.
  4. **5-step adaptive fitting order & role harmonization:**
     - Step 1–2: Probe translated text at source `font_size` across `line_height_steps = (1.15, 1.08, 1.02)`
       (shorter translations never enlarge beyond source font size).
     - Step 3: If needed, step `font_size` down by `0.5` pt toward `compute_role_min_size()`
       per-role minimums (`0.75x` source size for `title`, `0.70x` source size for `heading`,
       `subheading`, `body`, `caption`, `footnote`, combined with absolute floors `title: 12.0`,
       `heading: 10.0`, `subheading: 9.0`, `body: 7.0`, `caption: 6.5`, `footnote: 6.0` pt — never
       enlarging above source size when source is already smaller).
     - Role harmonization: unify font sizes per role across the document and enforce descending
       hierarchy (`min_role_gap_pt = 0.5` pt), recording changes in `layout_metadata.role_changes`.
     - Step 4: Expand overflowing boxes collision-free downward (and optionally rightward) into free
       whitespace within `8` pt page margins (`>= 2.0` pt clearance from blocks, images, and drawings).
     - Step 5: By default, page count matches source strictly (`allow_extra_pages=False`); fallback
       renders unclipped inside the safest box (`scale_low=0.0`) and flags
       `overflow_after_adaptive_fit` in `review_flags` — **never truncate**. Only when
       `--allow-extra-pages` is explicitly opted in can overflowing trailing text spill onto
       appended continuation pages.
  5. Updates localized bookmarks (`doc.set_toc`), subsets fonts (`doc.subset_fonts`), preserves page
     count/sizes (unless `--allow-extra-pages`), and writes strictly to a NEW file. Note: Arabic
     (`ar`) PDFs are `LIMITED_FOR_PDF` on text extraction due to MuPDF `Noto Naskh Arabic` ToUnicode
     CMap ligature artifacts; inspect visually with `tlate compare`.
- **Scanned or mixed PDF (`tlate ocr` workflow, extra `[ocr]`):**
  1. Uses `pypdfium2 + Pillow + tesserocr` (with local `tessdata`; `tesseract` CLI or optional
     `rapidocr` also supported via pluggable `OcrEngine`) to classify each page as `text_layer`,
     `ocr`, or `mixed` (deduplicating overlapping OCR boxes against the text layer) and classifies
     roles via `classify_roles()` so OCR blocks pass through the **same** 5-step adaptive layout
     engine and role harmonization as digital PDFs.
  2. Run `tlate ocr "<source>" --result "<result>" --from <src> --to <tgt> --overlays` (default
     `200` DPI) to generate color-coded bounding-box PNGs in `reports/ocr-overlays/` (blue =
     `text_layer`, green = OCR `>= min-confidence`, red = `low_ocr_confidence`). Add
     `--export-crops` to export cropped PNGs (`150` DPI, max side `512 px`) **only** for
     `low_ocr_confidence` / `overflow_after_adaptive_fit` segments in `reports/ocr-crops/` instead
     of exporting all pages.
  3. **Source of truth:** Treat OCR segments in `<result>/work/segments.jsonl` — not page images
     alone — as the source of truth. Never invent or guess unreadable numbers/words from images.
  4. **Lower layout fidelity caveats (inform the user up front):**
     - `ocr_source == "ocr"` blocks are redacted with solid white `fill=(1, 1, 1)` before writing
       the translated text and flagged as `ocr_overlay_replacement` in `review_flags`.
     - Original scan fonts, textured/gradient/colored backgrounds behind OCR boxes, exact kerning/
       hyphenation, skewed/curved/vertical text, dense multi-column tables, and handwriting/stamps
       are **not** preserved identically.
     - Always inspect all `low_ocr_confidence`, `ocr_overlay_replacement`, and
       `overflow_after_adaptive_fit` pages using `tlate compare`.
- **Encrypted / password-protected PDF:** exit code `4` — **STOP** and report.
- **Index / bibliography:** keep in the source language (alphabetical order breaks across languages)
  and document the decision in the final report.

## DOCX
- Requires `[office]` (`zipfile + lxml`).
- Translates per **paragraph** (aggregating styled runs and redistributing spans to preserve bold,
  italic, and hyperlinks) without deleting empty bookmark/field runs.
- Handles tables (including merged cells), headers/footers, footnotes/endnotes, text boxes,
  comments, numbered lists, and hyperlinks (display text translated, URLs preserved).
- Field codes / TOC: never translate field codes; remind the user to run "Update field" for TOC.
- Tracked changes: never accept/reject silently; report if present.
- Language metadata: `tlate apply` sets `w:lang` to the target BCP-47 locale derived from `--to`
  (e.g. `id-ID`, `en-US`, `ja-JP`, `ar-SA`) and sets `w:bidi` for RTL targets (unless `--keep-lang`).

## PPTX
- Requires `[office]` (`zipfile + lxml`).
- Translates per paragraph across shapes, placeholders, groups, tables, and speaker notes.
- On overflow: shrink text up to ~10% rather than resizing shapes; inspect every slide visually.
- Chart titles, SmartArt, and text inside images may not be accessible via API: list them in
  `reports/figures_with_text.md`.
- Language metadata: `tlate apply` sets run `lang="<target_bcp47>"` from `--to` (unless `--keep-lang`).

## XLSX
- Requires `[office]` (`zipfile + lxml`).
- Translates **text cells only**; skips formulas (`=...`), numbers, dates, keys/IDs, and codes.
- Sheet names: translate only when requested and update dependent formulas (31-char limit, no
  `[]:*?/\`). Keep column widths, formatting, data validation, and `IF`/`VLOOKUP` lookup keys.

## EPUB / HTML
- Translates visible **text nodes** and UI attributes (`alt`, `title`, `placeholder`, `aria-label`,
  `<title>`, meta description); skips `<script>`, `<style>`, `<code>`, `<pre>`, `<kbd>`.
- Preserves `id`, `class`, `href`, `src`, HTML entities, and inline markup tags (`<em>`, `<a>`).
- Language & direction metadata: `tlate apply` sets `lang="<tgt>"` on `<html>`, `dc:language` =
  `<tgt>` in EPUB metadata/TOC, and `dir="rtl"` for RTL targets (unless `--keep-lang`).

## Markdown / TXT
- Preserves fenced/inline code, link URLs, front matter keys, Markdown table column counts, list
  markers, indentation, line endings (`CRLF`/`LF`), and UTF-8 BOM.

## SRT / VTT (Subtitles)
- Cue numbers and timestamps remain untouched.
- Respect per-language subtitle limits checked by `tlate qa --from <src> --to <tgt>`:
  - Default (Latin/RTL scripts): max 2 lines per cue, `42` chars/line, `≤ 17` chars/sec (CPS).
  - CJK (`ja`, `zh`, `ko`): max 2 lines per cue, `18` chars/line, `≤ 12` chars/sec (CPS).
- Condense phrasing cleanly rather than dropping core meaning; note heavily condensed cues.

## JSON / YAML / PO / ARB / strings / Android XML
- Translate **values** only; preserve keys, placeholder tokens (`{name}`, `%s`, `%1$s`, `{{x}}`,
  ICU `{count, plural, ...}`), and inline tags.
- `tlate apply` updates PO `Language` and `Plural-Forms` headers from `--to` (unless `--keep-lang`).
- Follow CLDR plural rules for the target language (`--to`): e.g. `id`/`ja`/`zh`/`ko` (`other`),
  `en`/`de`/`es` (`one`, `other`), `ar` (`zero`, `one`, `two`, `few`, `many`, `other`).
- Android XML: escape apostrophes (`\'`) and special characters; keep `name`/`translatable`.
- Write to a new language output path inside `tlate-output/<name>_<LANG>_<timestamp>/output/` (e.g.
  `ja.json`, `values-ar/strings.xml`), never overwriting the source file.

## Text Inside Images & Image Alt-Text
- **Image alt-text (`alt_text` segments):** `tlate` extracts and round-trips image descriptions in
  DOCX (`wp:docPr[@descr]`), PPTX (`p:cNvPr[@descr]`), and HTML/EPUB (`<img alt="...">`) while
  keeping embedded binary media untouched and flagging decorative small icons (`<= 32x32` px or
  `<= 1500` px²) during `tlate inspect`.
- **Text inside raster images:** Do not edit images automatically. Record page number, description,
  source text, and proposed translation in `reports/figures_with_text.md`. Only edit images if
  explicitly requested by the user.
