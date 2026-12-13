# tlate (`0.2.0`)

[![PyPI](https://img.shields.io/pypi/v/tlate)](https://pypi.org/project/tlate/)
[![Python](https://img.shields.io/pypi/pyversions/tlate)](https://pypi.org/project/tlate/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/sndiy/tlate/blob/main/LICENSE)
[![CI](https://github.com/sndiy/tlate/actions/workflows/ci.yml/badge.svg)](https://github.com/sndiy/tlate/actions/workflows/ci.yml)

**Layout-safe translation plumbing for AI coding agents. Translate documents, apps, websites, and games into any language without overwriting source files.**

[Quick Start](#quick-start) · [Formats](#supported-formats) · [Usage](#usage) · [Agent Prompts](#agent-prompts) · [CLI](#cli-reference) · [Limitations](#limitations) · [Docs](#documentation)

---

## Overview

`tlate` has two parts:

- **Agent rules:** an `agentskills.io`-compliant [Agent Skill](https://github.com/sndiy/tlate/blob/main/skills/tlate/SKILL.md) and a single-source [AGENTS.md](https://github.com/sndiy/tlate/blob/main/AGENTS.md).
- **Python CLI:** a zero-dependency tool that does the deterministic work.

| Your AI agent handles | The `tlate` CLI handles |
|---|---|
| Linguistic quality | Parsing and reconstruction |
| Character voice | Tag and placeholder protection |
| | Hybrid OCR and adaptive layout |
| | Project sync, visual comparison, and Smart QA |

Works with Codex, Claude Code, Cursor, Antigravity, and GitHub Copilot.

> [!NOTE]
> The CLI makes **no LLM API calls**. Translation quality depends on your agent's model and on human review.

---

## Why `tlate`?

### Parsing without breakage
The model only translates segment text. More than 30 built-in handlers (plus `tlate.formats` plugins) handle parsing, tag masking, and byte-safe reconstruction, so agents don't need one-off scripts.

### Source files stay untouched
Every write uses exclusive creation (`open(..., "xb")`) in a new `tlate-output/<name>_<LANG>_<timestamp>/` folder. `tlate verify` checks SHA-256 hashes.

### Tags and placeholders survive
`{0:N2}`, `%1$s`, RPG Maker codes (`\C[1]`, `\N[1]`), BBCode, Ren'Py and Unity tags, and URLs are protected. Excel formulas are left untouched. Tags are masked as `⟦P1⟧` or `⟦S1⟧…⟦/S1⟧` and validated before any output is written.

### Consistent voice
A **Voice Bible**, stable-prefix locking, per-batch speaker injection, **Adaptive 2-Pass Polish**, and a shared translation memory keep tone consistent across many files.

### Updates don't restart from zero
**Incremental Patch Sync** reuses unchanged translations and isolates only new or modified segments.

### Protected files are respected
- Password-protected PDFs, OLE/RMS Office files, encrypted ZIPs, and DRM EPUBs are refused (exit code `4`).
- Signed or edit-restricted files require explicit consent (`--allow-signed`, `--allow-edit-restricted`).

### OCR without forced copyleft
`tlate ocr` uses `pypdfium2` with a pluggable OCR engine and routes each page as `text_layer`, `ocr`, or `mixed`. PyMuPDF stays optional.

---

## Quick Start

### 1. Install

Requires **Python 3.12 or newer**.

```bash
pip install tlate
```

Optional extras:

```bash
pip install "tlate[office,yaml,compare]"  # DOCX/PPTX/XLSX, YAML, PNG comparison
pip install "tlate[ocr]"                  # Hybrid OCR for scanned PDFs
pip install "tlate[pdf]"                  # PyMuPDF PDF rewrite (AGPL-3.0 / commercial)
```

For editable installs and `tessdata` setup, see [Getting Started](https://github.com/sndiy/tlate/blob/main/docs/getting-started.md).

### 2. Create an agent workspace

```bash
tlate setup ./my-translations
```

### 3. Translate

1. Put your files or project folders in `./my-translations/documents/`.
2. Open `./my-translations` in your AI coding agent.
3. Paste one of the [agent prompts](#agent-prompts).

---

## Supported Formats

Core formats need **no third-party dependencies**. Extras are marked in `[brackets]`.

### Documents and books

| Format | Extensions | Highlights | Docs |
|---|---|---|---|
| Markdown, MDX | `.md` `.markdown` `.mdx` | Keeps code fences, tables, JSX; opt-in frontmatter | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/markdown-text.md) |
| Text, HTML, EPUB | `.txt` `.html` `.htm` `.xhtml` `.epub` | Keeps BOM/CRLF and encodings; sets RTL direction | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/html-epub.md) |
| Office `[office]` | `.docx` `.pptx` `.xlsx` | Direct XML editing; formulas untouched | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/office.md) |
| PDF `[pdf]` `[ocr]` | `.pdf` | Adaptive layout, bookmarks, hybrid OCR | [PDF](https://github.com/sndiy/tlate/blob/main/docs/formats/pdf.md) · [OCR](https://github.com/sndiy/tlate/blob/main/docs/formats/ocr.md) |

### App and mobile localization

| Format | Extensions | Highlights | Docs |
|---|---|---|---|
| JSON, Flutter ARB | `.json` `.arb` | Nested keys, ICU plurals, key filters | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/i18n.md) |
| YAML `[yaml]` | `.yaml` `.yml` | Keeps comments and structure | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/i18n.md) |
| Gettext, Android | `.po` `.pot` `strings.xml` | `msgctxt`, plurals, Android escapes | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/i18n.md) |
| Apple | `.strings` `.xcstrings` | Comments and plural variations | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/web-and-config.md) |
| XLIFF, .NET | `.xliff` `.xlf` `.resx` | XLIFF 1.2 and 2.0; RESX comments | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/web-and-config.md) |

### Web, tables, and config

| Format | Extensions | Highlights | Docs |
|---|---|---|---|
| Web locales | `.jsonc` `.json5` `.js` `.ts` `.mjs` `.cjs` | Keeps comments; reads exported objects | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/web-and-config.md) |
| Tables | `.csv` `.tsv` | Auto or configured columns | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/web-and-config.md) |
| Config | `.properties` `.ini` `.cfg` `.toml` | Keeps sections and comments | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/web-and-config.md) |

