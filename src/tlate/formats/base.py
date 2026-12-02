"""Format handler interface.

A handler turns a source file into segments (``extract``) and renders a NEW byte string
with translations applied (``render``). Handlers never write files; the pipeline writes
outputs with exclusive-create so the no-overwrite invariant lives in one place.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tlate.errors import DependencyMissingError
from tlate.protect import restore, strip_tokens
from tlate.segments import Segment


@dataclass
class ApplyOptions:
    set_lang: bool = False  # mark output language where the format supports it (requires lang)
    lang: str | None = None
    source_lang: str = "auto"
    neutralize_signatures: bool = False
    allow_extra_pages: bool = False
    encoding: str | None = None


@dataclass
class RenderReport:
    flags: list[dict] = field(default_factory=list)  # items needing manual review
    notes: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


class FormatHandler:
    name: str = ""
    extensions: tuple[str, ...] = ()
    stability: str = "beta"  # stable | beta | planned
    requires: tuple[str, ...] = ()  # importable module names
    extra: str | None = None  # pip extra providing the requirements

    def missing_dependencies(self) -> list[str]:
        return [m for m in self.requires if importlib.util.find_spec(m) is None]

    def ensure_available(self) -> None:
        missing = self.missing_dependencies()
        if missing:
            hint = f"pip install 'tlate[{self.extra}]'" if self.extra else "pip install " + " ".join(missing)
            raise DependencyMissingError(
                f"format {self.name!r} needs missing module(s): {', '.join(missing)}. Install with: {hint}"
            )

    def sniff(self, path: Path) -> bool:
        """Return True if this handler can process ``path`` (used to disambiguate extensions)."""
        return True

    def check_access(self, path: Path) -> None:
        """Raise EncryptedInputError for encrypted/DRM inputs. Default: nothing to check."""

    def inspect_info(self, path: Path) -> dict:
        """Extra format-specific facts for ``inspect`` (pages, scan verdict, ...)."""
        return {}

    def extract(self, path: Path) -> list[Segment]:
        raise NotImplementedError

    def extract_configured(
        self,
        path: Path,
        *,
        encoding: str | None = None,
        config=None,
    ) -> list[Segment]:
        """Extract segments honoring optional encoding/config overrides."""
        return self.extract(path)

    def iter_extract(self, path: Path) -> Iterator[Segment]:
        yield from self.extract(path)

    def render(
        self, path: Path, segments: list[Segment], translations: dict[str, str], options: ApplyOptions
    ) -> tuple[bytes, RenderReport]:
        """Return output bytes. ``translations`` maps id -> masked translated text (tokens validated)."""
        raise NotImplementedError

    # --- QA hooks -------------------------------------------------------------------------
    def iter_qa_chunks(self, path: Path) -> Iterator[str]:
        """Yield plain-text QA chunks incrementally without materializing full documents."""
        for s in self.iter_extract(path):
            yield strip_tokens(restore(s.text, s.protect))

    def qa_text(self, path: Path) -> str:
        """Plain text used by QA for this file (source or translated output)."""
        return "\n".join(self.iter_qa_chunks(path))

    def unit_count(self, path: Path) -> tuple[int, str] | None:
        """Structural unit count that must match between source and output (pages, cues, ...)."""
        return None

    def extra_qa(
        self,
        source: Path,
        target: Path,
        *,
        source_lang: str = "auto",
        target_lang: str | None = None,
    ) -> tuple[list[str], list[str], list[str]]:
        """Format-specific checks. Returns (errors, warnings, notes)."""
        return [], [], []
