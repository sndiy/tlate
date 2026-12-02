# Game Scripts, Subtitles & Declarative Formats

`tlate` includes stdlib-only handlers for visual novels, RPG engines, dialogue middleware, advanced subtitle formats, and custom script formats, plus automatic tag protection and non-UTF-8 encoding support.

---

## 1. Supported Game & Subtitle Formats

| Format | Extensions | Handler | What Is Extracted & Preserved |
|---|---|---|---|
| **ASS / SSA subtitles** | `.ass`, `.ssa` | `ass` | `[Events]` `Dialogue:` lines, style metadata (`speaker`/`Name` actor column, style name), inline override tags (`{\pos(...)}`, `{\fad(...)}`, `\N`) protected as tokens; `[Script Info]` and `[V4+ Styles]` preserved. |
| **Ren'Py** | `.rpy` | `renpy` | `character "Dialogue"` lines (speaker captured into `style.speaker`), `narrator "..."` / standalone `"..."` lines, menu choices (`"Choice":`), and `old`/`new` translation strings; escapes, Ren'Py tags (`{w=0.5}`, `{nw}`, `{i}`), and variables (`[player]`) preserved. |
| **RPG Maker MV / MZ JSON** | `.json` | `rpgmaker-json` | Automatically sniffed for RPG Maker `events` / `list` structures (`Map*.json`, `CommonEvents.json`, `Actors.json`, `Items.json`, `Skills.json`, `System.json` database objects). Extracts dialogue event codes `401` (Show Text), `102` (Show Choices), `405` (Scrolling Text), and prose database fields while skipping asset filenames, switches, variables, and internal codes. |
| **Lua tables** | `.lua` | `lua` | Quoted string values (`["key"] = "..."` or `key = "..."` or array entries) in localization tables while preserving comments (`-- ...`, `--[[ ... ]]`) and Lua syntax. |
| **Yarn Spinner / Ink** | `.yarn`, `.ink` | `yarn-ink` | Dialogue text and `Speaker: Line` / `-> Choice` text (capturing `style.speaker` when present) while protecting `#tags`, `<<commands>>`, `-> diverts`, and `{vars}`. |
| **Custom Declarative Script** | Configured in `tlate.toml` | `custom-script` | Driven by regex capture groups under `[formats.script]` (`extensions`, `line_regex` with `(?P<text>...)` and optional `(?P<speaker>...)` / `(?P<context>...)`). |

See [subtitles.md](subtitles.md) for `.srt` and `.vtt` subtitles.

---

## 2. Game & Template Tag Protection (`protect.py`)

When `game` or `web` masking is active (via `--profile rpgmaker`, `--profile unity`, `--profile renpy`, game handlers, or `tlate.toml`), `tlate` automatically protects:
- **RPG Maker control codes:** `\C[1]`, `\N[1]`, `\V[1]`, `\P[1]`, `\G`, `\.`, `\|`, `\!`, `\>`, `\<`, `\^`, `\{`, `\}`, `\$`, `\\`.
- **BBCode / Ren'Py / Unity Rich Text:** `[b]`, `[/b]`, `[player]`, `[color=#ff0]`, `{w=0.5}`, `{nw}`, `<color=#fff>`, `</color>`, `<size=24>`, `<sprite=0>`.
- **C# / Unity numeric & printf placeholders:** `{0}`, `{0:N2}`, `{1:F1}`, `%s`, `%1$s`.
- **Literal script escapes:** `\n`, `\r`, `\t`.
- **Custom regexes:** any `[[protect_patterns]]` defined in `tlate.toml`.

All matched literals are replaced by `⟦P1⟧`, `⟦P2⟧`, … before the model sees the text, and `tlate apply` refuses to write if any token is missing or altered.

---

## 3. Non-UTF-8 Encodings (`--encoding` / `tlate.toml`)

Legacy visual novels, RPG engines, Windows resource files, and older Asian localization tables frequently use non-UTF-8 encodings. `tlate` supports explicit or `tlate.toml`-configured encodings including:
- `shift_jis` / `cp932` (Japanese)
- `utf-16-le` / `utf-16-be` (with or without BOM, auto-detected when BOM is present)
- `euc_kr` (Korean)
- `gb18030` (Simplified Chinese)
- `cp1252` (Western European Windows)

If a translated character cannot be represented in the configured target encoding during `tlate apply`, `tlate` raises a clear `ValidationError` naming the offending segment and line rather than silently corrupting bytes. `tlate qa` also flags encoding-incompatible characters and `max_bytes` overflows accurately against the configured encoding.