### Games and subtitles

| Format | Extensions | Highlights | Docs |
|---|---|---|---|
| Subtitles | `.srt` `.vtt` `.ass` `.ssa` | Reading speed and line limits; keeps ASS styling | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/subtitles.md) |
| Ren'Py, RPG Maker MV/MZ | `.rpy`, `.json` | Dialogue, choices, speakers, control codes | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/games.md) |
| Scripting | `.lua` `.yarn` `.ink`, custom | Lua tables, speaker dialogue, `line_regex` rules | [Guide](https://github.com/sndiy/tlate/blob/main/docs/formats/games.md) |

**Plugins:** packages that register a `FormatHandler` under `tlate.formats` are discovered automatically. See [Project Mode](https://github.com/sndiy/tlate/blob/main/docs/project-mode.md).

### Languages

`--from` defaults to `auto`; `--to` is required. There are **24 built-in language packs** (check them with `tlate lang check`). Other BCP-47 languages, such as `sv-SE`, `jv`, or `ks-Arab`, use the [generic style guide](https://github.com/sndiy/tlate/blob/main/skills/tlate/references/style-guides/default.md).

### Visual PDF comparison

Real `tlate compare` output from a synthetic PDF. Callout boxes, images, placeholders, and URLs are preserved.

![Side-by-side comparison of source PDF and translated PDF](https://raw.githubusercontent.com/sndiy/tlate/main/docs/demo/pdf-compare.png)

---

## Usage

In the examples below, replace `<timestamp>` with the folder name created by `tlate init`.

### Single file

**1. Initialize, inspect, and extract**

```bash
tlate init documents/guide.md --from en --to ja
RESULT=tlate-output/guide_JA_<timestamp>

tlate inspect documents/guide.md --to ja --json $RESULT/reports/inventory.json
tlate extract documents/guide.md --result $RESULT
```

For scanned or mixed PDFs, use OCR instead of `extract`:

```bash
tlate ocr documents/scan.pdf --result tlate-output/scan_ID_<timestamp> --overlays
```

**2. Prepare terminology and batches**

```bash
tlate glossary-scan $RESULT/work/segments.jsonl --from en --to ja
tlate pilot $RESULT/work/segments.jsonl --count 10
tlate batch $RESULT/work/segments.jsonl --max-tokens 1500 \
  --glossary $RESULT/glossary.md \
  --voice-bible $RESULT/voice-bible.md \
  --wire-format compact
```

**3. Apply and check** (after translations are in `work/translations/*.jsonl`)

```bash
tlate apply --result $RESULT
tlate qa documents/guide.md $RESULT/output/guide_JA.md \
  --result $RESULT \
  --report $RESULT/reports/QA_report.md \
  --review-csv $RESULT/reports/review_sheet.csv
tlate verify $RESULT
```

### Project mode (multiple files)

Translate a whole app, repository, or RPG `data/` folder with one shared glossary, Voice Bible, and translation memory. The folder layout is mirrored into `output/`.

```bash
tlate init ./locales_src --from en --to id --profile web
RESULT=tlate-output/locales_src_ID_<timestamp>

tlate extract ./locales_src --result $RESULT
tlate batch $RESULT/work/segments.jsonl --wire-format compact
# Translate the batches, then:
tlate apply --result $RESULT
tlate qa --result $RESULT
tlate verify $RESULT
```

### Patch sync

When source strings change, keep reviewed translations and translate only what is new.

```bash
tlate init ./game_v2 --from ja --to en --profile rpgmaker
RESULT=tlate-output/game_v2_EN_<timestamp>
```

Option A, seed during extraction:

```bash
tlate extract ./game_v2 --result $RESULT \
  --existing-target ./game_en_v1 --previous-source ./game_v1
```

Option B, sync after extraction:

```bash
tlate sync ./game_v2 --result $RESULT \
  --existing-target ./game_en_v1 --previous-source ./game_v1
```

### Voice Bible and 2-Pass Polish

| Setup | Where things go | Best for |
|---|---|---|
| Separated (default) | Terms in `glossary.md`; style and characters in `voice-bible.md` | Projects and games |
| Combined | Add `## Style & Register`, `## Characters / Voices`, and `## Linguistic Brief` to `glossary.md` | Small single files |

If both exist, `voice-bible.md` takes precedence.

**Adaptive 2-Pass Polish:**
- **Two passes** (draft, then grammar and voice polish): pilot samples, dialogue, narrative, game scripts, subtitles, editorial text, and long paragraphs.
- **One pass** plus a token and length check: short technical UI labels.

See [Voice Bible & Quality](https://github.com/sndiy/tlate/blob/main/docs/voice-and-quality.md).

### Configuration

Add `tlate.toml` to your project root, or pass `--config`, `--profile`, or `--encoding`.

- **Profiles:** `rpgmaker`, `unity`, `renpy`, `web`, `mobile`, `docs`, `generic`
- **Encodings:** `shift_jis`/`cp932`, `utf-16-le`, `utf-16-be`, `euc_kr`, `gb18030`, `cp1252`

```toml
profile = "rpgmaker"
encoding = "shift_jis"
exclude_keys = ["*.id", "*.bgm*", "*.se*"]
max_chars = 120
max_lines = 4

[[protect_patterns]]
name = "custom_hero_tag"
pattern = '\\[hero:\w+\\]'
```

---

## Agent Prompts

Run `tlate setup ./my-translations`, then copy a prompt into your agent.

<details>
<summary><b>Document, PDF, or Office translation</b></summary>

```text
Translate `documents/report.pdf` from English to Indonesian (`--from en --to id`) using `tlate`. Build the glossary and Voice Bible first, stop for my approval, run a 10-segment pilot with visual comparison and back-translation glosses, then finish QA and `tlate verify`.
```
</details>

<details>
<summary><b>Game, visual novel, or RPG</b></summary>

```text
Translate the folder `documents/my_rpg_data/` from Japanese to English (`--from ja --to en`) using `--profile rpgmaker` (or `renpy`) and `--encoding shift_jis` if needed. Create both `glossary.md` and a separate `voice-bible.md` for all speakers, stop at Glossary and Pilot checkpoints (showing back-translation glosses and voice rationale), and check `max_chars` limits during `tlate qa`.
```
</details>

<details>
<summary><b>Web or app localization project</b></summary>

```text
Localize `documents/app-locales/` from English to German (`--from en --to de`) as a unified `tlate` project using `--profile web` (or `mobile`). Keep all JSON/ARB/PO/XCStrings placeholders intact, verify German CLDR plural categories in `tlate qa`, and run `tlate verify` at the end.
```
</details>

<details>
<summary><b>Game or app patch update</b></summary>

```text
Update our localization using `tlate sync`: source `v2` is in `documents/locales_v2/`, previous `v1` source is in `documents/locales_v1/`, and existing Japanese translations are in `documents/locales_ja_v1/`. Seed unchanged lines first and only translate new or modified segments.
```
</details>

<details>
<summary><b>Regional or low-resource language</b></summary>

```text
Translate `documents/storybook.docx` into Javanese (`--to jv`) using `skills/tlate/references/style-guides/default.md` for universal calibration. Explain up front which deterministic checks are skipped in generic mode, propose dialect/register choices in `voice-bible.md`, stop for pilot review with back-translation glosses, and finish with full QA and `tlate verify`.
```
</details>

---

## How It Works

```text
Source files (read-only, SHA-256) + optional tlate.toml
  │
  ▼  init / inspect
Inventory and protection checks
  │
  ▼  extract (or ocr / sync)
work/segments.jsonl (masked tokens) + work/tm.jsonl
  │
  ▼  glossary-scan / pilot / batch
AI agent translates segment text  →  work/translations/*.jsonl
  │
  ▼  apply (exclusive write)
output/
  │
  ▼  qa / compare / review-sheet / verify
reports/QA_report.md + review_sheet.csv
```

## CLI Reference

### Setup and inspection

| Command | Purpose |
|---|---|
| `tlate setup <dir>` | Prepare an isolated agent workspace |
| `tlate init <src> --to <lang>` | Create a timestamped result folder |
| `tlate inspect <src> --to <lang>` | Check protection, format, encoding, risky layouts, and cost preview |
| `tlate lang check` | Validate built-in language packs (`--json`) |

### Extraction and translation

| Command | Purpose | Key options |
|---|---|---|
| `tlate extract <src> --result <dir>` | Extract segments | `--resume`, `--existing-target`, `--previous-source`, `--config`, `--profile`, `--encoding` |
| `tlate ocr <pdf> --result <dir>` | Extract from scanned or mixed PDFs | `--overlays`, `--export-crops` |
| `tlate sync <src> --result <dir> --existing-target <old>` | Reuse unchanged translations | `--previous-source` |
| `tlate glossary-scan <segments>` | Find recurring terms | |
| `tlate pilot <segments>` | Pick a diverse review sample | `--count` |
| `tlate batch <segments>` | Plan resumable batches | `--voice-bible`, `--wire-format compact`, `--fuzzy-tm`, `--budget-tokens` |

### Output and quality

| Command | Purpose | Key options |
|---|---|---|
| `tlate apply --result <dir>` | Validate tokens and write output | |
| `tlate compare <src> <out>` | Render side-by-side PNGs | `--pages`, `--zoom` |
| `tlate qa [<src> <out>] --result <dir>` | Run Smart QA | `--voice-bible`, `--report`, `--review-csv` |
| `tlate review-sheet --result <dir>` | Export a CSV review sheet | |
| `tlate verify <dir>` | Re-hash source and outputs | |

**Smart QA checks:** numbers, placeholders, URLs, glossary, duplicates, length limits (`max_chars`, `max_lines`, `max_bytes`), Voice Bible terms, CLDR plurals, leftovers, typography, and optional Hunspell.

For file contracts, the plugin registry, and exit codes (`0`–`7`), see [Architecture](https://github.com/sndiy/tlate/blob/main/docs/architecture.md).

---

## Limitations

> [!IMPORTANT]
> `tlate` does not guarantee error-free translations. QA is heuristic, so manual review and back-translation sampling remain essential.

**Languages and encodings**
- Built-in language packs start at `status: "draft"`. Unlisted languages use a generic fallback. Both warn you and list `unchecked_rules` in `QA_report.md`.
- If a legacy encoding can't represent the target characters, `apply` stops with a `ValidationError` instead of losing text.

**Games**
- Runtime string concatenation, compiled bytecode, binary archives, and text inside images or textures are not extracted automatically.

**PDF and layout**
- OCR output does not preserve original fonts, textured backgrounds (filled solid white), kerning, skewed or handwritten text, or complex multi-column tables.
- Text that still overflows after adaptive fit is left unclipped and flagged (`overflow_after_adaptive_fit`).
- Arabic PDF text extraction has ligature artifacts. See [Layout Metrics](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md).
- Mixed right-to-left punctuation and number order need visual review.

**Legal and security**
- `tlate` never decrypts password-protected files or removes DRM.
- It refuses `apply` on edit-restricted PDFs.
- It does not produce certified or sworn translations. See [Protected Files](https://github.com/sndiy/tlate/blob/main/docs/protected-files.md).

---

## Documentation

**Getting started**
- [Getting Started](https://github.com/sndiy/tlate/blob/main/docs/getting-started.md) · [Project Mode, Sync & Plugins](https://github.com/sndiy/tlate/blob/main/docs/project-mode.md) · [Troubleshooting](https://github.com/sndiy/tlate/blob/main/docs/troubleshooting.md)

**Quality**
- [Voice Bible & Quality](https://github.com/sndiy/tlate/blob/main/docs/voice-and-quality.md) · [Glossary Guide](https://github.com/sndiy/tlate/blob/main/docs/glossary-howto.md) · [QA Guide](https://github.com/sndiy/tlate/blob/main/docs/qa.md)

**Languages**
- [Adding a Language Pack](https://github.com/sndiy/tlate/blob/main/docs/adding-a-language.md) · [Universal Style Guide](https://github.com/sndiy/tlate/blob/main/skills/tlate/references/style-guides/default.md) · [Indonesian Style Guide](https://github.com/sndiy/tlate/blob/main/languages/id/style-guide.md)

**Architecture and evaluation**
- [Architecture](https://github.com/sndiy/tlate/blob/main/docs/architecture.md) · [Evaluations (37/37)](https://github.com/sndiy/tlate/blob/main/docs/evals.md) · [Layout Metrics](https://github.com/sndiy/tlate/blob/main/docs/layout-metrics.md) · [Efficiency](https://github.com/sndiy/tlate/blob/main/docs/efficiency.md) · [Known Issues](https://github.com/sndiy/tlate/blob/main/docs/known-issues.md)

**Security and governance**
- [Security & Licensing](https://github.com/sndiy/tlate/blob/main/docs/security-and-copyright.md) · [Protected Files](https://github.com/sndiy/tlate/blob/main/docs/protected-files.md) · [Password Mode Design](https://github.com/sndiy/tlate/blob/main/docs/design-password-mode.md) · [Python Support](https://github.com/sndiy/tlate/blob/main/docs/python-support.md) · [Dependencies](https://github.com/sndiy/tlate/blob/main/docs/dependencies.md) · [Claims Map](https://github.com/sndiy/tlate/blob/main/docs/claims.md) · [Credits](https://github.com/sndiy/tlate/blob/main/docs/credits.md)

**Community**
- [Contributing](https://github.com/sndiy/tlate/blob/main/CONTRIBUTING.md) · [Code of Conduct](https://github.com/sndiy/tlate/blob/main/CODE_OF_CONDUCT.md) · [Security Policy](https://github.com/sndiy/tlate/blob/main/SECURITY.md) · [Changelog](https://github.com/sndiy/tlate/blob/main/CHANGELOG.md) · [Release Checklist](https://github.com/sndiy/tlate/blob/main/docs/release-checklist.md)

---

## License

`tlate` is released under the [MIT License](https://github.com/sndiy/tlate/blob/main/LICENSE), and the core package has no mandatory third-party dependencies.

The optional PDF backend uses **PyMuPDF** (`[pdf]`). It is not vendored in this repository and is dual-licensed under **GNU AGPL-3.0** or an **Artifex commercial license**. See [Third-Party Notices](https://github.com/sndiy/tlate/blob/main/THIRD_PARTY_NOTICES.md).
