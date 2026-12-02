# Architecture of `tlate`

## Design principles
1. **Separation of concerns:** the AI agent/model only translates text; deterministic Python code
   handles parsing, project discovery, patch sync, hybrid OCR, token protection, format rewriting,
   visual comparison, and Smart QA checks.
2. **Centralized safety invariants:** all file writes go through `tlate.safety.write_new_bytes`
   (`open(..., "xb")`). Format handlers never write directly to disk — they only return new
   `bytes`.
3. **Minimal and isolated dependencies:** 30+ document, web, mobile, config, tabular, and game
   handlers (plus `tlate.toml` loading via `tomllib`) use the Python stdlib only.
   `lxml`, `PyYAML`, `Pillow`, `pypdfium2`, `tesserocr`, and `PyMuPDF` are lazy-imported
   through optional extras. Third-party format plugins are discovered dynamically via Python entry
   points (`group="tlate.formats"`).

## Data flow diagram

```mermaid
flowchart TD
  SRC["Source file (read-only)"] --> SAFE["safety.py<br/>check_access + SHA-256"]
  SAFE --> REG["formats/__init__.py / ocr/<br/>handler_for_path() or run_ocr()"]
  REG --> EXT["Handler.extract() / OcrEngine"]
  EXT --> PROT["protect.py<br/>mask -> ⟦P1⟧"]
  PROT --> SEG["work/segments.jsonl<br/>+ segments.meta.json"]
  SEG --> BAT["memory.py<br/>batching + TM (per language)"]
  BAT --> LLM["Model / Agent"]
  LLM --> TR["work/translations/*.jsonl"]
  TR --> VAL["pipeline.py<br/>check_tokens + SHA-256"]
  VAL --> REN["Handler.render() -> bytes"]
  REN --> OUT["write_new_bytes (xb)<br/>output/<name>_<LANG>.<ext>"]
```

## Segment contract (`tlate/segments@1`)

Each line in `work/segments.jsonl` is a JSON object:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Stable identifier unique within a single file (e.g., `md0001`, `dx0012`, `pdf0003`, `ocr0001`) |
| `type` | string | Unit type (`paragraph`, `heading`, `list_item`, `table_cell`, `cue`, `string`, `attr`, `block`, …) |
| `text` | string | Source text masked with tokens such as `⟦P1⟧` or `⟦S1⟧…⟦/S1⟧` |
| `style` | object | Style/context hints (heading level, cue duration, PDF font/size, OCR metadata `ocr_source`/`ocr_confidence`/`review_flags`) |
| `loc` | object | Exact location in the source file (character offset, XML part + index, page + `bbox`) |
| `protect` | object | Token-to-literal map (`{"⟦P1⟧": "{name}"}`) restored during `apply` |
| `status` | string | `pending` (must be translated) or `skip` (no translatable letters) |
| `source_lang` / `target_lang` | string *(optional)* | Normalized BCP-47 language code (e.g., `auto`, `en`, `id`, `ja`, `ar`) |

The companion file `segments.meta.json` stores `schema`, `format`, `mode` (`"single"` or
`"project"`), `files` (for multi-file projects), `encoding` (when non-UTF-8), `source_path`,
`source_sha256`, `source_language`, `target_language`, and OCR metadata (`ocr_engine`, `page_modes`,
`low_confidence_segments`) when produced by `tlate ocr`. During `apply`, source hashes are
re-verified so segments are never applied to a modified file.

## Engine, project & plugin layers

- **`config.py` & `project.py` & `sync.py`:** load `tlate.toml` presets/rules via stdlib `tomllib`,
  discover multi-file directories into one unified `work/segments.jsonl` + shared `glossary.md` /
  `voice-bible.md` / `work/tm.jsonl` with mirrored `output/` trees, and perform 2-way/3-way patch
  seeding (`tlate sync` / `extract --existing-target`).
- **`formats/__init__.py` plugin registry:** loads 30+ built-in format handlers and discovers
  third-party `FormatHandler` plugins via `importlib.metadata.entry_points(group="tlate.formats")`
  (built-in handler names remain protected).
- **`PdfEngine` ([src/tlate/pdf/__init__.py](../src/tlate/pdf/__init__.py)):** `PdfHandler` communicates
  exclusively through this interface so the default PDF backend (`PyMuPdfEngine`, `[pdf]` extra) can
  be swapped via `register_engine()` or `TLATE_PDF_ENGINE`
  without changing the segment contract or CLI.
- **`OcrEngine` ([src/tlate/ocr/engines.py](../src/tlate/ocr/engines.py)):** the `tlate ocr` pipeline
  uses `pypdfium2` (without PyMuPDF) to inspect the text layer and rasterize pages, then invokes the
  registered `OcrEngine` (`tesserocr`, `tesseract`, `rapidocr`, or a custom engine via
  `register_ocr_engine()` / `TLATE_OCR_ENGINE`).

## CLI exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Check failed (`qa` found errors / `verify` detected modifications) |
| `2` | CLI argument error (including invalid `--from`/`--to` language codes) |
| `3` | Input error (missing file, unsupported/corrupted format) |
| `4` | Safety refusal (would overwrite file, source changed, encrypted/DRM input, archive/limit violation) |
| `5` | Optional dependency not installed |
| `6` | Validation error (incomplete segments, corrupted/missing `⟦Pn⟧` tokens, unencodable target characters) |
| `7` | Token budget exceeded (`--budget-tokens` tripped without trimming) |
