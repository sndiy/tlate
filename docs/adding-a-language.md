# Adding or Reviewing a Language Pack (`languages/<bcp47>/`)

`tlate` stores all language-specific metadata, deterministic QA rules, stopwords, style guides,
and glossary templates as self-contained packs under [`languages/`](../languages/).

## 1. Directory Structure

Create a directory named with the canonical BCP-47 tag (e.g. `languages/sv/` or `languages/fr-CA/`):

```text
languages/<bcp47>/
├── pack.json              # Machine-readable metadata & deterministic rules (English keys/comments)
├── style-guide.md         # Human/agent style guide (register, address, typography, false friends)
└── glossary-template.md   # Starter glossary & Do-Not-Translate rules for the target language
```

When packaging `tlate`, mirror `languages/` into `src/tlate/languages_data/` so wheel and editable
installations have identical pack data.

## 2. `pack.json` Schema

Required fields:
- `code` (string): canonical BCP-47 tag matching the directory name (`normalize_lang(code) == code`).
- `name` (string): English display name (e.g. `"Swedish"`).
- `bcp47_locale` (string): default locale for OOXML/format metadata (e.g. `"sv-SE"`).
- `status` (string): `"draft"` or `"reviewed"`.
  - New packs MUST start as `"draft"`.
  - Setting `"reviewed"` requires non-empty `reviewer` (string) and `review_date` (`YYYY-MM-DD`).
- `reviewer` (string | null) and `review_date` (string | null).
- `needs_native_review` (boolean): `true` until a native speaker / domain reviewer verifies typography and style rules.
- `known_gaps` (list[string]): honest list of unverified rules or missing dictionaries.
- `hunspell_dict` (string | null): Hunspell dictionary name (e.g. `"sv_SE"`) or `null` if unavailable.
- `script` (string): one of `latin`, `cjk`, `arabic`, `hebrew`, `cyrillic`, `thai`, `devanagari`, `other`.
- `rtl` (boolean): `true` for right-to-left scripts (`ar`, `he`, `fa`, `ur`, etc.).
- `plural_forms` (string): GNU gettext / CLDR `Plural-Forms` header value.
- `subtitle` (object): `{"max_cps": <float>, "max_line_chars": <int>}`.
- `expansion_ratio` (object): `{"default": [min, max], "pairs": {"<src>": [min, max], ...}}`.
- `typography` (object): `quotation_marks` (`primary_open`, `primary_close`, `secondary_open`, `secondary_close`), `punctuation_spacing`, `decimal_separator`, `thousands_separator`, `date_format`, `time_format`, `currency_format`, `unit_format`, `ellipsis`, `list_punctuation`, `capitalization`, `abbreviations`.
- `script_rules` (object): `rtl` (must match top-level `rtl`), `no_space_script` (boolean), `line_break_rule`, `word_break_rule`, `shaping`, `font_requirements` (non-empty list of strings).
- `stopwords` (list[string]): common function words used for leftover source-text QA and `skip_rules`.
- `do_not_translate_rules` (list[string]): non-empty list of target-specific DNT reminders.

## 3. Authoring Guidelines

1. **Keep tool code English-only:** all `pack.json` keys, metadata, and `known_gaps` must be in English. Target-language prose belongs strictly inside `languages/<bcp47>/style-guide.md` and `glossary-template.md` (and `stopwords`).
2. **Be honest about `draft` vs `reviewed`:** while a pack is `"draft"` (or when a user passes an unknown BCP-47 tag in generic mode), `tlate` warns on `stderr` and lists unchecked rules in `tlate qa` reports.
3. **Validate before finishing:**
   ```bash
   tlate lang check
   tlate lang check <bcp47> --json
   python scripts/check_tool_language.py
   ```
