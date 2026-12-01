# Chinese (Traditional) Target Style Guide (`zh-Hant`)

> **Status:** `draft` (`needs_native_review: true`). Rules below are baseline placeholders pending native-speaker review.

## Decisions Set Once in the Glossary
- **Register & address:** confirm formal vs. informal address and domain register in `glossary.md` before translating.
- **Terminology:** record approved domain terms in `## Glossary` and false friends in `## Forbidden translations`.
- **Untranslated entities:** list product/brand names, code symbols, and proper nouns in `## Do not translate`.

## Core Writing Rules
- Prioritize **accuracy > consistency > layout > speed**.
- Translate **meaning**, not literal word order; adapt idioms to read naturally in Chinese (Traditional).
- Preserve protected tokens (`⟦P1⟧`, `⟦S1⟧...⟦/S1⟧`), placeholders (`{name}`, `%s`), URLs, and inline markup verbatim.

## Typography, Numbers, and Dates
- **Script:** `cjk` (`rtl=false`)
- **Quotation marks:** `「...」` (secondary `『...』`)
- **Punctuation spacing:** `fullwidth_no_space`
- **Numbers:** decimal `.`, thousands `,`
- **Date format:** `YYYY年M月D日` | **Time:** `HH:mm`
- **Currency:** `NT$1,000`

## No-Space Script & Line Breaking
- Do not insert spurious ASCII spaces between target script characters; keep spaces around embedded ASCII/code tokens consistent with house style.

## Consistency & Subtitles
- Keep section headings and internal cross-references synchronized across the document.
- Subtitle limits: max 2 lines, `18` chars/line, `12` chars/sec.
