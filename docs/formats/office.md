# Office OOXML Formats: DOCX, PPTX, XLSX (beta)

- **Extensions:** `.docx`, `.pptx`, `.xlsx`
- **Dependencies:** `[office]` extra (`lxml`). Does not export via PDF.

## Behavior by format
- **DOCX:** translates paragraphs in the document body, tables, headers/footers, footnotes/endnotes, and comments; groups identically styled runs using `⟦S1⟧…⟦/S1⟧` tokens; skips tracked deletions (`<w:del>`) and field codes; sets `w:lang` (and `w:bidi` for RTL targets such as `ar`) to the target locale unless `--keep-lang` is set.
- **PPTX:** translates paragraphs on slides and `notesSlides` (numerically ordered); preserves run styling, transitions, animations, media, and slide count; sets `lang` to the target locale unless `--keep-lang` is set.
- **XLSX:** translates `sharedStrings` and `inlineStr` only; **never** touches formula cells (`<f>`), numbers, dates, or sheet names.

## Security & limitations
- Encrypted or password-protected Office files (OLE containers) are refused up front with exit code `4`.
- Chart titles, SmartArt text, and text inside embedded images are not edited automatically.

## Testing
Tested on synthetic fixtures and encrypted OLE refusal in [tests/test_format_ooxml.py](../../tests/test_format_ooxml.py).
