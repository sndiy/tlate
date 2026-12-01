# Japanese Target Style Guide (`ja`)

> **Status:** `draft` (`needs_native_review: true`).

## Decisions Set Once in the Glossary
- **Speech level (文体):** pick either polite `です・ます` (UI, manuals, business docs) or plain `だ・である` (academic papers, news, reference). Never mix within the same section.
- **Technical terms & katakana:** decide once whether loanwords stay in English or use katakana (e.g. ユーザー vs ユーザ; follow JIS/industry long-vowel conventions consistently).
- **Character width:** use full-width Japanese punctuation (`。`, `、`, `「」`, `（）`) in prose and half-width ASCII for numbers, URLs, and code tokens. Avoid half-width katakana (`ｱｲｳ`).

## Core Writing Rules
- Avoid literal pronoun overuse (`あなた`, `彼`, `それ`); omit subjects where Japanese context makes them clear.
- Prefer natural Japanese topic-comment structure (`〜は…`) over stiff passive translations (`〜によって行われる`).
- Keep protected tokens (`⟦P1⟧`, `{name}`, `%d`), URLs, and inline markup untouched with proper spacing (no spurious spaces around Japanese particles unless required by house style).
- Check character expansion/contraction: Japanese text is typically much shorter in character count than Latin languages (`0.20`–`1.00` ratio vs English).

## Numbers, Dates, Typography, and Units
- Use Arabic numerals for horizontal text (`1,250.50`, `2026年11月25日`, `15%`).
- Primary quotation marks: corner brackets `「...」`; secondary: `『...』`.
- Keep SI units (`km`, `kg`) and never modify numbers inside code, formulas, or data tables.

## Consistency & Subtitles
- Sync section headings and cross-references (`第5章を参照`).
- Japanese subtitle limits are stricter than Latin: max 2 lines, `18` chars/line, `12` chars/sec.
