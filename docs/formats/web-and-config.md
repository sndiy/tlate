# Web, Tables, Mobile & Config Formats

`tlate` handles modern web, mobile, tabular, and configuration localization files using Python standard library parsers only (plus optional `[yaml]` for YAML), preserving formatting, comments, keys, and non-translatable technical fields.

---

## 1. Format Matrix

| Format | Extensions | Handler | Key Behaviors |
|---|---|---|---|
| **CSV / TSV** | `.csv`, `.tsv` | `csv`, `tsv` | Auto-detects columns (`key`/`id`, `source`/`en`, `target`, `speaker`/`character`, `context`/`note`, `max_chars`/`limit`) or uses `[formats.csv]` config in `tlate.toml`. Supports multi-column single-language updates or explicit target column population without altering unedited columns/rows. |
| **Java `.properties`** | `.properties` | `properties` | Preserves comments (`#`, `!`), keys, separators (`=`/`:`), and encodes/decodes Unicode `\uXXXX` escapes safely for ISO-8859-1 / UTF-8 workflows. |
| **Configuration (`.ini`, `.cfg`, `.toml`)** | `.ini`, `.cfg`, `.toml` | `inifile`, `toml` | Edits string values in place while preserving sections, comments, ordering, and non-string primitives (`true`, numbers). Technical URL/path/ID keys are skipped conservatively. |
| **Apple `.strings`** | `.strings` | `apple-strings` | In-place localization of `"key" = "value";` entries preserving C-style comments (`/* ... */`, `// ...`), format specifiers (`%@`, `%1$@`), and escaped quotes/newlines. |
| **Apple String Catalog** | `.xcstrings` | `apple-xcstrings` | Parses `sourceLanguage`, `shouldTranslate`, `comment` (`style.context`), `stringUnit`, and `variations.plural`; writes `localizations.<tgt>` with `"state": "translated"` and validates target CLDR plural categories in `tlate qa`. |
| **XLIFF (1.2 / 2.0)** | `.xliff`, `.xlf` | `xliff` | Extracts `<source>` / `<target>` in 1.2 `<trans-unit>` and 2.0 `<unit><segment>`; updates `<target>` and target language metadata while preserving XML structure, attributes, and inline `<x/>`/`<ph>` tags. |
| **.NET RESX** | `.resx` | `resx` | Extracts translatable `<data name="...">` `<value>` nodes (with `<comment>` as context) while skipping file references (`type` / `mimetype` non-text resource entries). |
| **Markdown & MDX** | `.md`, `.mdx` | `markdown`, `mdx` | Default `.md` keeps YAML frontmatter untouched; enable `[formats.markdown] translate_frontmatter = true` to localize text frontmatter fields (`title`, `description`, etc.). `.mdx` translates prose and frontmatter while protecting JSX/ESM imports and `<Component ...>` blocks. |
| **JSONC / JSON5** | `.jsonc`, `.json5` | `jsonc` | Strips `//` and `/* ... */` comments only for parsing and edits string values in place so comments, trailing commas, and formatting remain untouched. |
| **JS / TS Locale Exports** | `.js`, `.ts`, `.mjs`, `.cjs` | `js-ts-locale` | Safely edits string literals inside exported localization objects (`export default { ... }`, `module.exports = { ... }`) while leaving imports, type annotations, and code untouched. |

See [i18n.md](i18n.md) for JSON, Flutter ARB, YAML, Gettext PO/POT, and Android `strings.xml`.

---

## 2. Key Filtering & Constraints (`tlate.toml`)

For nested JSON, YAML, `.xcstrings`, `.properties`, `.ini`, and `.toml` projects:
- Use `include_keys` and `exclude_keys` glob/path patterns in `tlate.toml` to control exactly which keys enter `segments.jsonl`.
- Set `max_chars`, `max_lines`, and `max_bytes` (or rely on CSV `max_chars` columns) so `tlate qa` catches UI clipping before merging translations into your app.
- Use `tlate sync` whenever upstream English keys change to preserve already-reviewed translations. See [Project Mode & `tlate.toml`](../project-mode.md).
