# English Target Style Guide (`en`)

> **Status:** `draft` (awaiting owner/maintainer verification).

## Decisions Set Once in the Glossary
- **Locale variant:** choose US English (`en-US`) or UK English (`en-GB`) up front and keep spelling consistent (*color/colour*, *analyze/analyse*, *center/centre*).
- **Register & tone:** match the source domain (formal legal/academic, concise technical documentation, or conversational tutorial/marketing).
- **Pronouns & address:** use direct second person (`you`) for manuals and UI; avoid abrupt shifts between `you`, `one`, and `the user`.

## Core Writing Rules
- Prefer clear active voice over literal passive calques (*"it is done by..."*).
- Break overly long sentences into natural English clauses without dropping qualifiers.
- Translate **meaning**, not word-for-word: replace idioms with natural English equivalents and keep speaker names/citations intact.
- Preserve technical identifiers, code tokens, placeholders (`{name}`, `%s`, `⟦P1⟧`), and URLs verbatim.
- Watch for false friends and translationese when translating from Indonesian or European sources (e.g., Indonesian *aktual* != English *actual*; *sosialisasi* != *socialization* in policy contexts, prefer *outreach* / *rollout*).

## Numbers, Dates, Typography, and Units
- Use comma thousands and dot decimals: `1,250.50`. Currency: `$79.99` or source currency (`IDR 1,000,000` / `Rp1,000,000`).
- Dates: `November 25, 2026` (US) or `25 November 2026` (UK), consistent throughout.
- Quotation marks: curly double quotes `“...”` (or consistent straight quotes in code-adjacent technical markdown).
- Keep SI units (`km`, `kg`) and never alter numbers inside code, formulas, or raw data tables unless requested.

## Consistency & Subtitles
- One term = one translation; update cross-references ("see Chapter 5") when headings change.
- Default subtitle limits: max 2 lines, `42` chars/line, `17` chars/sec.
