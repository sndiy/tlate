# Universal Language Calibration Guide (`default`)

Use this guide whenever translating into any target language — both as a universal foundation
alongside `languages/<bcp47>/style-guide.md` and as the primary calibration framework for regional,
low-resource, or custom BCP-47 languages without a dedicated pack.

## 1. Script, Directionality & Segmentation
- **Confirm exact BCP-47 locale and script:** record the full tag (e.g. `es-419`, `pt-BR`, `zh-Hans`,
  `zh-Hant`, `sr-Cyrl`, `ks-Arab`, `jv`, `su`) in `glossary.md` and `voice-bible.md` (`## Linguistic Brief`).
- **Directionality (LTR / RTL / BiDi):** for RTL scripts (`ar`, `he`, `fa`, `ur`, `sd`, `ps`, `ug`),
  verify `dir="rtl"` / `w:bidi`, punctuation mirroring, and mixed LTR spans (URLs, code, numbers,
  `⟦P1⟧` placeholders) in visual previews.
- **No-space & complex scripts:** for Japanese, Chinese, Thai, Lao, Khmer, Myanmar, and Tibetan,
  respect natural line-break/word-break boundaries, full-width vs half-width punctuation, and never
  split multi-character compounds awkwardly. Verify target font availability for PDFs.
- **Unicode normalization:** write clean UTF-8 (NFC unless the target orthography requires NFD) and
  preserve diacritics, tone marks, and combining characters accurately.

## 2. Register, Formality, Honorifics & Pronouns
- **Lock register upfront:** decide formal, polite-neutral, or casual register in `glossary.md` and
  `voice-bible.md` before translating any batch.
- **Address & pronoun systems:** explicitly map T/V distinctions (e.g., *tu/vous*, *du/Sie*,
  *tú/usted*), speech levels (e.g., Japanese *keigo* vs plain, Korean *jondaetmal* vs *banmal*,
  Javanese *ngoko/krama*), and kinship or social pronouns so relationships stay consistent.
- **Grammatical agreement:** maintain accurate gender, number, animacy, case, and classifier
  agreement across clauses, especially when translating from gender-neutral or uninflected source
  languages.

## 3. Natural Syntax & Anti-Translationese
- **Prioritize accuracy > consistency > clean layout > speed.**
- **Restructure sentences for native flow:** translate *meaning and intent*, not word-by-word order.
  Reorder clauses, split overlong sentences, or merge choppy fragments to match natural target
  syntax.
- **Eliminate source-language calques:** avoid unnatural passive overuse, literal pronoun repetition
  in pro-drop languages, stiff nominalizations, and awkward preposition mirroring.
- **Preserve every invariant:** keep protected tokens (`⟦P1⟧`, `⟦S1⟧…⟦/S1⟧`), placeholders
  (`{var}`, `%1$s`), URLs, emails, file paths, code symbols, and inline markup verbatim.

## 4. Terminology, Loanwords & Proper Nouns
- **One term = one equivalent:** record approved domain terms in `glossary.md` (`## Glossary`) and
  false friends / mistranslations in `## Forbidden translations`.
- **Untranslated entities:** list product names, brands, proper nouns, and code symbols in
  `## Do not translate`.
- **Loanword vs native coining:** decide consistently in `## Linguistic Brief` whether technical
  terms stay in the source script, take an established native equivalent, or use phonetic
  transliteration.

## 5. Numbers, Dates, Units, Currency & Punctuation
- **Target locale conventions:** adapt decimal/thousands separators, date formats, 12/24h time,
  currency symbols/placement, and quotation marks (`«»`, `„“`, `「」`, `""`) to target norms.
- **Leave raw data untouched:** never alter numbers inside code, formulas, IDs, version strings, or
  raw data tables.
- **Cross-references & constraints:** keep translated headings synchronized with internal links/TOCs
  and respect format length limits (PDF boxes, PPTX slides, UI strings, subtitle CPS/line lengths).

## 6. Low-Resource & Regional Language Safeguards
- **Be transparent in `generic` mode:** tell the user up front that language-specific stopwords,
  typography checks, Hunspell spellcheck, and pair-specific expansion bounds are NOT
  deterministically enforced.
- **Calibrate explicitly in `voice-bible.md`:** document orthography rules, dialect choice, and
  acceptable loanword boundaries in `## Linguistic Brief` before the Pilot.
- **Prevent high-resource interference:** guard against accidental code-switching or borrowing syntax
  and vocabulary from a dominant neighboring language unless natural to the target register.
- **Mandatory verification:** use the Adaptive 2-Pass Translation Protocol (`Pass 1` accuracy ->
  `Pass 2` native polish), supply back-translation glosses during the Pilot checkpoint, run
  `tlate qa --from <src> --to <tgt>`, and recommend native-speaker review before final publication.
