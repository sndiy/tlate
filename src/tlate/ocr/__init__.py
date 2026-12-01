"""Permissive hybrid OCR package for ``tlate ocr`` (pypdfium2 + pluggable OcrEngine)."""

from __future__ import annotations

from tlate.ocr.engines import (
    OcrEngine,
    RapidOcrEngine,
    TesseractOcrEngine,
    TesserocrEngine,
    get_ocr_engine,
    register_ocr_engine,
)
from tlate.ocr.pipeline import ocr_to_segments, run_ocr
from tlate.ocr.types import OcrBox, OcrPipelineResult, PageOcrSummary

__all__ = [
    "OcrBox",
    "OcrEngine",
    "OcrPipelineResult",
    "PageOcrSummary",
    "RapidOcrEngine",
    "TesseractOcrEngine",
    "TesserocrEngine",
    "get_ocr_engine",
    "ocr_to_segments",
    "register_ocr_engine",
    "run_ocr",
]
