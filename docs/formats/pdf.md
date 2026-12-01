# PDF Format (`beta`)

> **Adaptive Layout Principle:** Layout adapts to translated text (font size, wrapping, box size)
> while preserving the document's structure, within measured metrics, with listed limitations. See
> [docs/layout-metrics.md](../layout-metrics.md) for acceptance thresholds `(a)–(i)` and measured results.

## Adaptive Layout Philosophy & How It Works

1. **Inspection & risky-layout detection (`tlate inspect`):**
   - `PyMuPdfEngine.inspect` checks page counts/sizes, fonts, images, links, bookmarks, scan
     indicators (`is_likely_scan`), and flags complex structures in `risky_layouts`:
     `multi_column`, `text_over_image`, `rotated_or_vertical_text`, `form_fields`, and
     `fixed_table_cells` (`multi_column_pages`, `text_over_image_pages`,
     `rotated_or_vertical_text_pages`, `form_field_pages`, `fixed_table_cell_pages`).
2. **Role classification & bookmark extraction (`tlate extract`):**
   - Extracts text blocks with `bbox`, dominant font size, color, bold/italic/serif flags,
     alignment/indentation, rotation, and assigns each block a structural role using
     character-weighted median body size (`classify_roles` in
     [src/tlate/pdf/layout.py](../../src/tlate/pdf/layout.py)) across `ROLE_HIERARCHY`:
     `title > heading > subheading > body > caption >= footnote`.
   - Also extracts document outline/bookmarks (`type: "bookmark"`) with protected tokens so
     bookmarks are translated alongside page text.
3. **Safe non-destructive redaction (`tlate apply`):**
   - Original text-layer blocks are redacted with `fill=None`, `images=PDF_REDACT_IMAGE_NONE`, and
     `graphics=PDF_REDACT_LINE_ART_NONE` so raster images, vector backgrounds, and borders remain
     intact (hyperlink annotations dropped by redaction are restored).
   - Scanned OCR blocks (`ocr_source == "ocr"`) use solid white `fill=(1, 1, 1)` and emit
     `ocr_overlay_replacement`.
4. **5-step adaptive fitting order & role harmonization (`PyMuPdfEngine.apply_edits`):**
   - **Step 1–2 (Source font size + line-height tightening):** probes the translated HTML/CSS box at
     its source `font_size` across `line_height_steps = (1.15, 1.08, 1.02)` (absorbing `<= 2%`
     Base-14 vs. Story font metric variance via `_METRIC_TOLERANCE_SCALE = 0.98`). Shorter
     translations never enlarge beyond source font size.
   - **Step 3 (Per-role bounded search):** if needed, steps `font_size` down by `0.5` pt toward the
     per-role minimum in `compute_role_min_size()` (`0.75x` source size for `title`, `0.70x` source
     size for `heading`/`subheading`/`body`/`caption`/`footnote`, combined with absolute floors
     `title: 12.0`, `heading: 10.0`, `subheading: 9.0`, `body: 7.0`, `caption: 6.5`,
     `footnote: 6.0` pt, never enlarging above source size when source is smaller).
   - **Document-wide role harmonization & hierarchy enforcement:** both text-layer and OCR-derived
     blocks (`ocr_overlay_replacement`) pass through the same role classification, harmonization,
     and `enforce_hierarchy_sizes` pass, guaranteeing descending size order across `ROLE_HIERARCHY`
     (`min_role_gap_pt = 0.5` pt). Changes are recorded in `render_report.metadata["role_changes"]`
     and `layout_summary`.
   - **Step 4 (Collision-free expansion):** if a harmonized block still overflows its original box,
     `find_collision_free_expansion` searches downward (and optionally rightward) into free
     whitespace within `8` pt page margins while maintaining `>= 2.0` pt clearance from other text
     blocks, raster images, non-enclosing drawings, and the next reading-order block below.
   - **Step 5 (Unclipped fallback or opt-in continuation pages):** by default, page count matches
     source strictly; if even collision-free expansion cannot fit the text, `tlate` renders inside
     the safest box with `scale_low=0.0` so text is **never truncated** and records
     `overflow_after_adaptive_fit` in `review_flags`. Only when `--allow-extra-pages`
     (`ApplyOptions.allow_extra_pages=True`) is explicitly passed can overflowing trailing text spill
     onto appended continuation pages.
5. **Font glyph coverage, line breaking, bookmarks & subsetting:**
   - `check_glyph_coverage` ([src/tlate/pdf/fonts.py](../../src/tlate/pdf/fonts.py)) checks target
     script coverage across MuPDF/Story fonts (Latin Base-14, CJK `Droid Sans Fallback`, `Noto Naskh Arabic`,
     `Noto Serif Hebrew`, `Noto Serif Thai`, `Charis SIL`), `line_break_css` sets CJK/Thai wrapping and
     RTL bidi rules (with `\u2066...\u2069` LRI/PDI isolation around LTR tokens in RTL text),
     translated outline titles update `doc.set_toc()`, and `doc.subset_fonts()` keeps output compact.
6. **Visual comparison (`tlate compare`):**
   - `tlate compare source.pdf output.pdf --out compare.png --pages 1` renders a side-by-side PNG
     for manual inspection.

## Dependencies and Licensing
- The PDF engine sits behind the `tlate.pdf.PdfEngine` abstraction interface so it can be swapped
  without changing the `tlate/segments@1` contract.
- The default engine is **PyMuPDF**, provided as an optional extra (`pip install 'tlate[pdf]'`),
  **never vendored**.
- **License notice:** PyMuPDF is dual-licensed under **GNU AGPL-3.0** or an **Artifex commercial
  license**. Users are responsible for complying with PyMuPDF's license terms for their use case.
  See [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md) for the PDF library evaluation and
  bundled font licenses.

## Honest Limitations (Especially Scanned / OCR & Complex PDFs)
- **Encrypted / password-protected PDFs:** always refused (exit code `4`). `tlate` never removes
  passwords or DRM.
- **Arabic (`ar`) PDF text extraction (`LIMITED_FOR_PDF`):** MuPDF's built-in `Noto Naskh Arabic`
  ToUnicode CMap emits presentation-form/ligature artifacts on text extraction (`text_match_ratio = 0.9002 < 0.95`
  in `evals/run_layout_metrics.py`), even though checks `(a)–(h)`, placeholders, numbers, and visual
  RTL rendering pass. Always inspect RTL PDFs visually with `tlate compare`.
- **Scanned PDFs (no text layer):** detected by `tlate inspect` (`is_likely_scan: true`). Use the
  built-in hybrid OCR pipeline `tlate ocr` (see [PDF OCR Guide](ocr.md)). Layout fidelity on
  scanned pages is significantly lower (`ocr_overlay_replacement` solid white fills) and depends on
  OCR accuracy; manual review is mandatory.
- **Text inside images (non-OCR path):** not modified automatically on `tlate extract`; list
  untranslated image text in `reports/figures_with_text.md` (or use `tlate ocr`).
- **Risky layouts (`multi_column`, `text_over_image`, `rotated_or_vertical_text`, `fixed_table_cells`, `form_fields`):**
  flagged conservatively in `inspect` rather than silently guessed; interactive form widget values
  are not translated automatically, rotated text is rewritten horizontally, and tight table cells
  may emit `overflow_after_adaptive_fit`. Always review flagged pages via `tlate compare`.
