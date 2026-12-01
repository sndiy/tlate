# Efficiency, Streaming & Cost Benchmarks (`docs/efficiency.md`)

All measured figures below come from **actual runs** of [evals/run_benchmarks.py](../evals/run_benchmarks.py)
on **December 1, 2026** (`Windows-11-10.0.26300-SP0`, Python `3.13.17` in `.venv313` and Python `3.15.2`
in `.venv`, `MAX_BATCH_TOKENS = 1500`). All 7 fixtures are self-authored synthetic documents generated
in a temporary directory (zero third-party content).

Command to reproduce:

```bash
python evals/run_benchmarks.py
```

---

## 1. Per-Fixture Benchmark Results (Baseline vs. Optimized)

- **Baseline** represents sending all raw non-empty segments in `jsonl` wire format (`12` overhead
  tokens/segment), repeating the full 28-entry glossary and static session instructions in every
  `1500`-token batch, with no `skip_rules`, no deduplication/TM, and no structure grouping.
- **Optimized** enables all efficiency features: streaming extraction (`stream_extract_to` /
  `ocr_to_segments`), conservative `skip_rules`, intra-document deduplication + TM, relevant-only
  per-batch glossary, structure-aware packing + `context_segments=1`, `--wire-format compact` (`6`
  overhead tokens/segment), `stable-prefix.md` loaded once per document, and streaming deterministic
  QA (`run_qa` via `iter_qa_chunks` and `iter_segments`).
- Single-pass benchmarks start with an **empty `tm.jsonl`**, so `Dup` reflects pure intra-document
  deduplication without pre-seeding TM hits.

Summary:
- **Python `3.13.17` (`.venv313`):** **7/7 passed in 19828.47 ms** (`1.41–11.27 MB` peak heap memory)
- **Python `3.15.2` (`.venv`):** **7/7 passed in 15467.47 ms** (`1.64–11.27 MB` peak heap memory)
- Both runs achieved **`100%` placeholder integrity**, **`100%` glossary consistency**, and
  **`100%` source SHA-256 unchanged**.

| Fixture | Format | Total Seg | Skipped | Dup | Base Units | Opt Units | Base Tokens | Opt Tokens | Savings | Peak Mem 3.13 / 3.15 (MB) | Elapsed 3.13 / 3.15 (ms) | QA (Err/Warn/Ovf) | Status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `large_md_1500` | markdown | 1,551 | 0 | 0 | 37 | 31 | 77,536 | 48,489 | **37.5%** | 4.12 / 4.37 | 4,253.6 / 4,256.3 | 0 / 0 / 0 | PASS |
| `large_docx_400` | docx | 473 | 0 | 0 | 10 | 8 | 20,521 | 12,521 | **39.0%** | 2.20 / 2.42 | 1,418.3 / 1,427.3 | 0 / 0 / 0 | PASS |
| `large_epub_10ch` | epub | 280 | 0 | 0 | 6 | 5 | 11,684 | 6,889 | **41.0%** | 1.41 / 1.64 | 1,030.5 / 696.5 | 0 / 1 / 0 | PASS |
| `large_pdf_35p` | pdf-ocr | 100 | 0 | 0 | 2 | 2 | 3,942 | 2,544 | **35.5%** | 11.27 / 11.27 | 3,478.4 / 3,254.5 | 0 / 1 / 20 | PASS |
| `large_srt_2500` | srt | 2,500 | 83 | 249 | 31 | 19 | 64,057 | 27,953 | **56.4%** | 3.54 / 3.74 | 3,045.5 / 2,095.1 | 0 / 0 / 0 | PASS |
| `large_json_3000` | json | 3,000 | 900 | 598 | 36 | 15 | 74,603 | 22,168 | **70.3%** | 4.92 / 5.19 | 5,523.1 / 3,076.6 | 0 / 0 / 0 | PASS |
| `repetitive_boilerplate_600` | markdown | 600 | 240 | 234 | 10 | 3 | 20,600 | 3,750 | **81.8%** | 2.10 / 2.32 | 1,079.0 / 661.1 | 0 / 1 / 0 | PASS |

Notes on observed runs:
- `large_docx_400` and `large_epub_10ch` both inspected 2 embedded PNGs (`1` decorative `16x16`
  image flagged as `decorative_small_image`, `1` content diagram with round-tripped `alt_text`).
- `large_pdf_35p` combined 30 `text_layer` pages + 5 `ocr` pages at `200` DPI, exported `1` flagged
  crop (`low_ocr_confidence`), and recorded `20` `ocr_overlay_replacement` / overflow flags with `0`
  QA errors.
- Single QA warnings on `large_epub_10ch`, `large_pdf_35p`, and `repetitive_boilerplate_600` come
  from expected pseudo-translation length/number heuristics (`0` glossary, placeholder, URL, or
  duplicate-consistency errors).

---

## 2. Strategy Ablation Across the 7-Fixture Suite

