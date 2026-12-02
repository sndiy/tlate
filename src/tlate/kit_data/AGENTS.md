# AGENTS.md — `tlate` Multi-Language Document Translation Rules (Single Source of Truth)

Applies to ALL tasks translating documents or files between any language pair (`--from` / `--to`, e.g.,
`en -> id`, `id -> en`, `en -> ja`, `en -> ar`), regardless of format (PDF, scanned PDFs via
`tlate ocr`, DOCX, PPTX, XLSX, EPUB, HTML, MD/TXT, SRT/VTT, JSON/YAML/PO/ARB/Android XML, and others).
The default source language is `auto`, while `--to <tgt>` is **required** (no default target language).
Target-language conventions come from `languages/<tgt>/pack.json` and
`languages/<tgt>/style-guide.md`, or `skills/tlate/references/style-guides/default.md` in generic
BCP-47 fallback mode. For step-by-step details, read `skills/tlate/SKILL.md`. Other runtime-specific
instruction files (`CLAUDE.md`, `GEMINI.md`, `.cursor/rules/tlate.mdc`,
`.github/copilot-instructions.md`) are thin pointers to this file.

## A. Hard Rules (Must Never Be Violated)
1. **Never overwrite, replace, or delete** source files or previous outputs. Write all outputs to a
   NEW folder: `tlate-output/<name>_<LANG>_<timestamp>/` (create with
   `tlate init <file> --from <src> --to <tgt>`).
2. Work only on copies inside the result folder. The model **ONLY** translates segment text; use the
   `tlate` CLI for inspection, extraction (`extract` or `ocr`), rewriting, visual comparison, and QA.
   After completion, run `tlate verify <result_folder>` to prove the source file is unchanged
   (SHA-256 hash verification).
3. **Do not invent or omit content.** Every pending source segment must have a translation; **never
   skip, truncate, or summarize content to save tokens** (even when `--budget-tokens` is set or
   exceeded), and never add or embellish content. For scanned PDFs, the OCR segments produced by
   `tlate ocr` in `segments.jsonl` (not page images alone) are the source of truth. When uncertain of
   meaning, mark `[?]` in `reports/review_list.md`.
4. **Never claim "error-free".** Honestly report what was checked, what passed, what was **NOT
   deterministically checked** (`draft` pack `known_gaps` / missing Hunspell dictionary, or `generic`
   BCP-47 fallback mode where language-specific stopwords, typography/quotation/spacing checks,
   spellcheck, pair-specific expansion bounds, and target style-guide checks are skipped), and what
   remains uncertain (`reports/QA_report.md`, plus OCR and layout limitations). For legal-looking or
   signed content, explicitly state that the output is **not a certified/sworn translation**.
