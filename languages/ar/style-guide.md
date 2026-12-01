# Arabic Target Style Guide (`ar`)

> **Status:** `draft` (`needs_native_review: true`).

## Decisions Set Once in the Glossary
- **Register:** Modern Standard Arabic (الفصحى الحديثة) unless the source explicitly requires a regional dialect. Choose formal second-person plural (`أنتم` / `كم`) or singular (`أنت` / `ك`) consistently.
- **Loanwords & brand names:** keep product/brand names intact or transliterate consistently with the original in parentheses on first mention.
- **Numerals:** decide once between Western Arabic numerals (`1, 2, 3`) and Eastern Arabic numerals (`١, ٢, ٣`) according to the target region and domain.

## Core Writing & RTL/Bidi Rules
- **Punctuation:** use Arabic comma (`،`), semicolon (`؛`), and question mark (`؟`) instead of Latin `,`, `;`, `?` in Arabic prose.
- **Bidirectional (bidi) safety:** keep placeholders (`{name}`, `⟦P1⟧`), URLs, and version numbers intact; inspect rendered output visually because mixed LTR tokens inside RTL paragraphs can reorder punctuation in DOCX, PPTX, PDF, and HTML.
- **Markup metadata:** ensure HTML/EPUB sets `lang="ar" dir="rtl"` and DOCX sets `w:lang` with `w:val="ar-SA"` and `w:bidi="ar-SA"` (handled automatically unless `--keep-lang` is passed).
- **Avoid literal translationese:** use natural Arabic verb-subject or nominal structures and proper prepositions instead of calquing English passive constructions.

## Consistency & QA
- QA checks that RTL characters are present in the output and flags manual visual RTL/bidi review.
- Default subtitle limits: max 2 lines, `42` chars/line, `17` chars/sec.
