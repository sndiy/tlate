# How to Build and Use a Glossary

A glossary (`glossary.md`) ensures each source term is consistently translated using one approved
target-language equivalent throughout the document, and is parsed automatically by `tlate qa` and
`tlate glossary-scan`.

## 1. Scanning candidate terms

```bash
tlate glossary-scan tlate-output/<project>/work/segments.jsonl \
  --from en --to ja \
  --out tlate-output/<project>/reports/glossary-candidates.md
```

This command collects frequent capitalized phrases, acronyms, and content bigrams.

## 2. Populating `glossary.md`

Copy the template from [skills/tlate/assets/glossary-template.md](../skills/tlate/assets/glossary-template.md)
(or `languages/<tgt>/glossary-template.md`) to `<result_folder>/glossary.md`. The structure read automatically by QA:

```markdown
## Glossary
| Source | Target | Notes |
|---|---|---|
| Interest Curve | 興味曲線 | "interest" = engagement, not financial interest |
| Mechanics | 力学 | keep consistent |

## Forbidden translations
- 利子曲線 -> 興味曲線

## Do not translate
- PyMuPDF
```

- Use `/` in the target column when multiple equivalents are acceptable (e.g., `library / module`).
- Any occurrence of a term listed under **Forbidden translations** is flagged as an **ERROR** by QA.
- Standard English headers (`Glossary`, `Forbidden`, `Excluded`, `Do not translate`, `Source`,
  `Target`), BCP-47 language codes (`EN`, `JA`, `ID`, `PT-BR`), and language pack names are
  supported by the parser.

## 3. Checking glossary compliance

```bash
tlate glossary-scan work/segments.jsonl \
  --from en --to ja \
  --glossary glossary.md \
  --translations work/translations
```

Exits with code `1` if any forbidden translation is detected.
