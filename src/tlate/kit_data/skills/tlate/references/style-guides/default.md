# Default Multi-Language Style Guide (`default`)

Use this guide when translating into any target language that does not yet have a dedicated
language pack under `languages/<bcp47>/`.

## Decisions set once in the glossary
- **Target locale & script:** confirm the exact BCP-47 target code (e.g. `es`, `fr`, `de`, `pt-BR`,
  `zh-Hans`, `ko`, `ru`, `vi`) and register (formal vs informal address) before translating.
- **Untranslated entities:** list product names, brand names, proper nouns, code symbols, and
  domain acronyms in the `## Do not translate` section of `glossary.md`.
- **Terminology:** record key terms in `## Glossary` (`| Source | Target | Notes |`) and list
  common mistranslations / false friends in `## Forbidden translations`.

## Core translation principles
- Prioritize **accuracy > consistency > layout > speed**.
- Translate **meaning**, not literal word order; adapt idioms and break or merge clauses to read
  naturally in the target language.
- Preserve every protected token (`⟦P1⟧`, `⟦S1⟧...⟦/S1⟧`), placeholder (`{var}`, `%s`), URL,
  and inline markup tag verbatim.
- Respect format-specific length constraints (PPTX slides, PDF boxes, UI strings, subtitles).

## Numbers, dates, units, and QA
- Follow target-locale conventions for decimal/thousands separators, currency placement, and dates,
  while leaving numbers inside code, formulas, and raw data tables unchanged.
- Sync translated headings with all internal cross-references.
- Run `qa --from <src> --to <tgt>` and manually inspect layout, script rendering (especially CJK
  and RTL scripts), and a random 10% sample.
