# Voice Bible, Adaptive 2-Pass Polish & Quality Reference

This guide defines how `tlate` locks style, register, and character voices across long or expressive
documents while keeping token overhead low and deterministic checks intact.

## 1. Voice Bible Modes (Separated vs. Combined)

### Separated Mode (Recommended Default)
Create `<result>/voice-bible.md` from [assets/voice-bible-template.md](../assets/voice-bible-template.md)
next to `<result>/glossary.md`. Use this for books, game scripts, subtitles, multi-speaker dialogue,
marketing, and any multi-file project.
- `tlate batch` automatically detects `<result>/voice-bible.md` (or next to `--glossary`), or accepts
  `--voice-bible <path>`.

### Combined Mode (Optional for Small Single-File Jobs)
For short single-file translations, you may append `## Style & Register`, `## Characters / Voices`,
and `## Linguistic Brief` directly to `<result>/glossary.md`.
- `tlate batch` falls back to parsing those sections from `--glossary` when no `voice-bible.md`
  exists.
- **Precedence rule:** when both `voice-bible.md` and combined sections in `glossary.md` exist,
  `voice-bible.md` always takes precedence.

### How Voice Locking Works
1. `render_stable_prefix()` embeds `## Style & Register`, `## Characters / Voices`, and
   `## Linguistic Brief` directly into `stable-prefix.md` (loaded once per session for prompt/context
   caching).
2. `plan_batches()` inspects each batch's `style.speaker` metadata and segment text, injecting **only
   the relevant character profiles** into `batch-NNNN.meta.json` (`voices`) and `index.json`.

## 2. Adaptive 2-Pass Translation Protocol

Choose the translation depth based on text type — never waste extra passes on trivial labels, and
never ship unpolished first-draft prose on expressive text.

### Mandatory 2-Pass Segments (`Pass 1: Accuracy Draft` -> `Pass 2: Native Grammar & Voice Polish`)
Apply 2 passes to:
- **Pilot samples** (Checkpoint 2 — always 2-pass)
- **Dialogue & spoken lines** (character voice, pronouns, contractions, emotional beat)
- **Narrative & creative prose** (rhythm, imagery, natural clause ordering)
- **Game scripts** (UI + lore + character barks matching `voice-bible.md`)
- **Subtitles** (concise idiomatic phrasing within line-length and CPS limits)
- **Editorial, essay, and marketing copy** (persuasive tone, zero translationese)
- **Long multi-sentence paragraphs** (cohesion, topic flow, pronoun continuity)

**Pass 1 — Accuracy & Completeness Draft:**
- Capture complete meaning, logic, numbers, entities, and glossary terms.
- Place every protected token (`⟦P1⟧`, `⟦S1⟧…⟦/S1⟧`) accurately.

**Pass 2 — Native Grammar & Voice Polish:**
- Re-read the draft purely as a native target-language reader/editor without clinging to source
  word order.
- Smooth unnatural calques, adjust register/pronouns to match `voice-bible.md`, and sharpen cadence.
- **Post-polish invariant check:** confirm every protected token (`⟦P1⟧`, `⟦S1⟧…⟦/S1⟧`), glossary
  equivalent, and forbidden-term ban still holds verbatim before writing to `translations/*.jsonl`.

### 1-Pass + Quick Check Segments
Use a single careful pass plus a quick token/glossary check for:
- Short technical UI labels (`Save`, `Settings`, `Cancel`)
- Standalone table cells, numeric headers, and short catalog items
- Short metadata keys or single-phrase list labels

## 3. Living Glossary & Rolling Context Summary (`work/context-summary.md`)

For long documents, multi-chapter books, or multi-file projects:
- Maintain `<result>/work/context-summary.md` as a concise rolling memory (updated between sections
  or batches, ~150–300 words):
  - Current chapter/section topic or plot state
  - Active characters/speakers and relationship dynamics established so far
  - Newly coined idioms, recurring motifs, or tone adjustments
- **Living Glossary & Voice Bible updates:** whenever new recurring terms or characters appear
  mid-project, append them to `glossary.md` / `voice-bible.md` and re-run `tlate batch` so
  remaining batches automatically receive the updated definitions.

## 4. Non-Speaker Pilot Explanation Checklist (Checkpoint 2)

When the user does not read the target language fluently, present the Pilot output clearly before
stopping for approval:
1. **Side-by-side sample table:** `Segment ID | Speaker/Type | Source | Translation`.
2. **Concise back-translation gloss:** literal-enough gloss back into the user's working language so
   the user can verify meaning, nuance, and register.
3. **Voice & register rationale:** explain key pronoun, honorific, formality, and character-voice
   decisions made per `voice-bible.md`.
4. **Idiom & adaptation notes:** highlight any non-literal adaptations, cultural equivalents, or
   untranslated terms.
5. **Layout & scope report:** include `risky_layouts`, `layout_metadata.role_changes`,
   `review_flags` (`overflow_after_adaptive_fit`), visual preview (`pilot.png`), and `cost_preview`.
6. **STOP** and wait for explicit user approval before running full batch translation.
