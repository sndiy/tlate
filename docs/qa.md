# Quality Assurance (QA)

QA in `tlate` has **two distinct layers**:
1. **Deterministic automated QA layer (`tlate qa`):** fast, reproducible heuristic and structural checks across source and translated outputs.
2. **Human review layer (`--review-csv` / `tlate review-sheet` + `tlate compare`):** structured sampling, visual inspection, and 5-dimension linguistic scoring by a human reviewer.

**Passing automated QA does not guarantee a translation is error-free.** Automated checks cannot measure semantic accuracy, idiomatic fluency, register appropriateness, or visual layout fidelity on non-PDF formats.

## 1. Deterministic Automated QA Layer (`tlate qa`)

```bash
tlate qa source.docx output_JA.docx \
  --result tlate-output/<project> \
  --from en --to ja \
  --glossary tlate-output/<project>/glossary.md \
  --voice-bible tlate-output/<project>/voice-bible.md \
  --report tlate-output/<project>/reports/QA_report.md \
  --review-csv tlate-output/<project>/reports/review_sheet.csv
```

For multi-file projects, pass `--result <project_folder>` (or `SOURCE_DIR TARGET_DIR`) to run per-file checks across all mirrored files plus cross-file duplicate, constraint, and voice checks.

Checks performed (streamed incrementally across chunks and `segments.jsonl` for bounded memory):
1. **Structural unit count**: pages (PDF), slides (PPTX), sheets (XLSX), cues (SRT/VTT/ASS), messages (PO), XHTML documents (EPUB).
2. **Numbers**: compares numeric token sets (ignoring differences in thousand/decimal separators).
3. **Placeholders & tags**: `{x}`, `{{x}}`, `%s`, `%1$s`, `{0:N2}`, RPG Maker codes (`\C[n]`, `\N[n]`), BBCode/Unity/Ren'Py tags, web template tags (`{% ... %}`), HTML/XML tags.
4. **URLs**: ensures no source URL is missing or altered.
5. **Glossary**: forbidden translations → ERROR; source terms without a matching target equivalent → WARNING (with script-aware matching across both space-delimited Latin and no-space scripts such as CJK, Thai, Lao, Khmer, Myanmar, and Tibetan).
6. **Duplicate segment consistency (single-file & cross-file)**: detects identical normalized masked source segments mapped to different non-empty translations across a document or project folder.
7. **Segment constraints (`max_chars` / `max_lines` / `max_bytes`)**: validates translated segments against per-segment style limits (e.g., CSV `max_chars` columns) or `tlate.toml` constraints, accurately checking byte lengths and encodability under `--encoding` (e.g., `shift_jis`, `utf-16-le`, `utf-8`).
8. **Light Voice & Register consistency (`--voice-bible` / combined `glossary.md`)**: checks translated segments against speaker-specific (`style.speaker`) and global avoided terms declared in `voice-bible.md` without noisy false positives on general prose descriptions.
9. **Cross-language CLDR / Gettext plural category validation**: checks PO (`msgstr[0..N-1]` matching target `nplurals`), Flutter ARB (`{..., plural, ...}` ICU categories), Android XML (`<plurals><item quantity="...">`), and Apple XCStrings (`variations.plural`) against target CLDR plural categories (e.g., `other` for `ja`/`id`/`zh`, `one`/`other` for `en`/`de`, `one`/`few`/`many`/`other` for `ru`/`pl`, `zero`/`one`/`two`/`few`/`many`/`other` for `ar`).
10. **Leftover source text**: heuristic detection of lines still dominated by source-language stopwords or ASCII Latin blocks in non-Latin targets (such as `ja`, `zh`, `ko`, `ar`).
11. **Adaptive length ratio**: `expansion_bounds(src_lang, tgt_lang)` adapts thresholds to the language pair (e.g., `0.75–1.60` for `en -> id`, `0.60–1.35` for `id -> en`, `0.20–1.00` for `en -> ja` CJK, `0.55–1.50` for RTL targets) on documents > 200 characters.
12. **RTL & typography checks**: for RTL target languages (`ar`, `he`, `fa`, `ur`), verifies RTL script characters and emits a manual bidi/RTL reminder; also runs deterministic pack typography checks (quotes, CJK punctuation/width, French spacing).
13. **Format-specific QA**: JSON/YAML/Android XML structural validity, subtitle timestamp integrity & reading speed matching the target script (max 2 lines; **18 chars/line & ≤ 12 chars/sec** for CJK such as `ja`/`zh`/`ko`; **42 chars/line & ≤ 17 chars/sec** for Latin/other scripts).
14. **Spelling (optional)**: runs when `hunspell` and the target language's `hunspell_dict` dictionary (e.g., `id_ID`, `en_US`) are installed on the system.