Cumulative token breakdown across all 7 fixtures (`~4 chars/token` Latin estimator, identical on
Python `3.13.17` and `3.15.2`):

| Step | Strategy Enabled | Batch Units | Wire Tokens | Glossary Tokens | Context Tokens | Prefix Tokens | Total Est. Tokens | Delta vs. Prev | Cumulative Savings |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | `baseline` | 132 | 192,687 | 43,164 | 0 | 37,092 | **272,943** | 0 | 0.00% |
| 1 | `+skip_rules` | 120 | 175,205 | 39,240 | 0 | 33,720 | **248,165** | −24,778 | **9.08%** |
| 2 | `+dedup+TM` | 107 | 155,103 | 34,989 | 0 | 30,067 | **220,159** | −28,006 | **19.34%** |
| 3 | `+relevant_only_glossary` | 107 | 155,103 | 2,557 | 0 | 30,067 | **187,727** | −32,432 | **31.22%** |
| 4 | `+structure_packing+context` | 107 | 155,103 | 2,557 | 2,797 | 30,067 | **190,524** | +2,797 | **30.20%** |
| 5 | `+compact_wire` | 83 | 117,903 | 2,210 | 2,234 | 23,323 | **145,670** | −44,854 | **46.63%** |
| 6 | `+stable_prefix` | 83 | 117,903 | 2,210 | 2,234 | 1,967 | **124,314** | −21,356 | **54.45%** |

Key takeaway: `+structure_packing+context` explicitly adds `+2,797` context tokens in step 4 so
headings, tables, and adjacent segments keep cross-batch coherence without sending redundant copies
to translate (`"do_not_translate": true`). Combining all six strategies lowers estimated tokens from
`272,943` to `124,314` (**54.45%** reduction) and cuts batch units from `132` to `83`.

---

## 3. OCR DPI Comparison (`150` vs. `200` vs. `300` DPI)

Measured on the 5 scanned A4 (`595x842 pt`) pages inside `large_pdf_35p` using `pypdfium2`
rasterization and a deterministic test `OcrEngine` (with one warmup render prior to timing; Python
`3.13.17` / `3.15.2`):

| DPI | Image Dimensions | Pixels / Page | Render Only (3.13 / 3.15 ms) | Full OCR Pipeline (3.13 / 3.15 ms) | Peak Memory (3.13 / 3.15 MB) | Deterministic Match Rate | Avg BBox Error (pt) |
|---:|---|---:|---:|---:|---:|---:|---:|
| **150** | `1240x1755` | 2,176,200 | 275.66 / 240.11 | 652.80 / 566.60 | 6.42 / 6.43 | 100.0% | 0.0750 |
| **200** | `1653x2339` | 3,866,367 | 320.01 / 310.12 | 703.43 / 644.17 | 11.25 / 11.24 | 100.0% | 0.0512 |
| **300** | `2480x3509` | 8,702,320 | 590.88 / 453.13 | 1,078.11 / 1,141.81 | 25.04 / 25.04 | 100.0% | 0.0613 |

Why these defaults were chosen:
- **`200` DPI default for `tlate ocr`:** Compared to `150` DPI, `200` DPI increases pixels per page
  by `1.78×` (`3.87 MP` vs. `2.18 MP`) for fine glyph legibility and sub-0.06 pt bounding-box scaling
  at `+44.35 ms` / `+70.01 ms` render delta across 5 pages (`11.24–11.25 MB` peak memory). Compared
  to `300` DPI, `200` DPI avoids `2.25×` higher pixel counts (`8.70 MP`) and `2.23×` higher peak
  memory (`25.04 MB` vs. `11.24–11.25 MB`).
- **`150` DPI default for `--export-crops` (`--crop-max-side 512`):** Exported review crops are
  generated **only** for segments flagged with `low_ocr_confidence` or `overflow_after_adaptive_fit`
  and downscaled to `<= 512 px` on the longest side, keeping visual spot-checks fast (`6.42 MB` peak
  render) without sending full-page images.

---

## 4. Default vs. Optional Strategies (and Why)

