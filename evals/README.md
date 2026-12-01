# Evaluation Suite (`evals/`)

Deterministic evaluation suite containing **23 cases** across all supported formats, multi-language
pairs (`id -> en`, `en -> ja` CJK, `en -> ar` RTL), the hybrid OCR pipeline (`pypdfium2` +
deterministic test `OcrEngine`), and glossary guard tests. The suite uses **pseudo-translations** and
deterministic translation samples to verify layout safety, structural integrity, language tags, and
QA checks — **not** LLM translation fluency or semantic accuracy.

## How to re-run

```bash
python evals/run_evals.py
# Optional: save JSON report
python evals/run_evals.py --json eval-results.json
```

Requires `[dev,pdf]` extras so DOCX/PPTX/XLSX/PDF/OCR cases run (`pypdfium2` is included in `[dev]`).
Actual execution results are recorded in [docs/evals.md](../docs/evals.md).
