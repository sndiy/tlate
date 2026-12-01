# Adaptive PDF Layout Metrics & Acceptance Evaluation (`docs/layout-metrics.md`)

Evaluates the adaptive PDF layout engine ([src/tlate/pdf/layout.py](../src/tlate/pdf/layout.py),
[src/tlate/pdf/fonts.py](../src/tlate/pdf/fonts.py),
[src/tlate/pdf/pymupdf_engine.py](../src/tlate/pdf/pymupdf_engine.py), and
[src/tlate/pdf/metrics.py](../src/tlate/pdf/metrics.py)) against pre-defined acceptance metrics
`(a)–(i)` using [evals/run_layout_metrics.py](../evals/run_layout_metrics.py).

> **Approved PDF Layout Claim:**
> *Layout adapts to translated text (font size, wrapping, box size) while preserving the document's structure, within measured metrics, with listed limitations.*

---

## Pre-Defined Acceptance Thresholds `(a)–(i)`

Thresholds are defined in `ACCEPTANCE_THRESHOLDS`, `AdaptiveLayoutConfig`, and `compute_role_min_size()` in
[src/tlate/pdf/layout.py](../src/tlate/pdf/layout.py) and evaluated by `evaluate_pdf_layout()` in
[src/tlate/pdf/metrics.py](../src/tlate/pdf/metrics.py):

| Metric | Check | Definition & Acceptance Threshold | Source Constant |
|---|---|---|---|
| **(a)** Page geometry | `page_count_diff` & `max_page_size_delta_pt` | `page_count_diff == 0` by default (only `--allow-extra-pages` / `allow_extra_pages=True` may append continuation pages) and `max_page_size_delta_pt <= 0.1` pt | `page_count_diff_max: 0`, `page_size_delta_max_pt: 0.1` |
| **(b)** Visual hierarchy | `hierarchy_inversions` | `hierarchy_inversions == 0` across `ROLE_HIERARCHY` (`title > heading > subheading > body > caption >= footnote`, `min_role_gap_pt = 0.5` pt; footnote may match caption if needed to remain `>= 6.0` pt while staying `< body`); role size changes reported in `role_size_changes` | `hierarchy_inversions_max: 0` |
| **(c)** Clipping & overlap | `clipped_blocks` & `overlap_pairs` | `clipped_blocks == 0` and `overlap_pairs == 0` (`overlap_tolerance_pt = 1.0` pt); unexpanded tight overflows are rendered unclipped (or spilled onto continuation pages if `--allow-extra-pages` is enabled) and counted in `overflow_flagged_count` | `clipped_blocks_max: 0`, `overlap_pairs_max: 0`, `overlap_tolerance_pt: 1.0` |
| **(d)** Role floors & no enlargement | `below_min_unflagged_count` & `shorter_enlarged_count` | `below_min_unflagged_count == 0` using `compute_role_min_size()`: relative minimum ratios `0.75x` source size (`title`) and `0.70x` source size (`heading`, `subheading`, `body`, `caption`, `footnote`) combined with absolute floors (`title 12.0`, `heading 10.0`, `subheading 9.0`, `body 7.0`, `caption 6.5`, `footnote 6.0` pt, never enlarging above source size), and `shorter_enlarged_count == 0` (shorter translations never exceed source font size) | `below_min_unflagged_max: 0`, `role_min_ratios`, `role_min_sizes` |
| **(e)** Role consistency | `max_role_size_stddev_pt` | `max_role_size_stddev_pt <= 0.5` pt across non-overflow blocks within each role (including OCR-derived blocks) | `role_size_stddev_max_pt: 0.5` |
| **(f)** Outside-text pixels | `outside_text_pixel_diff_pct` | `outside_text_pixel_diff_pct <= 0.5%` at `150` DPI (`pypdfium2` + Pillow channel diff `> 10` outside padded source/final text bboxes) | `outside_text_pixel_diff_max_pct: 0.5` |
| **(g)** Links & bookmarks | `links_output`, `bookmarks_output`, `bookmarks_translated` | `links_output >= links_source`, `bookmarks_output == bookmarks_source`, and every pending bookmark title is translated | — |
| **(h)** Glyph coverage | `missing_glyph_count` | `missing_glyph_count == 0` (`check_glyph_coverage` + zero `U+FFFD` replacement characters in output text) | `missing_glyphs_max: 0` |
| **(i)** Text & placeholders | `text_match_ratio` & `placeholders_intact` | `text_match_ratio >= 0.95` and `placeholders_intact == true` (protected tokens, placeholders `{x}`, and URLs intact) | `text_match_min_ratio: 0.95` |

---

## `+25%` Expansion Comparison: Old Fixed `0.90` Scale vs. Adaptive Layout

