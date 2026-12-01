# Markdown & Plain Text Formats (beta)

- **Extensions:** `.md`, `.markdown`, `.mdown`, `.mkd`, `.txt`, `.text`
- **Dependencies:** Python standard library (no extras required).

## What is translated
- Markdown: headings (ATX & Setext), paragraphs, list items, blockquotes (`>`), table cells, link text, and image alt text.
- Plain text: each paragraph (blocks separated by blank lines).

## What is preserved intact
- YAML front matter (`--- ... ---`), fenced code blocks (```` ``` ```` / `~~~`), indented code blocks, HTML comments, link reference definitions (`[ref]: ...`), inline code, link URL targets, autolinks, HTML entities, heading IDs `{#id}`, continuation indentation, BOM, character encoding (`UTF-8`, `UTF-16`), and line-ending style (`LF`/`CRLF`).
- Any `|` character inside translated Markdown table cells is automatically escaped as `\|`.

## Testing
Tested for identity round-trip (byte-for-byte identical), expanded text, BOM/CRLF/UTF-16, and placeholders in [tests/test_format_text.py](../../tests/test_format_text.py).