5. **Rights, privacy, and explicit user consent.** Only translate files the user is authorized to
   use. Never remove DRM or bypass passwords; if a file is encrypted (`encrypted_open`) or
   DRM-protected (`drm`, exit code `4`), **STOP** and report it. **You MUST request explicit user
   consent BEFORE:**
   - Processing **`signed`** files (`--allow-signed`; warn that the original signature becomes
     invalid, is stripped/neutralized in the output, recorded in `reports/provenance.json`, and the
     output is **not a certified/sworn translation**).
   - Processing **`edit_restricted`** files (`--allow-edit-restricted`; confirm authorization; OOXML
     protection XML is preserved untouched, while `tlate apply` refuses edit-restricted PDFs).
   - Processing **sensitive or confidential content** (explicitly warn the user that segment text
     sent to the user's chosen AI model **leaves the local machine**).
   - Making any **network access**, external API calls, or downloading **OCR models / `tessdata` /
     extra packages** (`pip install` extras, `tlate[ocr]` `tesserocr` / `tessdata` language data
     downloads, or online searches).
   - Writing or modifying any file **outside the working/result folder** (`<result>/` or the
     designated target workspace).
   - Running any `git` command or touching `.git/`.
6. **Do not translate**: code, variable/key/ID names, URLs, email addresses, file paths, tags/markup,
   placeholders (`{x}`, `{{x}}`, `%s`, `%1$s`, tokens `⟦P1⟧`, `⟦S1⟧`), names of people/brands/
   products/work titles, formulas, and raw numbers.
7. **Adaptive layout must preserve document structure.** Keep the same number of pages/slides/
   sheets by default (`--allow-extra-pages` is strictly opt-in for overflowing trailing PDF text) and
   preserve PDF visual hierarchy (`title > heading > subheading > body > caption >= footnote`). For
   PDFs (both text-layer and `tlate ocr` blocks), follow the 5-step adaptive fitting order with
   per-role harmonization (`line-height tightening -> bounded per-role shrink (0.75x title / 0.70x
   other roles, 7.0pt body floor) -> role harmonization -> collision-free expansion -> unclipped
   fallback`) and **FLAG** overflows (`overflow_after_adaptive_fit`); never truncate text or enlarge
   shorter translations beyond source font size. For RTL target languages (`ar`, `he`, `fa`, `ur`),
   visually inspect text direction (`dir="rtl"`, `w:bidi`) and mixed LTR token ordering.

## B. Mandatory Workflow (Stop at Approval Checkpoints)
0. **Init, inventory & extraction/OCR** (`tlate init --from --to`, `tlate inspect` — check
   protection status and `risky_layouts` for `multi_column`, `text_over_image`,
   `rotated_or_vertical_text`, `form_fields`, and `fixed_table_cells`, then `tlate extract` or
   `tlate ocr --overlays` — plus optional `--export-crops` for flagged low-confidence/overflow
   segments only; both support `--resume`) → read `cost_preview` (`segments_total`,
   `segments_pending`, `skipped_by_reason`, `estimated_input_tokens`, `estimated_output_tokens`,
   `estimated_batches`; `--budget-tokens` triggers exit code `7` if exceeded: **STOP and ask the
   user**; never skip, truncate, or summarize segments to save tokens) →
1. **Glossary + Voice Bible + style** (`tlate glossary-scan --from --to`, `glossary.md`,
   `voice-bible.md` separated by default or combined inside `glossary.md` where `voice-bible.md`
   takes precedence, `tlate lang check`, and `languages/<tgt>/style-guide.md` or
   `skills/tlate/references/style-guides/default.md`, surfacing `draft`/`generic` gaps) → *STOP, wait for approval* →
2. **Pilot** (`tlate pilot <result>/work/segments.jsonl` for cross-document & speaker-diverse
   sampling + Adaptive 2-Pass Polish + `tlate apply --allow-partial` + `tlate compare`, reporting
   back-translation glosses, voice rationale, `risky_layouts`, `role_changes`,
   `overflow_after_adaptive_fit`, and `cost_preview`) → *STOP, wait for approval* →
3. **Full translation** (`tlate batch` with `--glossary` and `--voice-bible` / auto-detected
   `voice-bible.md`, load `<result>/work/stable-prefix.md` or `work/batches/.../stable-prefix.md`
   **once per session** and keep it identical across batches, apply Adaptive 2-Pass Translation
   Protocol per `skills/tlate/references/voice-and-quality.md`, maintain rolling
   `work/context-summary.md` + living glossary for long projects, translate in resumable batches with
   checkpoints & TM, `tlate apply` — or `tlate apply --allow-extra-pages` only if opted in; for
   very large documents, work in sections with partial `apply`/`qa`/`compare` per section and
   resume via `tlate batch` / `--resume`) →
4. **QA** (`tlate qa --from --to --result <result> --review-csv <result>/reports/review_sheet.csv`
   or `tlate review-sheet` + inspect `language_pack_status`/`unchecked_rules`, `role_changes`, and
   `review_flags` including `low_ocr_confidence`, `ocr_overlay_replacement`, RTL,
   `overflow_after_adaptive_fit`, cropped low-confidence/overflow PNGs via `--export-crops`,
   `tlate compare` sample, and `skills/tlate/references/qa-checklist.md`) →
5. **Final report & verification** (`tlate verify`, plus `reports/provenance.json` when
   `--allow-signed` was used and explicit `"not a certified/sworn translation"` notice on
   legal-looking or signed content).

## C. Language Quality
- Follow the target language pack (`languages/<tgt>/pack.json` and `languages/<tgt>/style-guide.md`,
  or `skills/tlate/references/style-guides/default.md` for universal/generic BCP-47 calibration;
  check pack status with `tlate lang check`, and warn the user whenever `status` is `draft` or
  `generic` about which checks were not deterministically enforced).
- Be consistent: one term = one equivalent throughout the document; follow the approved `glossary.md`
  and `voice-bible.md` (and update `work/context-summary.md` across long sections).
- Use the Adaptive 2-Pass Translation Protocol (`skills/tlate/references/voice-and-quality.md`):
  mandatory Draft -> Native Grammar & Voice Polish for Pilot, dialogue, narrative/creative prose,
  game scripts, subtitles, editorial text, and long paragraphs; 1-pass + quick check for short
  technical labels/table cells.
- Watch for false friends and contextual mistranslations; choose the meaning that fits the document
  domain.
- Keep register, formality/address, character voice, and number/date/currency formatting consistent
  with `voice-bible.md` and target locale conventions throughout the document.

## D. Reporting
Completion requires: output file(s) in `output/`, `glossary.md` (and `voice-bible.md` when used),
`reports/QA_report.md`, `reports/review_sheet.csv` (when generated), `reports/provenance.json` (when
`--allow-signed` was used), a list of pages/segments requiring manual review (including
`risky_layouts`, `role_changes`, and `overflow_after_adaptive_fit`), a list of untranslated elements
(e.g., text inside images, form widget values, index/bibliography), honest reporting of
`draft`/`generic` unchecked rules and lower layout fidelity (e.g., OCR PDFs and Arabic ToUnicode
CMap artifacts), and an explicit `"not a certified/sworn translation"` notice for legal-looking or
signed documents.

## E. User Communication Style
Be concise, direct, and honest. Do not ask about details that can be inferred from files or context.
Only ask about decisions that affect the output, explicit approval at workflow checkpoints, or
consent before `signed`/`edit_restricted` processing, sensitive content leaving the machine,
downloads/`tessdata`/network access, or writes outside the workspace.

## F. Git Rules (Applies to All Agents)
1. **Never touch Git or run any `git` command unless the user explicitly permits it.** Do not run
   any `git` command — neither state-changing commands (`init`, `clone`, `add`, `commit`, `branch`,
   `checkout`, `switch`, `merge`, `rebase`, `reset`, `stash`, `tag`, `push`, `pull`, `fetch`,
   `remote`, `clean`, `pre-commit install`, and the like) nor inspection commands (`git status`,
   `git diff`, `git log`, `git check-ignore`), and never modify `.git/` without explicit user
   permission. The repository owner operates Git.
2. **Do not create a Git repository yourself.** If no `.git` folder exists, leave it as is.
3. **`.gitignore` may be created or updated** whenever new temporary/build/cache files appear, while
   continuing to block source documents and translation outputs and keeping self-authored test
   fixtures and demo assets tracked (`!tests/fixtures/**`, `!docs/demo/**`).
4. At the end of each development checkpoint, record a **"Suggested commit"** section in
   `docs/PROGRESS.md` (list of changed files + one Conventional Commits message suggestion).

## G. Versioning & Release Notification Rules (Applies to All Agents)
1. **Bump the version whenever repository code, tests, rules, skills, or packaged metadata change**
   using Semantic Versioning (`MAJOR.MINOR.PATCH`):
   - **PATCH (`X.Y.Z+1`)**: bug fixes, CI/test fixes, rule or documentation updates shipped in the
     package, or internal refactors without new user-facing features.
   - **MINOR (`X.Y+1.0`)**: new backwards-compatible features, formats, CLI options/commands,
     language packs, or workflow capabilities.
   - **MAJOR (`X+1.0.0`)**: breaking CLI, API, `tlate/segments@1` schema, or compatibility changes
     (or `1.0.0` stable release).
2. **Keep all version declarations in sync** in the same change set:
   - `pyproject.toml` (`[project].version`)
   - `src/tlate/__init__.py` (`__version__`)
   - `CITATION.cff` (`version`)
   - `README.md` (title heading `# tlate (\`<version>\`)`)
   - `CHANGELOG.md` (add or update the corresponding `[<version>]` entry)
3. **Always notify the user at the end of the chat** whenever the version changes, clearly stating
   the old version, new version, bump type (`patch` / `minor` / `major`), and a brief reason.
