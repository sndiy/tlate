# Web & E-book Formats: HTML & EPUB (beta)

- **Extensions:** `.html`, `.htm`, `.xhtml`, `.epub`
- **Dependencies:** Python standard library (no extras required).

## Behavior by format
- **HTML / XHTML:** translates text nodes outside `<script>`, `<style>`, `<code>`, `<pre>`, `<kbd>`, `<samp>`, `<var>`, `<textarea>`, `<svg>`, and `<math>`, as well as display attributes (`alt`, `title`, `placeholder`, `aria-label`, and `<meta name="description" content>`). Sets `lang` (and `dir="rtl"` for RTL targets) on `<html>` unless `--keep-lang` is set.
- **EPUB:** processes all `.xhtml`/`.html` documents inside the container, keeps the `mimetype` entry first and uncompressed (`ZIP_STORED`), and updates `lang` (plus `dir="rtl"` for RTL targets) and `<dc:language>` in the `.opf` file unless `--keep-lang` is set.

## Security
- EPUB files containing `META-INF/rights.xml` or encryption other than font obfuscation in `META-INF/encryption.xml` are refused with exit code `4`.

## Testing
Tested in [tests/test_format_html_epub.py](../../tests/test_format_html_epub.py).
