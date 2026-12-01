# Subtitle Formats: SRT & WebVTT (beta)

- **Extensions:** `.srt`, `.vtt`
- **Dependencies:** Python standard library (no extras required).

## What is translated
- Cue body text only.

## What is preserved intact
- Cue numbers / cue identifiers, timestamp lines and positioning settings (`align:...`), the `WEBVTT` header, `NOTE`, `STYLE`, and `REGION` blocks, inline tags (`<i>`, `<v Host>`, `<c.yellow>`, `<00:06.500>`), and ASS override tags (`{\an8}`).
- Accidental blank lines inside a translated cue are automatically collapsed so cue block boundaries do not break.

## Subtitle-specific QA checks
- **ERROR** if the cue count changes or any cue timestamp differs from the source.
- **WARNING** if a cue exceeds 2 lines, or exceeds target-script readability limits: **42 chars/line & 17 chars/sec** for Latin/general scripts, or **18 chars/line & 12 chars/sec** for CJK (`ja`, `zh`, `ko`).

## Testing
Tested in [tests/test_format_subtitles.py](../../tests/test_format_subtitles.py).
