"""Data structures for the OCR extraction pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tlate.segments import Segment


@dataclass(frozen=True)
class OcrBox:
    """Single recognized text region with bounding box ``(x0, y0, x1, y1)`` and confidence ``0.0..1.0``."""

    bbox: tuple[float, float, float, float]
    text: str
    confidence: float


@dataclass(frozen=True)
class PageOcrSummary:
    """Per-page routing and extraction counts."""

    page: int  # 1-based
    mode: str  # "text_layer" | "ocr" | "mixed"
    text_blocks: int
    ocr_blocks: int
    low_confidence: int = 0


@dataclass
class OcrPipelineResult:
    """Full output of running the hybrid OCR pipeline on a PDF."""

    segments: list[Segment]
    meta: dict
    page_modes: dict[int, str]
    low_confidence_ids: list[str] = field(default_factory=list)
    overlay_files: list[Path] = field(default_factory=list)
    page_summaries: list[PageOcrSummary] = field(default_factory=list)
