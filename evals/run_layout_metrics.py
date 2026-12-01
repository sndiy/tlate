#!/usr/bin/env python3
"""Deterministic evaluation suite for PDF adaptive layout metrics (9 cases).

Measures acceptance metrics (a)-(i) across synthetic PDF fixtures covering hierarchy
preservation, multi-page role consistency, collision-free expansion vs. flagged overflow,
shorter-text size preservation, CJK (en->ja), RTL (en->ar), risky layout detection,
+25% expansion comparison (old fixed 0.90 scale vs. adaptive layout), and OCR-derived blocks.

Usage:
    python evals/run_layout_metrics.py [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from tlate.formats.base import ApplyOptions  # noqa: E402
from tlate.formats.pdf import PdfHandler  # noqa: E402
from tlate.ocr import OcrBox, OcrEngine, run_ocr  # noqa: E402
from tlate.pdf.metrics import evaluate_pdf_layout  # noqa: E402
from tlate.pdf.pymupdf_engine import PyMuPdfEngine, _build_css, _to_markup  # noqa: E402


def _make_png_bytes(width: int = 140, height: int = 70, rgb: tuple[int, int, int] = (45, 115, 195)) -> bytes:
    from PIL import Image

    img = Image.new("RGB", (width, height), rgb)
    try:
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    finally:
        img.close()


def _run_pdf_case(
    td: Path,
    case_id: str,
    src_pdf: Path,
    tr_fn,
    *,
    target_lang: str,
) -> dict:
    t0 = time.perf_counter()
    handler = PdfHandler()
    segs = handler.extract(src_pdf)
    translations = {s.id: tr_fn(s) for s in segs if s.status == "pending"}
    out_bytes, report = handler.render(src_pdf, segs, translations, ApplyOptions(lang=target_lang))
    out_pdf = td / f"{case_id}_out.pdf"
    out_pdf.write_bytes(out_bytes)

    eval_res = evaluate_pdf_layout(
        src_pdf,
        out_pdf,
        segs,
        translations,
        report,
        target_lang=target_lang,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "case_id": case_id,
        "target_lang": target_lang,
        "verdict": eval_res["verdict"],
        "checks": eval_res["checks"],
        "metrics": eval_res["metrics"],
        "role_size_changes": eval_res["role_size_changes"],
        "limitations": eval_res["limitations"],
        "layout_summary": report.metadata.get("layout_summary", {}),
        "elapsed_ms": elapsed_ms,
    }


def _build_case_01_hierarchy(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "01_hierarchy.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)

    # Colored header banner vector box + 21pt Title
    page.draw_rect(pymupdf.Rect(40, 38, 555, 92), color=(0.12, 0.28, 0.55), fill=(0.91, 0.95, 1.0))
    page.insert_textbox(pymupdf.Rect(50, 45, 540, 88), "Quarterly Engineering Report", fontsize=21)

    # 16pt Heading + 13pt Subheading
    page.insert_textbox(pymupdf.Rect(50, 108, 540, 140), "1. Architecture Overview", fontsize=16)
    page.insert_textbox(pymupdf.Rect(50, 150, 540, 178), "1.1 Pipeline Components", fontsize=13)

    # 10.5pt Body with URI link (dominant text length sets body_size=10.5)
    page.insert_textbox(
        pymupdf.Rect(50, 190, 540, 275),
        "This technical manual explains how the document pipeline extracts structured blocks, "
        "preserves formatting across languages, and verifies output quality for enterprise teams. "
        "See https://example.com/docs for full specifications and release milestones.",
        fontsize=10.5,
    )
    page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(78, 222, 238, 236), "uri": "https://example.com/docs"}
    )

    # Embedded PNG + 8.5pt Caption
    page.insert_image(pymupdf.Rect(50, 295, 190, 365), stream=_make_png_bytes())
    page.insert_textbox(
        pymupdf.Rect(50, 375, 450, 400),
        "Figure 1: System deployment diagram.",
        fontsize=8.5,
    )

    doc.set_toc([[1, "Quarterly Engineering Report", 1], [2, "1. Architecture Overview", 1]])
    doc.save(pdf)
    doc.close()

    tr_map = {
        "Quarterly Engineering Report": "Expanded Quarterly Engineering Report Overview",
        "1. Architecture Overview": "1. Expanded Architecture System Overview",
        "1.1 Pipeline Components": "1.1 Core Processing Pipeline Components",
        "Figure 1: System deployment diagram.": "Figure 1: Extended system deployment diagram.",
        "This technical manual explains": (
            "This detailed technical reference explains how the document processing pipeline "
            "extracts structured blocks, preserves cross-language layout hierarchy consistently, "
            "and verifies output quality across enterprise teams. Visit ⟦P1⟧ for complete "
            "specifications and operational release schedules."
        ),
    }

    def _tr(seg):
        for k, v in tr_map.items():
            if seg.text.startswith(k):
                return v
        return seg.text + " (expanded text)"

    return pdf, _tr


def _build_case_02_multipage(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "02_multipage.pdf"
    doc = pymupdf.open()
    for pno in range(1, 4):
        page = doc.new_page(width=595, height=842)
        page.insert_textbox(
            pymupdf.Rect(50, 50, 540, 82),
            f"Section {pno}: Operational Policy",
            fontsize=15,
        )
        page.insert_textbox(
            pymupdf.Rect(50, 100, 540, 175),
            f"Page {pno} standard body paragraph describing operational safeguards and compliance rules "
            f"for distributed teams working across regions.",
            fontsize=11,
        )
        page.insert_textbox(
            pymupdf.Rect(50, 200, 540, 275),
            f"Page {pno} secondary paragraph detailing verification checkpoints and review protocols "
            f"applied before publishing translated documents.",
            fontsize=11,
        )
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        if seg.loc.get("page") == 2 and seg.style.get("role") == "heading":
            return (
                "Section 2: Extended Operational Security Governance and Compliance Policy"
            )
        if seg.loc.get("page") == 3 and seg.style.get("role") == "body":
            return (
                f"{seg.text} Additional explanatory text on page 3 is intentionally extended "
                "significantly so body role font sizes harmonize across every document page."
            )
        return seg.text + " (extended)"

    return pdf, _tr


def _build_case_03_expand_overflow(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "03_expand_overflow.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 45, 540, 80), "Layout Expansion Test", fontsize=18)

    # Box 1: ample whitespace below -> Step 4 collision-free expansion
    page.insert_textbox(
        pymupdf.Rect(50, 100, 380, 132),
        "Expandable paragraph with free space below.",
        fontsize=11,
    )

    # Box 2: tight box boxed in by obstacle directly below and to the right -> Step 5 overflow flag
    page.insert_textbox(
        pymupdf.Rect(50, 380, 250, 408),
        "Tight boxed paragraph.",
        fontsize=11,
    )
    page.draw_rect(pymupdf.Rect(50, 412, 250, 455), color=(0.4, 0.4, 0.4), fill=(0.94, 0.94, 0.94))
    page.draw_rect(pymupdf.Rect(256, 380, 520, 455), color=(0.4, 0.4, 0.4), fill=(0.94, 0.94, 0.94))

    # Dominant body paragraph elsewhere to anchor role classification cleanly
    page.insert_textbox(
        pymupdf.Rect(50, 520, 540, 620),
        "Reference body paragraph establishing the baseline font size across the test page so "
        "every block role is classified deterministically during adaptive layout evaluation.",
        fontsize=11,
    )
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        if "Expandable" in seg.text:
            return (
                "Expandable paragraph extending smoothly into open whitespace below without "
                "colliding against nearby layout elements or shrinking font size excessively."
            )
        if "Tight boxed" in seg.text:
            return (
                "Very long constrained paragraph inside a narrow tight box completely surrounded by "
                "solid obstacles along the right and bottom edges so adaptive layout cannot expand "
                "collision-free and must emit an overflow flag without clipping any text."
            )
        if "Layout Expansion" in seg.text:
            return "Expanded Layout Test"
        return (
            "Reference body paragraph establishing baseline font size on the test page so every "
            "block role is classified consistently during adaptive layout evaluation."
        )

    return pdf, _tr


def _build_case_04_shorter(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "04_shorter.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 50, 540, 90),
        "Comprehensive Enterprise Deployment Summary",
        fontsize=20,
    )
    page.insert_textbox(
        pymupdf.Rect(50, 120, 540, 220),
        "This lengthy English source paragraph contains many descriptive phrases and technical "
        "clarifications that will be condensed into a much shorter target sentence while strictly "
        "keeping the original source font size without enlargement.",
        fontsize=12,
    )
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        if seg.style.get("role") == "title":
            return "Ringkasan"
        return "Teks singkat."

    return pdf, _tr


def _build_case_05_cjk_ja(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "05_cjk_ja.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(45, 45, 550, 88), color=(0.2, 0.35, 0.6), fill=(0.94, 0.96, 1.0))
    page.insert_textbox(pymupdf.Rect(55, 52, 540, 85), "System Architecture Guide", fontsize=18)
    page.insert_textbox(pymupdf.Rect(55, 102, 540, 132), "1. Multilingual Wrapping", fontsize=13.5)
    page.insert_textbox(
        pymupdf.Rect(55, 145, 420, 245),
        "This document describes how the multilingual layout engine handles line wrapping, "
        "font coverage, and spacing across Japanese paragraphs and structured headings.",
        fontsize=11,
    )
    page.insert_textbox(pymupdf.Rect(55, 260, 480, 285), "Figure 1: Layout pipeline overview.", fontsize=8.5)
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        role = seg.style.get("role")
        if role == "title":
            return "システム構成ガイド"
        if role == "heading":
            return "1. 多言語の折り返し処理"
        if role == "caption":
            return "図1: レイアウト処理の概要。"
        return (
            "この文書では、多言語レイアウトエンジンが日本語の段落や見出しにおける"
            "行折り返し、フォント網羅性、および余白調整をどのように処理するかを詳細に説明します。"
        )

    return pdf, _tr


def _build_case_06_rtl_ar(td: Path) -> tuple[Path, object]:
    import pymupdf

    pdf = td / "06_rtl_ar.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(55, 50, 540, 88), "System Architecture Guide", fontsize=18)
    page.insert_textbox(pymupdf.Rect(55, 105, 540, 135), "1. Core Overview", fontsize=14)
    page.insert_textbox(
        pymupdf.Rect(55, 150, 540, 240),
        "This paragraph explains how {service_name} processes document translation in 2026 "
        "while keeping layout hierarchy and bidirectional ordering consistent.",
        fontsize=11,
    )
    page.insert_textbox(pymupdf.Rect(55, 260, 480, 285), "Figure 1: Overview.", fontsize=9)
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        role = seg.style.get("role")
        if role == "title":
            return "دليل بنية النظام"
        if role == "heading":
            return "1. نظرة عامة"
        if role == "caption":
            return "الشكل 1: نظرة عامة."
        return (
            "تشرح هذه الفقرة كيف يعالج ⟦P1⟧ ترجمة المستندات في عام 2026 "
            "مع الحفاظ على تدرج الخطوط واتجاه النص."
        )

    return pdf, _tr


def _run_case_07_risky_inspect(td: Path) -> dict:
    import pymupdf
    from PIL import Image

    t0 = time.perf_counter()
    pdf = td / "07_risky_layouts.pdf"
    doc = pymupdf.open()

    # Page 1: Multi-column + text-over-image
    p1 = doc.new_page(width=595, height=842)
    p1.insert_textbox(
        pymupdf.Rect(40, 50, 270, 190),
        "First column paragraph containing enough words to represent a realistic multi-column block.",
        fontsize=11,
    )
    p1.insert_textbox(
        pymupdf.Rect(310, 50, 540, 190),
        "Second column paragraph containing enough words to represent a parallel multi-column block.",
        fontsize=11,
    )
    img = Image.new("RGB", (220, 110), (210, 225, 240))
    try:
        buf = BytesIO()
        img.save(buf, format="PNG")
        p1.insert_image(pymupdf.Rect(50, 240, 270, 350), stream=buf.getvalue())
    finally:
        img.close()
    p1.insert_text((70, 295), "Overlay text rendered on image", fontsize=12)

    # Grid table on page 1 -> fixed_table_cells
    for y in (420, 450, 480, 510):
        p1.draw_line((50, y), (450, y))
    for x in (50, 250, 450):
        p1.draw_line((x, 420), (x, 510))
    p1.insert_text((60, 440), "Column A", fontsize=10)
    p1.insert_text((260, 440), "Column B", fontsize=10)
    p1.insert_text((60, 470), "Row 1A", fontsize=10)
    p1.insert_text((260, 470), "Row 1B", fontsize=10)

    # Page 2: Rotated text + interactive AcroForm widget
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((110, 280), "Vertical rotated sidebar text", fontsize=12, rotate=90)
    widget = pymupdf.Widget()
    widget.field_name = "applicant_name"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(100, 380, 320, 412)
    widget.field_value = "Sample User"
    p2.add_widget(widget)

    doc.save(pdf)
    doc.close()

    info = PyMuPdfEngine().inspect(pdf)
    detected_kinds = sorted({item["kind"] for item in info.get("risky_layouts", [])})
    required_kinds = {
        "multi_column",
        "text_over_image",
        "rotated_or_vertical_text",
        "form_fields",
        "fixed_table_cells",
    }
    ok = required_kinds.issubset(set(detected_kinds))

    return {
        "case_id": "07_risky_layouts_inspect",
        "target_lang": "n/a",
        "verdict": "PASS" if ok else "FAIL",
        "checks": {"risky_layouts_detected": ok},
        "metrics": {
            "detected_risky_layouts": detected_kinds,
            "multi_column_pages": info.get("multi_column_pages", []),
            "text_over_image_pages": info.get("text_over_image_pages", []),
            "rotated_or_vertical_text_pages": info.get("rotated_or_vertical_text_pages", []),
            "form_field_pages": info.get("form_field_pages", []),
            "fixed_table_cell_pages": info.get("fixed_table_cell_pages", []),
        },
        "role_size_changes": [],
        "limitations": [] if ok else [f"Missing risky_layouts: {sorted(required_kinds - set(detected_kinds))}"],
        "layout_summary": {},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _run_case_08_plus25_comparison(td: Path) -> dict:
    """+25% expansion fixture comparing old fixed 0.90 scale (4/4 overflow) vs adaptive layout (0/4 overflow)."""
    import pymupdf

    from tlate.pdf import PdfEdit
    from tlate.protect import restore

    pdf = td / "08_plus25_expansion.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # 4 blocks where source text fits its tight bbox, with open whitespace below for Step 4 expansion
    page.insert_textbox(pymupdf.Rect(50, 45, 500, 82), "Project Overview Report", fontsize=20)
    page.insert_textbox(pymupdf.Rect(50, 140, 320, 165), "1. Core System Design", fontsize=14)
    page.insert_textbox(
        pymupdf.Rect(50, 240, 440, 290),
        "This specification explains how the processing pipeline extracts structured blocks "
        "and checks output fidelity across multiple enterprise target languages.",
        fontsize=11,
    )
    page.insert_textbox(
        pymupdf.Rect(50, 390, 440, 440),
        "Verification checkpoints confirm that figures, links, and formatting remain aligned "
        "after translating technical manuals into expanded target prose.",
        fontsize=11,
    )
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        role = seg.style.get("role")
        if role == "title":
            return "Comprehensive Project Overview Report Summary"
        if role == "heading":
            return "1. Core Distributed System Architecture Design"
        if "specification" in seg.text:
            return (
                "This technical specification explains in complete detail how the automated document "
                "processing pipeline extracts structured content blocks, preserves hierarchy, and "
                "verifies output fidelity across multiple enterprise target languages."
            )
        return (
            "Automated verification checkpoints confirm that embedded figures, hyperlinks, "
            "visual hierarchy, and paragraph formatting remain properly aligned after translating "
            "technical manuals into expanded target-language prose."
        )

    handler = PdfHandler()
    segs = handler.extract(pdf)
    block_segs = [s for s in segs if s.type == "block"]
    assert len(block_segs) == 4, f"Expected 4 blocks, got {len(block_segs)}"
    translations = {s.id: _tr(s) for s in segs if s.status == "pending"}

    # Measure old fixed 0.90 scale rule (fixed 0.90x font size, line_height=1.15, original bbox only)
    probe_doc = pymupdf.open()
    probe_page = probe_doc.new_page(width=595, height=842)
    old_overflow = 0
    try:
        for seg in block_segs:
            src_fs = float(seg.style.get("font_size", 11.0))
            x0, y0, x1, y1 = (float(v) for v in seg.loc["bbox"])
            w_rect = (x0, y0, max(x0 + 1.0, x1), max(y0 + 1.0, max(y1, min(834.0, y1 + 2.0))))
            ed = PdfEdit(
                page=1,
                segment_id=seg.id,
                bbox=tuple(float(v) for v in seg.loc["bbox"]),  # type: ignore[arg-type]
                text=restore(translations[seg.id], seg.protect),
                font_size=src_fs,
                color_rgb=(0.0, 0.0, 0.0),
                role=str(seg.style.get("role", "body")),
                target_lang="id",
            )
            css_090 = _build_css(ed, round(src_fs * 0.90, 2), 1.15)
            spare, _ = probe_page.insert_htmlbox(
                pymupdf.Rect(w_rect),
                _to_markup(ed.text, "id"),
                css=css_090,
                scale_low=1.0,
            )
            if spare < 0:
                old_overflow += 1
    finally:
        probe_doc.close()

    res = _run_pdf_case(td, "08_plus25_expansion_comparison", pdf, _tr, target_lang="id")
    adaptive_overflow = int(res["metrics"].get("overflow_flagged_count", 0))
    res["comparison"] = {
        "blocks_total": len(block_segs),
        "old_fixed_090_overflow": old_overflow,
        "adaptive_overflow": adaptive_overflow,
    }
    if old_overflow != len(block_segs) or adaptive_overflow != 0:
        res["verdict"] = "FAIL"
        res["limitations"].append(
            f"Expected old 0.90 scale overflow {len(block_segs)}/{len(block_segs)} and adaptive 0/{len(block_segs)}, "
            f"got old={old_overflow}, adaptive={adaptive_overflow}."
        )
    return res


def _run_case_09_ocr_derived_blocks(td: Path) -> dict:
    """Verify OCR-derived blocks pass through the same adaptive layout engine and metrics (a)-(i)."""
    import pymupdf
    from PIL import Image, ImageDraw

    class _DetOcrEngine(OcrEngine):
        name = "det_eval_ocr"

        def is_available(self) -> bool:
            return True

        def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
            w, h = image.size
            return [
                OcrBox(
                    (w * (50 / 595), h * (110 / 842), w * (390 / 595), h * (138 / 842)),
                    "Scanned Annual Report",
                    0.96,
                ),
                OcrBox(
                    (w * (50 / 595), h * (170 / 842), w * (330 / 595), h * (190 / 842)),
                    "1. Executive Summary",
                    0.94,
                ),
                OcrBox(
                    (w * (50 / 595), h * (220 / 842), w * (480 / 595), h * (236 / 842)),
                    "OCR extracted body text for {doc_id} describing baseline pipeline checks.",
                    0.91,
                ),
                OcrBox(
                    (w * (50 / 595), h * (340 / 842), w * (280 / 595), h * (352 / 842)),
                    "Figure 1: Scanned chart.",
                    0.89,
                ),
            ]

    t0 = time.perf_counter()
    pdf = td / "09_ocr_scanned.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # Decorative colored bar outside all OCR text bboxes (tests outside-text pixel preservation)
    page.draw_rect(pymupdf.Rect(40, 35, 555, 72), color=(0.1, 0.3, 0.6), fill=(0.90, 0.94, 1.0))

    # Scanned raster area covering the 4 OCR text regions
    scan_img = Image.new("RGB", (520, 320), (255, 255, 255))
    try:
        draw = ImageDraw.Draw(scan_img)
        draw.text((15, 20), "Scanned Annual Report", fill=(20, 20, 20))
        draw.text((15, 80), "1. Executive Summary", fill=(20, 20, 20))
        draw.text((15, 130), "OCR extracted body text...", fill=(20, 20, 20))
        draw.text((15, 240), "Figure 1: Scanned chart.", fill=(20, 20, 20))
        buf = BytesIO()
        scan_img.save(buf, format="PNG")
        page.insert_image(pymupdf.Rect(40, 95, 550, 415), stream=buf.getvalue())
    finally:
        scan_img.close()
    doc.save(pdf)
    doc.close()

    ocr_res = run_ocr(pdf, engine=_DetOcrEngine(), source_lang="en", target_lang="id", dpi=150)
    segs = ocr_res.segments

    def _tr(seg):
        role = seg.style.get("role")
        if role == "title":
            return "Comprehensive Scanned Annual Report Overview"
        if role == "heading":
            return "1. Detailed Executive Operational Summary"
        if role == "caption":
            return "Figure 1: Scanned operational overview chart."
        return (
            "OCR extracted body text for ⟦P1⟧ explaining how adaptive layout checks "
            "preserve role hierarchy and expand cleanly into whitespace."
        )

    translations = {s.id: _tr(s) for s in segs if s.status == "pending"}
    handler = PdfHandler()
    out_bytes, report = handler.render(pdf, segs, translations, ApplyOptions(lang="id"))
    out_pdf = td / "09_ocr_derived_blocks_out.pdf"
    out_pdf.write_bytes(out_bytes)

    eval_res = evaluate_pdf_layout(pdf, out_pdf, segs, translations, report, target_lang="id")
    has_ocr_flag = any(f.get("reason") == "ocr_overlay_replacement" for f in report.flags)
    roles_seen = {s.style.get("role") for s in segs}
    if not has_ocr_flag or not {"title", "heading", "body"}.issubset(roles_seen):
        eval_res["verdict"] = "FAIL"
        eval_res["limitations"].append(
            "OCR segments did not preserve classified roles or ocr_overlay_replacement flags."
        )

    return {
        "case_id": "09_ocr_derived_blocks",
        "target_lang": "id",
        "verdict": eval_res["verdict"],
        "checks": eval_res["checks"],
        "metrics": eval_res["metrics"],
        "role_size_changes": eval_res["role_size_changes"],
        "limitations": eval_res["limitations"],
        "layout_summary": report.metadata.get("layout_summary", {}),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _is_case_allowed(case: dict) -> bool:
    verdict = case["verdict"]
    if verdict == "PASS":
        return True
    if verdict == "LIMITED_FOR_PDF" and case["case_id"] == "06_rtl_arabic_en_ar":
        lims = " ".join(case.get("limitations", [])).lower()
        return "tounicode" in lims or "noto naskh arabic" in lims
    return False


def run_all() -> dict:
    """Run all 9 layout metric evaluation cases and return structured results."""
    cases: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)

        p1, tr1 = _build_case_01_hierarchy(td)
        cases.append(_run_pdf_case(td, "01_hierarchy_expansion_en_id", p1, tr1, target_lang="id"))

        p2, tr2 = _build_case_02_multipage(td)
        cases.append(_run_pdf_case(td, "02_multipage_role_consistency", p2, tr2, target_lang="id"))

        p3, tr3 = _build_case_03_expand_overflow(td)
        c3 = _run_pdf_case(td, "03_whitespace_expand_and_overflow", p3, tr3, target_lang="id")
        if c3["metrics"].get("overflow_flagged_count", 0) < 1 or c3["layout_summary"].get("blocks_expanded", 0) < 1:
            c3["verdict"] = "FAIL"
            c3["limitations"].append("Expected both Step 4 expansion and Step 5 overflow flag to trigger.")
        cases.append(c3)

        p4, tr4 = _build_case_04_shorter(td)
        c4 = _run_pdf_case(td, "04_shorter_text_keeps_size", p4, tr4, target_lang="id")
        if c4["metrics"].get("shorter_enlarged_count", 0) != 0 or c4["role_size_changes"]:
            c4["verdict"] = "FAIL"
            c4["limitations"].append("Shorter translation altered font size instead of keeping source size.")
        cases.append(c4)

        p5, tr5 = _build_case_05_cjk_ja(td)
        cases.append(_run_pdf_case(td, "05_cjk_japanese_en_ja", p5, tr5, target_lang="ja"))

        p6, tr6 = _build_case_06_rtl_ar(td)
        cases.append(_run_pdf_case(td, "06_rtl_arabic_en_ar", p6, tr6, target_lang="ar"))

        cases.append(_run_case_07_risky_inspect(td))
        cases.append(_run_case_08_plus25_comparison(td))
        cases.append(_run_case_09_ocr_derived_blocks(td))

    passed = sum(1 for c in cases if c["verdict"] == "PASS")
    limited = sum(1 for c in cases if c["verdict"] == "LIMITED_FOR_PDF")
    failed = sum(1 for c in cases if not _is_case_allowed(c))
    return {
        "cases": cases,
        "summary": {
            "total": len(cases),
            "passed": passed,
            "limited_for_pdf": limited,
            "failed": failed,
            "all_ok": failed == 0,
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run PDF adaptive layout metrics evaluation suite (9 cases).")
    ap.add_argument("--json", help="write full machine-readable results to this path")
    args = ap.parse_args(argv)

    report = run_all()
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{'CASE ID':<34} {'LANG':<5} {'VERDICT':<16} {'PIX_DIFF%':<10} {'STDDEV':<8} {'MATCH':<7} {'MS':>7}")
    print("-" * 96)
    for c in report["cases"]:
        m = c["metrics"]
        pix = f"{m['outside_text_pixel_diff_pct']:.4f}" if "outside_text_pixel_diff_pct" in m else "n/a"
        std = f"{m['max_role_size_stddev_pt']:.4f}" if "max_role_size_stddev_pt" in m else "n/a"
        mat = f"{m['text_match_ratio']:.4f}" if "text_match_ratio" in m else "n/a"
        print(
            f"{c['case_id']:<34} {c['target_lang']:<5} {c['verdict']:<16} "
            f"{pix:<10} {std:<8} {mat:<7} {c['elapsed_ms']:>7.1f}"
        )
        if c["limitations"]:
            for lim in c["limitations"]:
                print(f"  -> limitation: {lim}")

    ar_case = next((c for c in report["cases"] if c["case_id"] == "06_rtl_arabic_en_ar"), None)
    if ar_case is not None:
        print("\n06_rtl_arabic_en_ar measured checks (a)-(i):", json.dumps(ar_case["checks"]))
        print("06_rtl_arabic_en_ar measured metrics:", json.dumps(ar_case["metrics"], ensure_ascii=False))

    cmp_case = next((c for c in report["cases"] if c["case_id"] == "08_plus25_expansion_comparison"), None)
    if cmp_case is not None and "comparison" in cmp_case:
        cmp_d = cmp_case["comparison"]
        print(
            f"\n08_plus25_expansion_comparison: "
            f"old_fixed_090={cmp_d['old_fixed_090_overflow']}/{cmp_d['blocks_total']} overflowed "
            f"vs adaptive={cmp_d['adaptive_overflow']}/{cmp_d['blocks_total']} overflowed"
        )

    s = report["summary"]
    print(f"\nSummary: {s['passed']} PASS, {s['limited_for_pdf']} LIMITED_FOR_PDF, {s['failed']} unexpected FAIL.")
    return 0 if s["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
