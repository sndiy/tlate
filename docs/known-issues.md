# Known Issues (v0.1.0)

1. **Layout fidelity on scanned / mixed PDFs (`tlate ocr`):** although `tlate ocr` now extracts
   scanned (`ocr`) and mixed (`mixed`) pages via `pypdfium2`, scanned pages cannot preserve original
   rasterized fonts, textured/colored backgrounds behind OCR boxes (covered with solid white
   `(1, 1, 1)` fill during `apply` and flagged as `ocr_overlay_replacement`), exact kerning, skewed
   text, or handwriting. See [docs/formats/ocr.md](formats/ocr.md).
2. **`tessdata` requirement for `[ocr]` (`tesserocr`):** `tesserocr` prebuilt wheels bundle
   `libtesseract` and `leptonica` on Python `3.12–3.15`, but do not bundle `*.traineddata` language
   files. Supply `tessdata` locally via `TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX`, or obtain explicit
   user consent before downloading Apache-2.0 `tessdata_fast`.
3. **Adaptive PDF overflow & risky layouts (`multi_column`, `text_over_image`, `rotated_or_vertical_text`, `fixed_table_cells`, `form_fields`):**
   expanding translations (such as `en -> id`, typically 15–25% longer) adapt per role down to
   configured role minimums (`AdaptiveLayoutConfig.role_min_sizes`) and expand collision-free into
   available whitespace; tight boxes or fixed table cells that still overflow are rendered unclipped
   and flagged in `review_flags` (`overflow_after_adaptive_fit`). Risky structures detected by
   `tlate inspect` (`risky_layouts`) are handled conservatively: rotated/vertical text is rewritten
   horizontally, interactive AcroForm `form_fields` widget values are not translated automatically,
   `multi_column` reading order and `text_over_image` contrast require visual verification via
   `tlate compare`. See [docs/formats/pdf.md](formats/pdf.md) and [docs/layout-metrics.md](layout-metrics.md).
4. **Arabic (`ar`) PDF text extraction (`LIMITED_FOR_PDF`):** in [evals/run_layout_metrics.py](../evals/run_layout_metrics.py),
   `06_rtl_arabic_en_ar` passes checks `(a)–(h)`, glyph coverage (`0` missing glyphs), and
   placeholder/number preservation, but MuPDF's built-in `Noto Naskh Arabic` ToUnicode CMap emits
   presentation-form/lam-alif ligature codepoints (`U+FB50..U+FEFF` / `U+01C4`) on text extraction,
   yielding `text_match_ratio = 0.9002 < 0.95`. Visual RTL rendering is intact; verify visually with
   `tlate compare`. See [docs/layout-metrics.md](layout-metrics.md).
5. **PyMuPDF `2.2` vs `1.28.2` on Python `3.15`:** `pymupdf 2.2` declares `onnxruntime`, which lacks
   `cp315` wheels, so `pip` on Python `3.15` automatically resolves `pymupdf 1.28.2` (`cp310-abi3`,
   zero transitive dependencies). See [docs/dependencies.md](dependencies.md).
6. **Text inside images (non-OCR path), chart titles, and SmartArt (DOCX/PPTX/XLSX):** not
   automatically extracted or edited by the standard `extract` path; for image-heavy PDFs use
   `tlate ocr`, and for Office files list such elements manually if they require translation.
7. **`tlate compare` for non-PDF formats:** generates extracted-text panels (via Pillow) rather than
   rendering actual document layouts (does not bundle LibreOffice or an Office renderer).
8. **Visual RTL inspection:** `tlate` sets `dir="rtl"` (HTML/EPUB) and `w:bidi` (DOCX) and checks
   for RTL script characters in `qa`, but the visual ordering of mixed LTR-RTL punctuation and
   numbers must still be reviewed manually.
9. **Spellcheck in `tlate qa`:** optional and automatically skipped if `hunspell` and the target
   language dictionary (or language profiles without a dictionary, such as CJK) are unavailable.
10. **Formats not yet supported (`planned`):** legacy binary Office (`.doc`, `.ppt`, `.xls`),
    OpenDocument (`.odt`, `.odp`, `.ods`), InDesign (`.idml`), `.ass`/`.ssa` subtitles, and Apple
    `.strings`.
11. **Token estimation & unmeasured prompt/image token costs:** `cost_preview` and
    `--budget-tokens` use an approximate `~4 chars/token` Latin heuristic (`tlate.memory`) rather
    than model-specific tokenizers. Likewise, `stable-prefix.md` enables prompt/context caching,
    and `--export-crops` exports `<= 512 px` PNG crops at `150` DPI *only* for
    `low_ocr_confidence` / `overflow_after_adaptive_fit`
    segments (rather than all pages), but actual cache hit rates and multimodal image token costs
    vary by provider/agent (see [docs/efficiency.md](efficiency.md)).
12. **OCR DPI & PyMuPDF PDF write-back memory:** `tlate ocr` defaults to `200` DPI (`1653x2339` on
    A4, `11.22 MB` streaming peak in synthetic 5-scanned-page benchmarks) vs. `150` DPI (`6.42 MB`,
    default for `--export-crops`) and `300` DPI (`25.03 MB` peak, `2.25×` more pixels). Real
    `RapidOCR`/`Tesseract` accuracy at `150/200/300` DPI on noisy scans is unmeasured on this host,
    and `PyMuPdfEngine.apply_edits` still holds the rewritten PDF document in memory when saving.