| Strategy | Status | Why Default or Optional |
|---|---|---|
| Streaming extraction, streaming QA, & checkpoints (`stream_extract_to`, `run_qa`, `--resume`) | **Default** | Bounds memory (`1.41–11.27 MB` peak extraction; streaming `iter_qa_chunks` & `iter_segments` in `qa`) and enables crash-safe resume with zero extra prompt complexity. |
| Conservative `skip_rules` (`classify_skip_reason`) | **Default** | Safely skips empty strings, standalone URLs/emails/paths, dates/timestamps, numbers/symbols, code identifiers, and high-confidence `already_target_language` segments (non-Latin `>= 10` letters, `>= 85%` target script, `< 10%` Latin; Latin `>= 8` words, `>= 3` & `>= 25%` target stopwords, `>= 4×` source hits) while never skipping ambiguous short strings (`"OK"`, `"Open"`). |
| Exact deduplication + append-only TM (`tlate batch`, `tm.jsonl`, `tlate apply`) | **Default** | Zero semantic risk: identical masked source segments receive identical translations and propagate cleanly during `apply`. |
| Structure-aware batching (`structure_aware=True`) | **Default** | Keeps headings with their following paragraph/table and keeps table runs atomic inside `--max-tokens`. |
| Bounded read-only context (`--context-segments 1`) | **Default** | Supplies 1 preceding segment + nearest heading (`<= 240` chars, `"do_not_translate": true`) for cross-batch coherence at low token cost (`~27` tokens/batch). |
| Static session prefix (`stable-prefix.md`) | **Default** | Generated once per session by `tlate batch` so static schema/rules do not have to be duplicated inside every `batch-NNNN.jsonl`. |
| `--wire-format compact` (`{"i","t"}`) | **Optional** | Cuts per-segment JSONL overhead in half (`6` vs. `12` est. tokens/seg); kept opt-in so self-describing `{"id","text"}` remains the default interchange schema. |
| `--glossary <glossary.md>` on `tlate batch` | **Optional** | Injects matched pairs/forbidden terms per batch (`2,210` vs. `43,164` tokens); opt-in because glossaries may be authored per project or kept only in `stable-prefix.md`. |
| `--fuzzy-tm` | **Optional** | Emits `review_required: true` fuzzy TM hints (`>= 0.85` similarity) without auto-applying; opt-in to avoid extra metadata tokens when exact TM suffices. |
| `--export-crops` (`--crop-dir`, `--crop-max-side 512`) | **Optional** | Generates PNG crops *only* for flagged low-confidence/overflow segments on demand instead of emitting extra image files on every OCR run. |
| `--budget-tokens <N>` | **Optional** | Hard cost guardrail (`exit 7`, never trims/skips/summarizes); user-supplied threshold depends on task and model budget. |
| `--context-segments 0\|2\|3` / `--no-structure-grouping` | **Optional** | Allows tuning context window depth for narrative prose vs. independent key-value UI strings. |

---

## 5. Measured vs. Expected / Unmeasured Savings

- **Measured savings (verified by `evals/run_benchmarks.py`):**
  - Token savings estimated deterministically via `tlate.memory.estimate_tokens` (`~4 chars/token`
    Latin heuristic), wire overhead accounting (`12` vs. `6` tokens/segment), exact `skip_rules` /
    dedup counts, and per-batch glossary/context sizing (`54.45%` total reduction across the
    7-fixture synthetic suite).
  - Real Python heap peak memory via `tracemalloc.get_traced_memory()` (`1.41–5.19 MB` for streaming
    text/DOCX/EPUB/SRT/JSON extraction; `6.42 / 11.23–11.25 / 25.04 MB` for 5-page OCR
    rasterization at `150 / 200 / 300` DPI).
  - Real `pypdfium2` render times and exact image dimensions (`1240x1755`, `1653x2339`, `2480x3509`).
- **Expected / unmeasured savings (NOT claimed as measured):**
  - **Vendor prompt/context caching on `stable-prefix.md`:** isolating static instructions into
    `stable-prefix.md` enables provider-agnostic prefix caching, **but actual vendor prompt-cache hit
    rates, minimum prefix token thresholds, and billing discounts are unmeasured** and vary by LLM
    provider and agent runtime.
  - **Real LLM tokenizer counts:** actual BPE/SentencePiece token counts for non-Latin scripts
    (`ja`, `zh`, `ko`, `ar`, `th`, `hi`) and dense JSON punctuation differ from the `~4 chars/token`
    Latin estimator.
  - **Real multimodal image token cost:** `--export-crops` reduces image area by cropping to flagged
    boxes and capping at `512 px`, **but image token cost depends on the model/agent; measure on
    your setup.**

---

## 6. What Remains Unoptimized or Unmeasured

1. **Real-world LLM translation fluency & accuracy:** Benchmarks use deterministic pseudo-translation;
   we have not measured human-rated fluency or semantic accuracy differences between `jsonl` vs.
   `--wire-format compact` or `--context-segments 0` vs. `1` vs. `2`.
2. **Real `tesserocr` / `RapidOCR` inference on noisy scans:** `large_pdf_35p` uses a deterministic
   test `OcrEngine` (since `tessdata` language models and system `tesseract` are absent from this
   Windows host). Real character-error rates and inference latency at `150` / `200` / `300` DPI on
   skewed, low-contrast, or multi-column scans remain unmeasured here.
3. **Multi-hundred-MB PDF write-back memory under PyMuPDF:** While `stream_extract_to`, `tlate ocr`,
   and `tlate qa` process segments/pages/chunks incrementally, `PyMuPdfEngine.apply_edits` opens and
   rewrites the target PDF document in memory via `PyMuPDF` (`[pdf]`), which can still consume
   substantial memory on very large image-heavy PDFs.
4. **Provider-specific prompt cache hit rates:** `stable-prefix.md` provides a stable prompt prefix,
   but actual cache hit rates are unmeasured and depend on agent session reuse and vendor TTL behavior.
