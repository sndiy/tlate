# Scanned PDF Format / Hybrid OCR (`tlate ocr`)

`tlate ocr` provides a per-page hybrid extraction pipeline (*text layer*, *OCR*, or *mixed*) for
PDF files prior to translation.

## Permissive Dependencies & Licensing (`[ocr]` vs. `[pdf]`)

| Path | Packages | License | Notes |
|---|---|---|---|
| OCR extraction (`tlate ocr`) | `pypdfium2` + `Pillow` + `tesserocr` (+ local `tessdata`) | BSD-3-Clause / Apache-2.0 / MIT-CMU / MIT | **No PyMuPDF.** Rasterization and text-layer inspection use PDFium (`pypdfium2`); `tesserocr` wheels bundle Tesseract C++ & Leptonica on Python `3.12–3.15` (Win/Linux); supply `tessdata` locally via `TLATE_TESSDATA_DIR`/`TESSDATA_PREFIX` or download `tessdata_fast` (`Apache-2.0`) only with user consent. |
| System Tesseract fallback | `pypdfium2` + `Pillow` + `tesseract` CLI on `PATH` | BSD-3-Clause / Apache-2.0 | Invokes the external `tesseract` CLI directly (`tsv` output, no `pytesseract` required). |
| PDF rewriting (`tlate apply`) | `pymupdf` (`[pdf]`, optional) | **GNU AGPL-3.0** or Artifex commercial license | Not vendored. Required when writing translated text into a new PDF file via `PyMuPdfEngine`. |

See full details in [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md) and [PDF Format](pdf.md).

## How the Per-Page Hybrid Pipeline Works

For each PDF page, `tlate ocr` inspects the text layer and image objects via `pypdfium2`:

1. **`text_layer`**: the page has an intact text layer (>= 40 non-whitespace characters, not garbled) and **no** raster images. Text blocks are extracted directly from the text layer (`ocr_source = "text_layer"`, `ocr_confidence = 1.0`) without invoking the OCR engine.
2. **`ocr`**: the text layer is empty or garbled. The page is rasterized at `--dpi` (default `200`), recognized by the active `OcrEngine` (`tesserocr`, `tesseract`, or `rapidocr`), and pixel coordinates are scaled to PDF points.
3. **`mixed`**: the page contains both a valid text layer and raster image objects. Text-layer blocks are preserved, the page is rasterized for OCR, and OCR boxes overlapping the text layer (`IoU > 0.35` or area coverage `> 0.60`) are filtered out so the same text is not extracted twice.

### Confidence Flagging

- Every OCR-derived segment stores `ocr_source`, `ocr_confidence`, and `review_flags` inside `style`.
- Segments with `ocr_confidence < --min-confidence` (default `0.75`) are flagged with `low_ocr_confidence` and recorded in `segments.meta.json` (`low_confidence_segments`).

### Visual Bounding-Box Overlays (`--overlays` / `--overlay-dir`) & Flagged Crops (`--export-crops`)

Passing `--overlays` (writes to `<result>/reports/ocr-overlays/` or `<out_dir>/ocr-overlays/`) or `--overlay-dir <dir>` generates color-coded per-page PNGs:

- **Blue**: blocks from the *text layer*.
- **Green**: OCR blocks with confidence `>= --min-confidence`.
- **Red**: OCR blocks with confidence `< --min-confidence` (`low_ocr_confidence`).

Passing `--export-crops` (or `--crop-dir <dir>`) exports cropped PNGs **only** for segments flagged
with `low_ocr_confidence` or `overflow_after_adaptive_fit`, rendered at `150` DPI and downscaled
to `--crop-max-side` (`512 px` default) inside `<result>/reports/ocr-crops/`. Avoid exporting all
full-page images when only a few blocks need visual inspection.

### DPI Trade-Offs (`150` vs. `200` vs. `300` DPI)

Synthetic 5-scanned-page A4 benchmarks via `pypdfium2` (see [Efficiency & Benchmarks](../efficiency.md)) measured:
- **`150` DPI (`1240x1755`, `2.18 MP/page`):** `274.06 ms` render, `6.42 MB` peak memory, `0.0750 pt` avg bbox quantization error — chosen as the lightweight default for `--export-crops` review snippets.
- **`200` DPI (`1653x2339`, `3.87 MP/page`):** `325.01 ms` render, `11.22 MB` peak memory, `0.0512 pt` avg bbox quantization error — chosen as the default for `tlate ocr` (`1.78×` more pixels than `150` DPI for small text legibility, while avoiding `300` DPI's memory spike).
- **`300` DPI (`2480x3509`, `8.70 MP/page`):** `521.31 ms` render, `25.03 MB` peak memory (`2.23×` higher than `200` DPI) — use `--dpi 300` selectively for dense tiny-print scans when memory permits.

> **Important — Source of Truth:** **The OCR-extracted text in `segments.jsonl`, not raw page images alone, is the source of truth for the translation workflow.** Visual overlays and flagged crops help verify box placement and low-confidence segments; never guess or invent illegible words or numbers from an image without verifying the corresponding segment.

## Rewriting Back to PDF (`tlate apply`)

When `tlate apply` runs on segments produced by `tlate ocr`:
- Segments with `ocr_source == "text_layer"` are redacted with `fill=None` so underlying images and vector graphics remain intact.
- Segments with `ocr_source == "ocr"` are redacted with `fill=(1, 1, 1)` (solid white fill over the text box) before writing the translated text so translated glyphs do not overlap scanned text pixels, and are recorded in `review_flags` as `ocr_overlay_replacement`.

## Limitations: Layout Fidelity NOT Preserved

On scanned (`ocr` / `mixed`) pages, the following **cannot** be preserved accurately:
- **Original fonts inside scanned images**: replaced with standard embedded sans/serif fonts (`insert_htmlbox`).
- **Textured, gradient, or colored backgrounds behind OCR boxes**: covered with solid white `(1, 1, 1)` fill so source text pixels do not bleed behind the translation.
- **Exact kerning, tracking, and hyphenation**: translated text is reflowed within the estimated `bbox`.
- **Skewed, curved, upside-down, or vertical text**.
- **Dense multi-column layouts, complex tables, footnotes, and mathematical formulas**: OCR bounding boxes may split or shift when text length changes.
- **Handwriting, stamps, watermarks, or low-resolution/noisy scans**.

Always run `tlate compare` and manually inspect any page flagged with `low_ocr_confidence` or `overflow_after_adaptive_fit`.