Add `--strict` to make warnings also exit with code `1`.

## 2. Visual Comparison (`tlate compare`)

```bash
tlate compare source.pdf output_ID.pdf --out reports/page1.png --pages 1
```

- For PDFs, produces a side-by-side render of the original vs. translated page.
- For non-PDF formats, produces extracted-text panels (explicitly labeled as not being a layout render).

## 3. Human Review Layer

### CSV Review Sheet (`--review-csv` / `tlate review-sheet`)

Generate a deterministic RFC 4180 CSV review template (exclusive write, never overwrites) directly from `tlate qa --review-csv <path>` or standalone:

```bash
tlate review-sheet --result tlate-output/<project> --out tlate-output/<project>/reports/review_sheet.csv
```

Columns populated in `review_sheet.csv`:
- `segment_id`, `location`, `source`, `translation`, `review_flags`
- `accuracy_1_5`, `fluency_1_5`, `terminology_1_5`, `register_1_5`, `formatting_1_5`, `reviewer_notes`

### 5-Dimension Human Review Rubric (`1–5` Scale)

Score each reviewed segment from `1` (unacceptable) to `5` (publication-ready):

| Score | Accuracy | Fluency | Terminology | Register | Formatting |
|---|---|---|---|---|---|
| **5** | Complete, faithful meaning; zero omissions/additions | Natural, idiomatic target prose | 100% compliant with `glossary.md` & domain terms | Exact match to target audience/formality guide | Placeholders, tags, numbers, punctuation, layout intact |
| **4** | Accurate meaning; minor nuance shift only | Smooth; slight stiffness | Minor non-glossary term variation | Consistent register with tiny tone slips | Minor spacing/punctuation nit; zero broken tokens |
| **3** | Core idea preserved; minor omission or ambiguity | Understandable but noticeably literal/awkward | Inconsistent non-critical term; no forbidden terms | Mixed formality/pronouns in 1–2 places | Minor wrapping/overflow warning; content readable |
| **2** | Noticeable mistranslation, distortion, or omission | Disfluent; hard to read | Wrong domain term or glossary mismatch | Wrong register/formality for document type | Broken list/table layout or severe overflow/clipping |
| **1** | Unintelligible, hallucinated, or opposite meaning | Broken grammar / untranslated source leftovers | Forbidden translation used or critical term broken | Completely inappropriate register | Missing/corrupted placeholder, tag, URL, or number |

Any dimension scored `<= 3` should be documented in `reviewer_notes` and fixed before final sign-off; any `1` or `2` is a release blocker.

### Sampling Guide

1. **100% of `review_flags`:** inspect every segment carrying `low_ocr_confidence`, `ocr_overlay_replacement`, `overflow_after_adaptive_fit`, `oversized_segment`, `rotated_or_vertical_text`, `fuzzy_tm_suggestion`, or `missing_translation` (plus any RTL/bidi pages).
2. **10% stratified sample:** inspect at least `10%` of remaining segments (minimum `10` segments) stratified evenly across the **beginning**, **middle**, and **end** thirds of the document.

### Manual Verification Methods

- **Manual back-translation sampling:** take the stratified 10% sample across sections, translate the target segments independently back into the source language (without peeking at the source), and compare against the original source segments to expose hidden meaning drift, dropped negations, or subtle additions.
- **Manual MT-comparison method (optional sanity check):** for ambiguous passages, compare your human/agent rendering against a reference machine-translation output to spot omitted clauses or false friends.
  > **Confidentiality Warning:** **Never paste or send confidential, proprietary, or sensitive documents to third-party machine-translation services.** Use offline/authorized environments only, or skip external MT comparison entirely for restricted materials.

See [skills/tlate/references/qa-checklist.md](../skills/tlate/references/qa-checklist.md) for the full pre-delivery checklist and finish with `tlate verify <result_folder>`.
