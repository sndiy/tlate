# Voice Bible & Linguistic Quality

`tlate` treats **accuracy, register consistency, and character voice** as first-class citizens across every document, app, website, and game script. Instead of letting tone drift across 50 batches, you lock style and character profiles up front and feed only relevant context per batch.

---

## 1. Voice & Style Bible (`voice-bible.md`)

A Voice Bible has three sections:
1. **`## Style & Register`** — key/value metadata covering target locale, register (`formal`, `casual`, `conversational`), tone, pronoun/address conventions, number/date formatting, and global terms to avoid.
2. **`## Characters / Voices`** — `### <Character Name>` blocks specifying `Role`, `Aliases` (comma-separated aliases matched in text), `Pronouns / Address`, `Tone`, `Speech Quirks`, and `Avoid` (terms or patterns never to use for this character).
3. **`## Linguistic Brief`** — project-specific idiomatic guidance, regional nuances, humor handling, and formatting rules.

See [skills/tlate/assets/voice-bible-template.md](../skills/tlate/assets/voice-bible-template.md) for the exact parseable template.

### Separated vs. Combined Mode

- **Separated (default, recommended for multi-chapter books, scripts, and projects):**
  Keep terminology in `<result>/glossary.md` and voice/style rules in `<result>/voice-bible.md`.
  When you run `tlate batch` or `tlate qa` with `--glossary`, `tlate` automatically detects `voice-bible.md` beside `glossary.md` or inside `<result>/voice-bible.md` (or pass `--voice-bible <path>` explicitly).
- **Combined (optional for small single-file jobs):**
  Append `## Style & Register`, `## Characters / Voices`, and `## Linguistic Brief` directly inside `glossary.md`.
- **Precedence rule:** if both `<result>/voice-bible.md` and Voice Bible sections inside `glossary.md` exist, `voice-bible.md` always takes precedence.

### Prefix Locking & Relevant-Only Injection

During `tlate batch`:
- `render_stable_prefix()` embeds a compact Voice Bible summary into `<result>/work/stable-prefix.md` (loaded **once per session** and kept identical across batches for prompt caching).
- `plan_batches()` inspects each batch's `style.speaker` field and batch text against character names and aliases, injecting **only relevant character profiles** into `batch-NNNN.meta.json` (`"voices"`) and `index.json`.
- `tlate pilot` diversifies pilot samples across `style.speaker` values when dialogue speakers are present.

---

## 2. Universal Language Calibration & Non-Latin Glossaries

When a target language uses a `draft` language pack (`languages/<tgt>/`) or **generic BCP-47 fallback** (`skills/tlate/references/style-guides/default.md` for languages without a pack, including regional or low-resource languages):
- Read [skills/tlate/references/style-guides/default.md](../skills/tlate/references/style-guides/default.md) before Checkpoint 1 to calibrate script/orthography, pronoun hierarchy, borrowed terminology vs. native equivalents, numerals/punctuation, and register.
- `tlate glossary-scan` and QA `count_term()` automatically adapt to **no-space scripts** (Japanese Kanji/Katakana/Hiragana, Chinese Han + CJK brackets `「」`/`《》`/`【】`, Korean Hangul, Thai, Lao, Khmer, Myanmar, Tibetan) as well as Cyrillic, Arabic, Devanagari, Greek, and Hebrew while keeping word-boundary matching for space-delimited Latin scripts.

---

## 3. Adaptive 2-Pass Translation Protocol

Not every string needs heavy literary polishing, but high-impact prose and dialogue suffer from literal single-pass translationese. `tlate` uses an adaptive protocol documented in [skills/tlate/references/voice-and-quality.md](../skills/tlate/references/voice-and-quality.md):

| Segment Type | Protocol | Focus |
|---|---|---|
| **Pilot sample, dialogue, narrative prose, game scripts, subtitles, editorial text, long paragraphs** | **Mandatory 2-Pass** (`Draft -> Native Grammar & Voice Polish`) | Pass 1 secures 100% meaning accuracy and protected tokens; Pass 2 re-reads the target sentence aloud for natural syntax, native collocations, and character voice fidelity. |
| **Short technical UI labels, table cells, flat config keys** | **1-Pass + Quick Check** | Fast, direct translation checked against glossary terms, length limits (`max_chars`/`max_lines`), and protected tokens. |

---

## 4. Non-Speaker Pilot Explanation (Checkpoint 2)

For creative prose, scripts, or unfamiliar target languages where the reviewer does not fluently read the target script, stop after `tlate pilot` and present:
1. A side-by-side table (`segment_id`, `speaker`/`type`, `source`, `translation`).
2. **Literal back-translation gloss** for each pilot line so the user can catch nuance drift immediately.
3. **Voice & register rationale** (how pronouns, formality, and character quirks were rendered).
4. Any idiom/untranslatable word choices, `risky_layouts`, `role_changes`, overflow flags, and `cost_preview`.

---

## 5. Living Glossary & Rolling Context Summary

For long books, multi-episode subtitles, or large RPG projects:
- Maintain a **living `<result>/glossary.md` and `<result>/voice-bible.md`** as recurring terms or new characters appear across batches.
- Keep a compact **rolling context summary** at `<result>/work/context-summary.md` (5–10 bullet points tracking plot state, speaker relationships, and unresolved questions across chapters) instead of stuffing thousands of past segments into every batch prompt.
- Re-run `tlate batch` safely at any time: completed segments are skipped automatically and newly added glossary/voice entries take effect on remaining batches.
