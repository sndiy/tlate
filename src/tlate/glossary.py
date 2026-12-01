"""Glossary parsing, candidate-term scanning, and glossary compliance checks.

Glossary Markdown format (same as skills/tlate/assets/glossary-template.md):
    ## Glossary               table rows: | Source | Target | Notes |  (alternatives separated by "/")
    ## Forbidden translations bullets:    - wrong → right (or ->)
    ## Do not translate       bullets:    - term kept untranslated
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tlate.errors import UsageError
from tlate.languages import LANGUAGE_PROFILES, normalize_lang, profile_for

_EXPLICIT_SRC_HEADERS = {"en", "english", "source", "src"}
_SRC_HEADER_CANDIDATES = _EXPLICIT_SRC_HEADERS | {"auto"}
_TGT_HEADER_CANDIDATES = {"target", "tgt"}


def _is_lang_header(cell: str) -> bool:
    low = cell.strip().lower()
    if any(p.name.lower() == low for p in LANGUAGE_PROFILES.values()):
        return True
    try:
        normalize_lang(cell, allow_auto=True)
        return True
    except UsageError:
        return False


def _is_glossary_header_row(c0: str, c1: str) -> bool:
    l0, l1 = c0.strip().lower(), c1.strip().lower()
    if l0 in _EXPLICIT_SRC_HEADERS:
        return True
    return (l0 in _SRC_HEADER_CANDIDATES or _is_lang_header(c0)) and (
        l1 in _TGT_HEADER_CANDIDATES or _is_lang_header(c1)
    )


@dataclass
class Glossary:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    forbidden: list[tuple[str, str]] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)


def parse_glossary(path: Path) -> Glossary:
    g = Glossary()
    section = ""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            section = line.lower()
            continue
        stripped = line.strip()
        if "forbidden" in section:
            m = re.match(r"[-*]\s*(.+?)\s*(?:→|->)\s*(.+)", stripped)
            if m:
                g.forbidden.append((m.group(1).strip(" `\"'"), m.group(2).strip(" `\"'")))
        elif any(k in section for k in ("excluded", "do not translate")):
            m = re.match(r"[-*]\s*(.+)", stripped)
            if m and not m.group(1).startswith("<"):
                g.excluded.append(m.group(1).strip(" `\"'"))
        elif "glossary" in section and stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 2 and cells[0] and not set(cells[0]) <= set("-: "):
                if _is_glossary_header_row(cells[0], cells[1]):
                    continue
                g.pairs.append((cells[0], cells[1]))
    return g


def count_term(term: str, text: str) -> int:
    """Case-insensitive whole-word count ("art" does not match "part")."""
    return len(re.findall(rf"(?<!\w){re.escape(term.lower())}(?!\w)", text.lower()))


def scan_candidates(
    texts: Iterable[str],
    top: int = 40,
    min_count: int = 2,
    *,
    source_lang: str = "auto",
) -> list[tuple[str, int]]:
    """Heuristic term candidates: capitalized phrases, acronyms, frequent content bigrams."""
    stopwords: frozenset[str] = frozenset()
    if source_lang != "auto":
        prof = profile_for(normalize_lang(source_lang, allow_auto=True))
        stopwords = prof.stopwords
    elif "en" in LANGUAGE_PROFILES:
        stopwords = LANGUAGE_PROFILES["en"].stopwords

    counts: Counter[str] = Counter()
    cap_phrase = re.compile(r"\b[A-Z][\w'-]+(?:\s+(?:of|and|for|the|[A-Z][\w'-]+))*\s+[A-Z][\w'-]+\b")
    acronym = re.compile(r"\b[A-Z]{2,}[0-9]*\b")
    word = re.compile(r"[A-Za-z][A-Za-z'-]+")
    for t in texts:
        for m in cap_phrase.finditer(t):
            counts[m.group(0)] += 1
        for m in acronym.finditer(t):
            counts[m.group(0)] += 1
        words = [w.lower() for w in word.findall(t)]
        for a, b in zip(words, words[1:]):
            if a not in stopwords and b not in stopwords and len(a) > 2 and len(b) > 2:
                counts[f"{a} {b}"] += 1
    return [(k, v) for k, v in counts.most_common() if v >= min_count][:top]


def check_pairs(glossary: Glossary, items: Iterable[tuple[str, str, str]]) -> list[str]:
    """items: (segment_id, source_text, translated_text). Returns issue strings."""
    issues: list[str] = []
    for sid, src, tgt in items:
        for bad, good in glossary.forbidden:
            if count_term(bad, tgt):
                issues.append(f'ERROR {sid}: forbidden translation "{bad}" (use "{good}")')
        for src_term, tgt_term in glossary.pairs:
            alts = [a.strip() for a in tgt_term.split("/") if a.strip()]
            if count_term(src_term, src) and not any(count_term(a, tgt) for a in alts):
                issues.append(f'WARN {sid}: source term "{src_term}" missing target "{tgt_term}"')
    return issues