Measured on `08_plus25_expansion_comparison` (4 blocks: `title` 20pt, `heading` 14pt, and two `body` 11pt paragraphs expanded by `+25%`+ with open whitespace below):

| Approach | Fitting Strategy | Blocks Overflowing | Verdict |
|---|---|---|---|
| **Old fixed `0.90` rule** | Fixed `0.90x` font scale, `line_height=1.15`, original bbox only (`scale_low=1.0`, no Step 4 expansion) | **`4/4`** overflowed (`title`, `heading`, `body #1`, `body #2`) | Overflows every block |
| **New adaptive engine** | 5-step fitting order (`0.75x`/`0.70x` role minimums + `1.15->1.08->1.02` line height + role harmonization + collision-free expansion) | **`0/4`** overflowed (`title 20.0->15.0` pt, `heading 14.0->10.0` pt, `body 11.0->9.5` pt; `2` blocks expanded collision-free) | **PASS** (metrics `(a)–(i)` all pass) |

---

## Measured Results Across 9 Synthetic Fixtures

Exact observed output from `.\.venv313\Scripts\python.exe evals/run_layout_metrics.py`:

| Case ID | Target Lang | Verdict | (a) Page Diff / Size Δ (pt) | (b) Hier. Inv. | (c) Clipped / Overlap / Overflow Flags | (d) Below-Min Unflagged / Shorter Enlarged | (e) Max Role Stddev (pt) | (f) Outside-Text Pixel Diff | (g) Links (out/src) & Bookmarks (out/src, tr) | (h) Missing Glyphs | (i) Text Match Ratio & Placeholders Intact | Time (ms) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `01_hierarchy_expansion_en_id` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `1/1`; BM `2/2` (`2` tr) | `0` | `1.0000` / `true` | `268.1` |
| `02_multipage_role_consistency` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `272.6` |
| `03_whitespace_expand_and_overflow` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `1` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `132.5` |
| `04_shorter_text_keeps_size` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `77.9` |
| `05_cjk_japanese_en_ja` | `ja` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `251.2` |
| `06_rtl_arabic_en_ar` | `ar` | **LIMITED_FOR_PDF** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `0.9002` *(fail `< 0.95`)* / `true` | `149.9` |
| `07_risky_layouts_inspect` | `n/a` | **PASS** | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | `risky_layouts_detected: true` (`fixed_table_cells`, `form_fields`, `multi_column`, `rotated_or_vertical_text`, `text_over_image`) | `24.3` |
| `08_plus25_expansion_comparison` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `125.9` |
| `09_ocr_derived_blocks` | `id` | **PASS** | `0` / `0.0` | `0` | `0` / `0` / `0` | `0` / `0` | `0.0000` | `0.0000%` | Links `0/0`; BM `0/0` (`0` tr) | `0` | `1.0000` / `true` | `172.0` |

**Summary:** `8 PASS`, `1 LIMITED_FOR_PDF`, `0 unexpected FAIL`.

---

## Observed Role Size Changes (`role_size_changes`) & Block Summary

| Case ID | Observed `role_size_changes` (`source_size` → `final_size`) | Layout Summary (`blocks_total` / `shrunk` / `expanded` / `overflow_flagged` / `bookmarks_updated`) |
|---|---|---|
| `01_hierarchy_expansion_en_id` | `title`: `21.0 → 15.75` pt; `heading`: `16.0 → 11.2` pt; `caption`: `8.5 → 6.5` pt (`body` stayed `10.5` pt) | `5` total / `4` shrunk / `2` expanded / `0` overflow_flagged / `2` bookmarks_updated |
| `02_multipage_role_consistency` | `title`: `15.0 → 12.0` pt; `heading`: `15.0 → 10.5` pt; `body`: `11.0 → 10.0` pt | `9` total / `9` shrunk / `2` expanded / `0` overflow_flagged / `0` bookmarks_updated |
| `03_whitespace_expand_and_overflow` | `body`: `11.0 → 7.7` pt (`title` stayed `18.0` pt) | `4` total / `3` shrunk / `2` expanded / `1` overflow_flagged / `0` bookmarks_updated |
| `04_shorter_text_keeps_size` | `[]` (unchanged: `title` `20.0` pt, `body` `12.0` pt) | `2` total / `0` shrunk / `0` expanded / `0` overflow_flagged / `0` bookmarks_updated |
| `05_cjk_japanese_en_ja` | `heading`: `13.5 → 12.5` pt (`title` `18.0` pt, `body` `11.0` pt, `caption` `8.5` pt unchanged) | `4` total / `1` shrunk / `0` expanded / `0` overflow_flagged / `0` bookmarks_updated |
| `06_rtl_arabic_en_ar` | `[]` (unchanged: `title` `18.0` pt, `heading` `14.0` pt, `body` `11.0` pt, `caption` `9.0` pt) | `4` total / `0` shrunk / `0` expanded / `0` overflow_flagged / `0` bookmarks_updated |
| `07_risky_layouts_inspect` | `[]` (`inspect` only — detected `multi_column` [p. 1], `text_over_image` [p. 1], `fixed_table_cells` [p. 1], `rotated_or_vertical_text` [p. 2], `form_fields` [p. 2]) | `n/a` |
| `08_plus25_expansion_comparison` | `title`: `20.0 → 15.0` pt; `heading`: `14.0 → 10.0` pt; `body`: `11.0 → 9.5` pt (`0/4` overflow vs `4/4` under fixed `0.90`) | `4` total / `4` shrunk / `2` expanded / `0` overflow_flagged / `0` bookmarks_updated |
| `09_ocr_derived_blocks` | `title`: `20.16 → 15.12` pt; `body`: `11.52 → 8.06` pt; `caption`: `8.64 → 7.56` pt (`heading` stayed `14.4` pt) | `4` total / `3` shrunk / `0` expanded / `0` overflow_flagged / `0` bookmarks_updated |

