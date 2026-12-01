"""Tests for PDF adaptive layout evaluation metrics (Step 2) and 7-case metric suite."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from tlate.formats.base import ApplyOptions
from tlate.formats.pdf import PdfHandler
from tlate.pdf.metrics import evaluate_pdf_layout
from tlate.pdf.pymupdf_engine import PyMuPdfEngine

pymupdf = pytest.importorskip("pymupdf", reason="PDF adaptive layout tests require optional [pdf] extra")

ROOT = Path(__file__).resolve().parents[1]


def _load_eval_module():
    path = ROOT / "evals" / "run_layout_metrics.py"
    spec = importlib.util.spec_from_file_location("run_layout_metrics", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _render_and_eval(
    tmp_path: Path,
    src_pdf: Path,
    tr_fn,
    *,
    target_lang: str = "id",
    name: str = "out",
) -> tuple[dict, dict, Path]:
    handler = PdfHandler()
    segs = handler.extract(src_pdf)
    translations = {s.id: tr_fn(s) for s in segs if s.status == "pending"}
    out_bytes, report = handler.render(src_pdf, segs, translations, ApplyOptions(lang=target_lang))
    out_pdf = tmp_path / f"{name}.pdf"
    out_pdf.write_bytes(out_bytes)
    metrics = evaluate_pdf_layout(
        src_pdf,
        out_pdf,
        segs,
        translations,
        report,
        target_lang=target_lang,
    )
    return metrics, report.metadata.get("layout_summary", {}), out_pdf


def test_metrics_hierarchy_expansion_links_bookmarks_and_pixel_diff(tmp_path):
    pdf = tmp_path / "hierarchy.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(40, 38, 555, 92), color=(0.12, 0.28, 0.55), fill=(0.91, 0.95, 1.0))
    page.insert_textbox(pymupdf.Rect(50, 45, 540, 88), "Quarterly Engineering Report", fontsize=21)
    page.insert_textbox(pymupdf.Rect(50, 108, 540, 140), "1. Architecture Overview", fontsize=16)
    page.insert_textbox(pymupdf.Rect(50, 150, 540, 178), "1.1 Pipeline Components", fontsize=13)
    page.insert_textbox(
        pymupdf.Rect(50, 190, 540, 275),
        "This technical manual explains how the pipeline extracts structured blocks and verifies "
        "layout integrity across languages. Visit https://example.com/docs for release details.",
        fontsize=10.5,
    )
    page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(78, 222, 238, 236), "uri": "https://example.com/docs"}
    )
    img = Image.new("RGB", (120, 60), (45, 115, 195))
    try:
        buf = BytesIO()
        img.save(buf, format="PNG")
        page.insert_image(pymupdf.Rect(50, 295, 170, 355), stream=buf.getvalue())
    finally:
        img.close()
    page.insert_textbox(pymupdf.Rect(50, 365, 450, 390), "Figure 1: Deployment diagram.", fontsize=8.5)
    doc.set_toc([[1, "Quarterly Engineering Report", 1], [2, "1. Architecture Overview", 1]])
    doc.save(pdf)
    doc.close()

    tr_map = {
        "Quarterly Engineering Report": "Expanded Quarterly Engineering Report Overview",
        "1. Architecture Overview": "1. Expanded Architecture System Overview",
        "1.1 Pipeline Components": "1.1 Core Processing Pipeline Components",
        "Figure 1: Deployment diagram.": "Figure 1: Extended deployment diagram.",
        "This technical manual": (
            "This detailed technical manual explains how the processing pipeline extracts structured "
            "blocks and verifies cross-language layout integrity. Visit ⟦P1⟧ for release details."
        ),
    }

    def _tr(seg):
        for k, v in tr_map.items():
            if seg.text.startswith(k):
                return v
        return seg.text

    res, _, _ = _render_and_eval(tmp_path, pdf, _tr, target_lang="id")
    assert res["verdict"] == "PASS"
    assert all(res["checks"].values())
    m = res["metrics"]
    assert m["page_count_diff"] == 0
    assert m["max_page_size_delta_pt"] <= 0.1
    assert m["hierarchy_inversions"] == 0
    assert m["outside_text_pixel_diff_pct"] <= 0.5
    assert m["links_source"] == 1 and m["links_output"] == 1
    assert m["bookmarks_source"] == 2 and m["bookmarks_output"] == 2 and m["bookmarks_translated"] == 2
    assert m["max_role_size_stddev_pt"] <= 0.5
    assert m["text_match_ratio"] >= 0.95
    assert m["placeholders_intact"] is True


def test_metrics_multipage_role_harmonization_and_shorter_text_keeps_size(tmp_path):
    pdf_multi = tmp_path / "multipage.pdf"
    doc = pymupdf.open()
    for pno in range(1, 4):
        page = doc.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(50, 50, 540, 82), f"Section {pno}: Policy", fontsize=15)
        page.insert_textbox(
            pymupdf.Rect(50, 100, 540, 175),
            f"Page {pno} body paragraph explaining standard security checkpoints and validation rules.",
            fontsize=11,
        )
    doc.save(pdf_multi)
    doc.close()

    def _tr_multi(seg):
        if seg.loc.get("page") == 2 and seg.style.get("role") == "heading":
            return "Section 2: Extended Operational Security Governance and Compliance Policy"
        if seg.loc.get("page") == 3 and seg.style.get("role") == "body":
            return (
                f"{seg.text} Additional sentence on page three intentionally extended longer "
                "to test role font-size harmonization across all document pages."
            )
        return seg.text + " (extended)"

    res_multi, _, _ = _render_and_eval(tmp_path, pdf_multi, _tr_multi, target_lang="id", name="multi_out")
    assert res_multi["verdict"] == "PASS"
    assert res_multi["metrics"]["max_role_size_stddev_pt"] <= 0.5
    assert res_multi["metrics"]["hierarchy_inversions"] == 0

    pdf_short = tmp_path / "shorter.pdf"
    doc2 = pymupdf.open()
    p2 = doc2.new_page(width=595, height=842)
    p2.insert_textbox(pymupdf.Rect(50, 50, 540, 90), "Comprehensive Enterprise Deployment Summary", fontsize=20)
    p2.insert_textbox(
        pymupdf.Rect(50, 120, 540, 210),
        "This lengthy English source paragraph will be translated into a concise target phrase "
        "while preserving the exact source font size without enlarging any block.",
        fontsize=12,
    )
    doc2.save(pdf_short)
    doc2.close()

    res_short, summary_short, _ = _render_and_eval(
        tmp_path,
        pdf_short,
        lambda s: "Ringkasan" if s.style.get("role") == "title" else "Teks singkat.",
        target_lang="id",
        name="short_out",
    )
    assert res_short["verdict"] == "PASS"
    assert res_short["metrics"]["shorter_enlarged_count"] == 0
    assert res_short["role_size_changes"] == []
    assert summary_short["role_sizes"] == {"title": 20.0, "body": 12.0}


def test_metrics_step4_expansion_vs_step5_flagged_overflow(tmp_path):
    pdf = tmp_path / "expand_overflow.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 45, 540, 80), "Expansion Test", fontsize=18)
    page.insert_textbox(pymupdf.Rect(50, 100, 380, 132), "Expandable paragraph with free space below.", fontsize=11)
    page.insert_textbox(pymupdf.Rect(50, 380, 250, 408), "Tight boxed paragraph.", fontsize=11)
    page.draw_rect(pymupdf.Rect(50, 412, 250, 455), color=(0.4, 0.4, 0.4), fill=(0.94, 0.94, 0.94))
    page.draw_rect(pymupdf.Rect(256, 380, 520, 455), color=(0.4, 0.4, 0.4), fill=(0.94, 0.94, 0.94))
    page.insert_textbox(
        pymupdf.Rect(50, 520, 540, 620),
        "Reference body paragraph establishing the baseline font size across the test page.",
        fontsize=11,
    )
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        if "Expandable" in seg.text:
            return (
                "Expandable paragraph extending smoothly into open whitespace below without "
                "colliding against other layout elements on the page."
            )
        if "Tight boxed" in seg.text:
            return (
                "Very long paragraph inside a narrow constrained box surrounded by obstacles on "
                "right and bottom sides so adaptive overflow flagging triggers without clipping "
                "or overlapping neighboring boxes."
            )
        if "Expansion Test" in seg.text:
            return "Expansion Test Title"
        return "Reference paragraph establishing the baseline font size on the test page."

    res, summary, _ = _render_and_eval(tmp_path, pdf, _tr, target_lang="id")
    assert res["verdict"] == "PASS"
    assert summary["blocks_expanded"] >= 1
    assert res["metrics"]["overflow_flagged_count"] >= 1
    assert res["metrics"]["clipped_blocks"] == 0
    assert res["metrics"]["overlap_pairs"] == 0
    assert res["metrics"]["below_min_unflagged_count"] == 0


def test_metrics_japanese_cjk_glyph_coverage_and_text_match(tmp_path):
    pdf = tmp_path / "cjk_ja.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(55, 52, 540, 85), "System Architecture Guide", fontsize=18)
    page.insert_textbox(pymupdf.Rect(55, 102, 540, 132), "1. Line Wrapping", fontsize=13.5)
    page.insert_textbox(
        pymupdf.Rect(55, 145, 420, 245),
        "This document describes how the multilingual layout engine handles Japanese wrapping.",
        fontsize=11,
    )
    page.insert_textbox(pymupdf.Rect(55, 260, 480, 285), "Figure 1: Pipeline overview.", fontsize=8.5)
    doc.save(pdf)
    doc.close()

    def _tr(seg):
        role = seg.style.get("role")
        if role == "title":
            return "システム構成ガイド"
        if role == "heading":
            return "1. 行折り返し処理"
        if role == "caption":
            return "図1: 処理の概要。"
        return "この文書では、多言語レイアウトエンジンが日本語の折り返しとフォント網羅性をどう処理するかを説明します。"

    res, _, out_pdf = _render_and_eval(tmp_path, pdf, _tr, target_lang="ja", name="ja_out")
    assert res["verdict"] == "PASS"
    assert res["metrics"]["missing_glyph_count"] == 0
    assert res["metrics"]["text_match_ratio"] >= 0.95
    assert res["metrics"]["outside_text_pixel_diff_pct"] <= 0.5

    d_out = pymupdf.open(out_pdf)
    try:
        font_names = {f[3] for f in d_out[0].get_fonts(full=True)}
        assert any("Droid Sans Fallback" in name for name in font_names)
    finally:
        d_out.close()


def test_metrics_arabic_rtl_alignment_and_honest_limitation(tmp_path):
    pdf = tmp_path / "rtl_ar.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(55, 50, 540, 88), "System Architecture Guide", fontsize=18)
    page.insert_textbox(pymupdf.Rect(55, 105, 540, 135), "1. Core Overview", fontsize=14)
    page.insert_textbox(
        pymupdf.Rect(55, 150, 540, 240),
        "This paragraph explains how {service_name} processes document translation in 2026 "
        "while preserving layout hierarchy, typography, and bidirectional text ordering.",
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
        return "تشرح هذه الفقرة كيف يعالج ⟦P1⟧ ترجمة المستندات في عام 2026."

    res, _, out_pdf = _render_and_eval(tmp_path, pdf, _tr, target_lang="ar", name="ar_out")
    assert res["verdict"] in ("LIMITED_FOR_PDF", "PASS")
    for k in "abcdefgh":
        assert res["checks"][k] is True
    assert res["metrics"]["placeholders_intact"] is True
    assert res["metrics"]["missing_glyph_count"] == 0
    if res["verdict"] == "LIMITED_FOR_PDF":
        assert any("Noto Naskh Arabic" in lim or "ToUnicode" in lim for lim in res["limitations"])

    # Verify visual RTL right alignment in rendered output (flush-right against source bbox right edge)
    d_out = pymupdf.open(out_pdf)
    try:
        blocks = [b for b in d_out[0].get_text("dict")["blocks"] if b["type"] == 0]
        assert len(blocks) >= 3
        assert max(b["bbox"][2] for b in blocks) > 400.0
    finally:
        d_out.close()


def test_metrics_detects_missing_placeholder_as_fail(tmp_path):
    pdf = tmp_path / "fail_ph.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 100, 500, 160), "Deploy {service_name} safely.", fontsize=12)
    doc.save(pdf)
    doc.close()

    # Deliberately drop the placeholder in the translated output while target_lang is Arabic
    res, _, _ = _render_and_eval(
        tmp_path,
        pdf,
        lambda s: "نشر الخدمة بأمان.",
        target_lang="ar",
        name="fail_ph_out",
    )
    assert res["metrics"]["placeholders_intact"] is False
    assert res["checks"]["i"] is False
    assert res["verdict"] == "FAIL"


def test_inspect_detects_all_four_risky_layouts(tmp_path):
    pdf = tmp_path / "risky_all.pdf"
    doc = pymupdf.open()

    p1 = doc.new_page(width=595, height=842)
    p1.insert_textbox(
        pymupdf.Rect(40, 50, 270, 190),
        "Left column paragraph with enough words to trigger multi-column detection reliably.",
        fontsize=11,
    )
    p1.insert_textbox(
        pymupdf.Rect(310, 50, 540, 190),
        "Right column paragraph with enough words to trigger multi-column detection reliably.",
        fontsize=11,
    )
    img = Image.new("RGB", (200, 100), (200, 220, 240))
    try:
        buf = BytesIO()
        img.save(buf, format="PNG")
        p1.insert_image(pymupdf.Rect(50, 240, 250, 340), stream=buf.getvalue())
    finally:
        img.close()
    p1.insert_text((70, 290), "Text over raster image", fontsize=12)

    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((100, 280), "Rotated vertical label", fontsize=12, rotate=90)
    widget = pymupdf.Widget()
    widget.field_name = "reviewer_name"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(100, 380, 300, 410)
    widget.field_value = "Reviewer"
    p2.add_widget(widget)

    doc.save(pdf)
    doc.close()

    info = PyMuPdfEngine().inspect(pdf)
    kinds = {item["kind"] for item in info["risky_layouts"]}
    assert {"multi_column", "text_over_image", "rotated_or_vertical_text", "form_fields"}.issubset(kinds)


def test_eval_run_layout_metrics_run_all_passes():
    mod = _load_eval_module()
    report = mod.run_all()
    assert report["summary"]["total"] == 9
    assert report["summary"]["failed"] == 0
    assert report["summary"]["all_ok"] is True
    for case in report["cases"]:
        assert case["verdict"] in ("PASS", "LIMITED_FOR_PDF")

    risky_case = next(c for c in report["cases"] if c["case_id"] == "07_risky_layouts_inspect")
    assert "fixed_table_cells" in risky_case["metrics"]["detected_risky_layouts"]

    cmp_case = next(c for c in report["cases"] if c["case_id"] == "08_plus25_expansion_comparison")
    assert cmp_case["verdict"] == "PASS"
    assert cmp_case["comparison"] == {
        "blocks_total": 4,
        "old_fixed_090_overflow": 4,
        "adaptive_overflow": 0,
    }

    ocr_case = next(c for c in report["cases"] if c["case_id"] == "09_ocr_derived_blocks")
    assert ocr_case["verdict"] == "PASS"
    assert all(ocr_case["checks"].values())


def test_ocr_derived_blocks_adaptive_layout_and_metrics(tmp_path):
    from PIL import ImageDraw

    from tlate.ocr import OcrBox, OcrEngine, run_ocr

    class _StubOcrEngine(OcrEngine):
        name = "stub_adaptive_ocr"

        def is_available(self) -> bool:
            return True

        def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
            w, h = image.size
            return [
                OcrBox(
                    (w * (50 / 595), h * (110 / 842), w * (390 / 595), h * (138 / 842)),
                    "Scanned Policy Title",
                    0.95,
                ),
                OcrBox(
                    (w * (50 / 595), h * (170 / 842), w * (330 / 595), h * (190 / 842)),
                    "1. Scope Overview",
                    0.93,
                ),
                OcrBox(
                    (w * (50 / 595), h * (220 / 842), w * (480 / 595), h * (236 / 842)),
                    "Body line one for {system_id} in scanned document.",
                    0.91,
                ),
                OcrBox(
                    (w * (50 / 595), h * (290 / 842), w * (480 / 595), h * (306 / 842)),
                    "Body line two in scanned document.",
                    0.90,
                ),
                OcrBox((w * (50 / 595), h * (380 / 842), w * (280 / 595), h * (392 / 842)), "Figure 1: Diagram.", 0.89),
            ]

    pdf = tmp_path / "scanned_adaptive.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(40, 35, 555, 72), color=(0.1, 0.3, 0.6), fill=(0.90, 0.94, 1.0))
    scan_img = Image.new("RGB", (520, 360), (255, 255, 255))
    try:
        draw = ImageDraw.Draw(scan_img)
        draw.text((20, 20), "Scanned Policy Title", fill=(20, 20, 20))
        buf = BytesIO()
        scan_img.save(buf, format="PNG")
        page.insert_image(pymupdf.Rect(40, 95, 550, 455), stream=buf.getvalue())
    finally:
        scan_img.close()
    doc.save(pdf)
    doc.close()

    ocr_res = run_ocr(pdf, engine=_StubOcrEngine(), source_lang="en", target_lang="id", dpi=150)
    segs = ocr_res.segments
    roles = [s.style.get("role") for s in segs]
    assert roles == ["title", "heading", "body", "body", "caption"]

    translations = {}
    for seg in segs:
        role = seg.style.get("role")
        if role == "title":
            translations[seg.id] = "Expanded Scanned Policy Document Title"
        elif role == "heading":
            translations[seg.id] = "1. Extended Scope and Architecture Overview"
        elif role == "caption":
            translations[seg.id] = "Figure 1: Expanded diagram."
        elif "⟦P1⟧" in seg.text:
            translations[seg.id] = (
                "Expanded body line one for ⟦P1⟧ inside the scanned document requiring "
                "role harmonization and collision-free whitespace expansion."
            )
        else:
            translations[seg.id] = "Expanded body line two in scanned document."

    handler = PdfHandler()
    out_bytes, report = handler.render(pdf, segs, translations, ApplyOptions(lang="id"))
    out_pdf = tmp_path / "scanned_adaptive_out.pdf"
    out_pdf.write_bytes(out_bytes)

    assert any(f.get("reason") == "ocr_overlay_replacement" for f in report.flags)
    summary = report.metadata["layout_summary"]
    rs = summary["role_sizes"]
    assert rs["title"] > rs["heading"] > rs["body"] > rs["caption"]

    metrics = evaluate_pdf_layout(pdf, out_pdf, segs, translations, report, target_lang="id")
    assert metrics["verdict"] == "PASS"
    assert all(metrics["checks"].values())
    assert metrics["metrics"]["max_role_size_stddev_pt"] <= 0.5
    assert metrics["metrics"]["outside_text_pixel_diff_pct"] <= 0.5
    assert metrics["metrics"]["placeholders_intact"] is True


def test_metrics_module_lazy_imports():
    code = (
        "import sys; "
        "sys.modules['pymupdf'] = None; "
        "sys.modules['pypdfium2'] = None; "
        "import tlate.pdf.metrics; "
        "print('OK')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
