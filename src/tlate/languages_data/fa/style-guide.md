# Persian Target Style Guide (`fa`)

> **Status:** `draft` (`needs_native_review: true`). Rules below are baseline placeholders pending native-speaker review.

## Decisions Set Once in the Glossary
- **Register & address:** confirm formal vs. informal address and domain register in `glossary.md` before translating.
- **Terminology:** record approved domain terms in `## Glossary` and false friends in `## Forbidden translations`.
- **Untranslated entities:** list product/brand names, code symbols, and proper nouns in `## Do not translate`.

## Core Writing Rules
- Prioritize **accuracy > consistency > layout > speed**.
- Translate **meaning**, not literal word order; adapt idioms to read naturally in Persian.
- Preserve protected tokens (`⟦P1⟧`, `⟦S1⟧...⟦/S1⟧`), placeholders (`{name}`, `%s`), URLs, and inline markup verbatim.

## Typography, Numbers, and Dates
- **Script:** `arabic` (`rtl=true`)
- **Quotation marks:** `«...»` (secondary `“...”`)
- **Punctuation spacing:** `rtl_bidi_punct`
- **Numbers:** decimal `.`, thousands `,`
- **Date format:** `D MMMM YYYY` | **Time:** `HH:mm`
- **Currency:** `target locale currency placement`

## RTL & Bidirectional Safety
- Target script is RTL (`rtl: true`). Preserve `dir="rtl"` / `w:bidi` metadata and visually inspect mixed LTR tokens (URLs, placeholders, numbers).

## Consistency & Subtitles
- Keep section headings and internal cross-references synchronized across the document.
- Subtitle limits: max 2 lines, `42` chars/line, `17` chars/sec.
