# Troubleshooting

## Exit code `4` — Safety refusal
- **`output already exists, refusing to overwrite`**: the target output file already exists. Choose a
  new output path or run `tlate apply --result <folder>` so a unique filename suffix (`-2`, `-3`, …)
  is generated automatically.
- **`source file differs ... (SHA-256 mismatch)`**: the source file changed after `extract` or `ocr`.
  Re-run `init` and `extract`/`ocr` in a new result folder.
- **`encrypted` / `OLE container` / `DRM`**: the file is password-protected or DRM-encumbered. `tlate`
  never removes passwords or DRM; use an unencrypted copy that you are authorized to process.

## Exit code `5` — Optional dependency not installed
Install the optional extra requested by the error message:
- DOCX/PPTX/XLSX → `pip install "tlate[office]"` (or `pip install -e ".[office]"` from source)
- YAML → `pip install "tlate[yaml]"`
- `compare` → `pip install "tlate[compare]"`
- OCR (`pypdfium2` + `Pillow` + `tesserocr`) → `pip install "tlate[ocr]"` (plus local `tessdata` via `TLATE_TESSDATA_DIR` / `TESSDATA_PREFIX`)
- PDF rewriting → `pip install "tlate[pdf]"`

### Missing `tessdata` (`<lang>.traineddata`) for `tlate ocr`
`tesserocr` wheels include the Tesseract engine library, not language models. Point `TLATE_TESSDATA_DIR`
or `TESSDATA_PREFIX` at a local `tessdata` directory, or ask the user for explicit consent before
downloading `tessdata_fast` (`Apache-2.0`). Alternatively, if the `tesseract` CLI binary is installed
on `PATH`, pass `--engine tesseract`.

## Exit code `6` — Segment / token validation failed
- **`segment(s) have no translation`**: one or more `pending` segments have no translation. Complete
  the remaining batches or pass `--allow-partial` (for pilots only; untranslated segments remain in
  the source language).
- **`missing tokens` / `unexpected/duplicated tokens`**: the model deleted, altered, or duplicated
  protective tokens such as `⟦P1⟧` or `⟦S1⟧`. Fix the affected segment line(s) in
  `work/translations/*.jsonl`.

## PDF text does not fit (`overflow_after_adaptive_fit`)
Text is never truncated; the adaptive layout engine tightens line height, adjusts font size down to
the role minimum, harmonizes across the document, and expands into available whitespace before
falling back to unclipped placement (`overflow_after_adaptive_fit` in `review_flags`, or appended
continuation pages when `--allow-extra-pages` is passed). Render the affected page with
`tlate compare --pages <N>` and tighten the translation if needed.
