# Project Mode, `tlate.toml`, Patch Sync & Plugins

Beyond single documents, `tlate` supports entire **multi-file repositories**, declarative configuration via `tlate.toml`, **incremental patch sync** when source strings change between releases, and **third-party format plugins**.

---

## 1. Configuration (`tlate.toml`)

Place a `tlate.toml` file in your project root (or pass `--config <path>` / `--profile <name>` to CLI commands). Core `tlate` reads it using Python's built-in `tomllib` (zero external dependencies).

```toml
profile = "rpgmaker"       # built-in: rpgmaker, unity, renpy, web, mobile, docs, generic
encoding = "shift_jis"     # optional override when files are not UTF-8
glossary = "glossary.md"
voice_bible = "voice-bible.md"

include_files = ["data/**/*.json", "locales/**/*.json"]
exclude_files = ["data/System.json", "**/*.bak"]

include_keys = ["name", "description", "message*", "dialogue.*"]
exclude_keys = ["*.id", "*.asset_path", "*.bgm*", "*.se*"]

max_chars = 120
max_lines = 4
max_bytes = 256

[[protect_patterns]]
name = "custom_tag"
pattern = '\\[hero:\w+\\]'

[formats.markdown]
translate_frontmatter = false   # set true to translate title/description YAML frontmatter

[formats.csv]
source_column = "en"
target_column = "ja"
speaker_column = "speaker"
context_column = "note"
max_chars_column = "limit"

[formats.script]
extensions = [".ks", ".txtscript"]
line_regex = '^@say\s+speaker=(?P<speaker>\w+)\s+text="(?P<text>[^"]*)"'
```

### Built-in Presets (`--profile`)

- **`rpgmaker`:** tunes RPG Maker MV/MZ JSON filtering, protects RPG Maker control codes + script escapes, and skips common asset/sound keys.
- **`unity`:** enables C#/Unity format specifiers (`{0:N2}`), Unity Rich Text (`<color=...>`, `<sprite=0>`), and common key exclusions.
- **`renpy`:** enables Ren'Py dialogue tag/variable protection (`{w=0.5}`, `[player]`, `{#disambig}`).
- **`web`:** enables web template/HTML protection (`{% ... %}`, `{{ ... }}`) and excludes technical URL/slug/route keys.
- **`mobile`:** excludes technical ID/bundle keys across iOS/Android localization catalogs.
- **`docs` / `generic`:** general defaults for documentation and custom workflows.

---

## 2. Multi-File Project Mode (`tlate init <dir>`)

Pass any directory instead of a single file to create a unified multi-file workspace sharing one `glossary.md`, one `voice-bible.md`, and one `work/tm.jsonl`:

```bash
tlate init ./game-locales --from ja --to en --profile rpgmaker
tlate inspect ./game-locales --to en
tlate extract ./game-locales --result tlate-output/game-locales_EN_<timestamp>

# Single unified batch plan with cross-file exact dedup + TM
tlate batch tlate-output/game-locales_EN_<timestamp>/work/segments.jsonl \
  --glossary tlate-output/game-locales_EN_<timestamp>/glossary.md --wire-format compact

# Mirrors the source folder tree inside output/ using exclusive xb writes
tlate apply --result tlate-output/game-locales_EN_<timestamp>
tlate qa --result tlate-output/game-locales_EN_<timestamp>
tlate verify tlate-output/game-locales_EN_<timestamp>
```

Key guarantees:
- **Deterministic cross-file deduplication & TM sharing:** identical strings across 100 files are translated once and propagated consistently during `apply`.
- **Mirrored output layout without overwrites:** files are written to `output/<rel_path>`; if `apply` is run again into an existing output root, `tlate` writes into `output/run-2/<rel_path>`, `output/run-3/<rel_path>`, etc.
- **Per-file SHA-256 verification:** `MANIFEST.json` records every source file's hash and `tlate verify` checks every file in the project.
- **Cross-file Smart QA:** `tlate qa` checks every file individually and also detects duplicate source texts translated differently across files, `max_chars`/`max_lines`/`max_bytes` overflows, Voice Bible violations, and plural category mismatches.

---

## 3. Incremental / Patch Sync (`tlate sync`)

When a live app, website, or game receives an update (`v1 -> v2`), avoid re-translating the whole project:

### Option A — Seed during `extract`

```bash
tlate init ./locales_v2 --from en --to ja
tlate extract ./locales_v2 --result tlate-output/locales_v2_JA_<timestamp> \
  --existing-target ./locales_ja_v1 --previous-source ./locales_v1
```

### Option B — Standalone `tlate sync`

```bash
tlate sync ./locales_v2 --result tlate-output/locales_v2_JA_<timestamp> \
  --existing-target ./locales_ja_v1 --previous-source ./locales_v1
```

How 2-way vs. 3-way sync works:
- **2-way (`--existing-target` only):** matches segments by structural location key (e.g., JSON/YAML/XCStrings key path) and identical normalized source text when available; already-translated segments are written to `work/translations/sync-*.jsonl`.
- **3-way (with `--previous-source`):** compares `v1 source` vs. `v2 source`. If a segment's masked source text matches `v1 source`, its `v1 target` translation is seeded automatically; if `v2 source` changed or is new (or protected tokens `⟦Pn⟧` differ), it remains `pending` for fresh translation and batching.

---

## 4. Third-Party Format Plugins (`tlate.formats`)

`tlate` discovers external format handlers via standard Python entry points in the `tlate.formats` group:

```toml
# In your plugin package's pyproject.toml
[project.entry-points."tlate.formats"]
my_custom_fmt = "my_tlate_plugin:MyFormatHandler"
```

Requirements for custom handlers:
1. Subclass `tlate.formats.base.FormatHandler`.
2. Implement `name`, `extensions`, `sniff()`, `extract()`, and `render()` (returning `bytes`, never writing directly to disk).
3. Use a unique `name` (built-in handler names cannot be shadowed; broken plugins emit a `RuntimeWarning` without crashing core commands).
