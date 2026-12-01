# Portuguese (Brazil) Target Style Guide (`pt-BR`)

> **Status:** `draft` (`needs_native_review: true`). Rules below are baseline placeholders pending native-speaker review.

## Decisions Set Once in the Glossary
- **Register & address:** confirm formal vs. informal address and domain register in `glossary.md` before translating.
- **Terminology:** record approved domain terms in `## Glossary` and false friends in `## Forbidden translations`.
- **Untranslated entities:** list product/brand names, code symbols, and proper nouns in `## Do not translate`.

## Core Writing Rules
- Prioritize **accuracy > consistency > layout > speed**.
- Translate **meaning**, not literal word order; adapt idioms to read naturally in Portuguese (Brazil).
- Preserve protected tokens (`⟦P1⟧`, `⟦S1⟧...⟦/S1⟧`), placeholders (`{name}`, `%s`), URLs, and inline markup verbatim.

## Typography, Numbers, and Dates
- **Script:** `latin` (`rtl=false`)
- **Quotation marks:** `“...”` (secondary `‘...’`)
- **Punctuation spacing:** `no_space_before_punct`
- **Numbers:** decimal `,`, thousands `.`
- **Date format:** `D MMMM YYYY` | **Time:** `HH:mm`
- **Currency:** `target locale currency placement`

## Consistency & Subtitles
- Keep section headings and internal cross-references synchronized across the document.
- Subtitle limits: max 2 lines, `42` chars/line, `17` chars/sec.