---

## Limited for PDF

The following cases, scripts, and layout structures do **not** meet all acceptance thresholds `(a)–(i)`
or require conservative flagging rather than automatic reflow:

| Case / Language / Layout | Status | Failed / Affected Metric or Behavior | Root Cause & Mitigation |
|---|---|---|---|
| `06_rtl_arabic_en_ar` (Arabic RTL PDF output via MuPDF Story) | `LIMITED_FOR_PDF` | Checks `(a)–(h)` pass (`missing_glyph_count = 0`, `placeholders_intact = true`, `outside_text_pixel_diff_pct = 0.0%`), but metric `(i)` `text_match_ratio = 0.9002 < 0.95` | MuPDF's built-in `Noto Naskh Arabic` ToUnicode CMap emits Arabic presentation-form / lam-alif ligature codepoints (e.g., `U+FB50..U+FEFF` / `U+01C4`) during PDF text extraction even though visual RTL rendering and mixed LTR placeholder/number ordering (`\u2066...\u2069`) are intact. Visually verify with `tlate compare`. |
| Scanned PDF OCR overlay replacements (`ocr_overlay_replacement`) | `LIMITED_FOR_PDF` (flagged; passes synthetic `09_ocr_derived_blocks`) | Metric `(f)` (`outside_text_pixel_diff_pct`) on textured backgrounds and `(i)` (`text_match_ratio`) on noisy scans | OCR-derived blocks pass through the same adaptive layout engine (`role` classification, 5-step fitting, harmonization, expansion, and overflow flagging), passing `(a)–(i)` in `09_ocr_derived_blocks`. On real scanned pages, `tlate apply` paints solid white `fill=(1, 1, 1)` over rasterized pixels before writing translated text and accuracy depends on OCR quality; inspect `reports/ocr-overlays/`, `--export-crops`, and `tlate compare`. |
| `multi_column` (`inspect` `risky_layouts`) | Flagged in `inspect` | Column reading order and inter-column whitespace limits | Narrow adjacent blocks restrict horizontal expansion and may affect reading order; `inspect` lists affected pages in `multi_column_pages` and `risky_layouts`. |
| `text_over_image` (`inspect` `risky_layouts`) | Flagged in `inspect` | Background pixels / contrast behind overlaid text | Text-layer edits redact with `fill=None` (`PDF_REDACT_IMAGE_NONE`), preserving underlying images, while OCR blocks paint solid white fill; `inspect` flags `text_over_image_pages`. |
| `rotated_or_vertical_text` (`inspect` `risky_layouts`) | Flagged in `inspect` & `apply` | Box orientation / vertical writing mode | `insert_htmlbox` writes horizontal text boxes; `inspect` flags `rotated_or_vertical_text_pages` and `apply` emits `rotated_or_vertical_text` in `review_flags` so rotated/vertical sidebars are reviewed manually. |
| `fixed_table_cell` / `fixed_table_cells` (`inspect` `risky_layouts`) | Flagged in `inspect` | Tight cell bounds when target text expands | Grid lines/bordered cells block collision-free expansion, triggering Step 5 fallback (`overflow_after_adaptive_fit`); `inspect` flags `fixed_table_cell_pages`. |
| `form_fields` (`inspect` `risky_layouts`) | Flagged in `inspect` | Interactive AcroForm widget values | Interactive PDF form widgets (`page.widgets()`) are not translated automatically; `inspect` flags `form_field_pages` for manual handling. |
