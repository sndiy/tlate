# Research (Phase 0): Relevant Specifications and Conventions

This document contains a **summary of findings in our own words**, not copied source text.
Researched November 26, 2026 via web search; re-verify URLs if specifications change.

## 1. Agent Skills (agentskills.io)

Sources: https://agentskills.io/specification, https://github.com/agentskills/agentskills

- One skill = one folder containing a required `SKILL.md`; optional folders `scripts/` (executable
  code), `references/` (documentation read on demand), and `assets/` (templates, data).
- Required YAML frontmatter: `name` and `description`.
  - `name`: max 64 characters, lowercase `a–z`, digits, hyphens; cannot start/end with a hyphen or
    contain consecutive hyphens; **must match the folder name**.
  - `description`: 1–1024 characters; explains what the skill does and when to use it (agents read
    this to decide activation, so trigger terms matter).
  - Optional: `license`, `compatibility` (max 500 chars, environment requirements), `metadata`
    (freeform key-value map), `allowed-tools` (experimental).
- Three-stage progressive disclosure: (1) on startup only metadata is loaded; (2) the body of
  `SKILL.md` is loaded when the skill is activated; (3) files in `scripts/`, `references/`, and
  `assets/` are loaded/executed only when needed. Recommendation: keep `SKILL.md` under ~500 lines
  and move details into `references/`.
- A reference library `skills-ref` exists with a validation command (`skills-ref validate <folder>`).

Implications for this repo: the `tlate` skill satisfies the naming rules; our own validator
(`scripts/validate_skill.py`) checks the rules above without depending on `skills-ref`. The skill
should invoke the deterministic CLI rather than embedding large blocks of code.

## 2. AGENTS.md convention

Sources: https://agents.md, https://www.linuxfoundation.org/ (Agentic AI Foundation announcement)

- Plain Markdown with no rigid schema or required fields; acts as a "README for agents": setup
  commands, tests, linting, code conventions, prohibitions.
- Supports nested files: agents use the nearest `AGENTS.md` to the file being worked on; explicit
  user instructions take precedence.
- Governed neutrally under the Agentic AI Foundation (Linux Foundation) and read by many tools
  (Codex, Cursor, Copilot, Jules, Aider, etc.).
- Common best practices: commands before prose, concise, explicit prohibitions, kept up to date.

## 3. Per-agent runtime files (for "thin pointers")

| Agent | Instruction location | Findings | Source |
|---|---|---|---|
| Claude Code | `CLAUDE.md` | supports `@path` imports (e.g., `@AGENTS.md`); also reported to read `AGENTS.md` if `CLAUDE.md` is absent (verify per version) | https://docs.claude.com/en/docs/claude-code/memory |
| Cursor | `.cursor/rules/*.mdc` | frontmatter `description`, `globs`, `alwaysApply`; plain `.md` in that folder is ignored; root `AGENTS.md` is also read | https://cursor.com/docs/context/rules |
| GitHub Copilot | `.github/copilot-instructions.md`, also `AGENTS.md` | repository instructions | https://docs.github.com/en/copilot/customizing-copilot/adding-repository-custom-instructions-for-github-copilot |
| Antigravity | `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`, `.agents/skills/<name>/SKILL.md` | hierarchical discovery from working directory to repo root; skills loaded progressively | built-in Antigravity customization guide |
| Codex (OpenAI) | `AGENTS.md` | nested files supported | https://agents.md |

## 4. Popular skills/rules repository structures (structural inspiration only)

| Repo | Observed pattern | License (as reported) |
|---|---|---|
| https://github.com/anthropics/skills | `skills/<name>/SKILL.md` + `scripts/` + `references/`; `template/` and `spec/` folders | Apache-2.0 for most; document skills (docx/pdf/pptx/xlsx) are **source-available, not open source** → never reference their code at all |
| https://github.com/github/awesome-copilot | collection of instructions, prompts, chat modes per file | MIT |
| https://github.com/PatrickJS/awesome-cursorrules | rule collections by framework in folders | see repo |
| https://github.com/openai/codex | real-world `AGENTS.md` examples in a large repo | Apache-2.0 |

Common patterns worth adopting **as ideas** (without copying text or code): one folder per skill,
a short `SKILL.md` pointing to `references/`, ready-to-use scripts/CLI so agents do not rewrite
code, and thin per-agent instruction files.

## 5. Ideas from localization tooling (concepts, not code)

- XLIFF (OASIS standard, https://docs.oasis-open.org/xliff/xliff-core/v2.1/xliff-core-v2.1.html):
  translation units + protected inline codes → basis for our segment contract and `⟦P1⟧` tokens.
- Gettext PO (https://www.gnu.org/software/gettext/manual/): Indonesian uses
  `nplurals=1; plural=0;`.
- CLDR plural rules (https://cldr.unicode.org/index/cldr-spec/plural-rules): Indonesian only uses
  the `other` category.
- Android resource strings (https://developer.android.com/guide/topics/resources/string-resource):
  escapes `\'`, `\"`, `\@`, `\?`; `values-in` folder for Indonesian (legacy code `"in"`).

## 6. PyMuPDF and licensing

- PyMuPDF is dual-licensed under **GNU AGPL-3.0** or an **Artifex commercial license**
  (https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright,
  https://artifex.com/licensing). AGPL obligations apply, among other cases, when distributing or
  providing the software over a network; this is not legal advice — users are responsible for
  assessing their own compliance.
- Relevant features (verified on installed version 2.2): `page.get_text("dict")` (blocks/lines/spans
  with bbox, font, size, color), redaction with `images=PDF_REDACT_IMAGE_NONE` and
  `graphics=PDF_REDACT_LINE_ART_NONE`, and `insert_htmlbox` (embeds used fonts).
- Default decision: optional `[pdf]` extra, not vendored, behind a PDF engine abstraction interface.
