"""Tests for PDF adaptive layout, font coverage, risky layout inspection, and bookmarks (Step 1)."""

from __future__ import annotations

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest
from helpers import cli, run_roundtrip
from PIL import Image

from tlate.formats.base import ApplyOptions
from tlate.formats.pdf import PdfHandler
from tlate.images import export_flagged_crops
from tlate.pdf import PdfBlock
from tlate.pdf.fonts import FONT_REGISTRY, check_glyph_coverage, line_break_css
from tlate.pdf.layout import (
    ACCEPTANCE_THRESHOLDS,
    ROLE_HIERARCHY,
    AdaptiveLayoutConfig,
    classify_roles,
    compute_role_min_size,
    enforce_hierarchy_sizes,
    find_collision_free_expansion,
)
from tlate.pdf.pymupdf_engine import PyMuPdfEngine
from tlate.segments import Segment

pymupdf = pytest.importorskip("pymupdf", reason="PDF layout tests require optional [pdf] extra")


def test_role_classification_hierarchy():
    blocks = [
        PdfBlock(1, 0, (50, 40, 500, 70), "Document Title", 20.0, (0, 0, 0)),
        PdfBlock(1, 1, (50, 90, 500, 110), "1. Main Section Heading", 15.0, (0, 0, 0)),
        PdfBlock(1, 2, (50, 120, 400, 136), "1.1 Bold Subheading", 12.0, (0, 0, 0), bold=True),
        PdfBlock(
            1,
            3,
            (50, 150, 540, 260),
            "This is a long body paragraph that sets the character-weighted median body font size "
            "for the entire document so all other roles are classified relative to it accurately.",
            12.0,
            (0, 0, 0),
        ),
        PdfBlock(1, 4, (50, 280, 350, 295), "Figure 1: Architecture overview.", 11.2, (0, 0, 0)),
        PdfBlock(1, 5, (50, 780, 450, 795), "1. Footnote at the bottom of the page.", 9.0, (0, 0, 0)),
    ]
    classify_roles(blocks, {1: 842.0})
    assert [b.role for b in blocks] == ["title", "heading", "subheading", "body", "caption", "footnote"]


def test_enforce_hierarchy_sizes_never_enlarges_or_inverts():
    cfg = AdaptiveLayoutConfig()
    source = {
        "title": 18.0,
        "heading": 14.0,
        "subheading": 12.0,
        "body": 11.0,
        "caption": 9.0,
        "footnote": 8.0,
    }
    # Title shrunk heavily; enforce_hierarchy_sizes must cascade down and never exceed source
    proposed = {
        "title": 11.5,
        "heading": 14.0,
        "subheading": 12.0,
        "body": 11.0,
        "caption": 9.0,
        "footnote": 8.5,
    }
    out = enforce_hierarchy_sizes(proposed, source, cfg)
    for role in ROLE_HIERARCHY:
        assert out[role] <= source[role]
    assert out["title"] > out["heading"] > out["subheading"] > out["body"] > out["caption"] >= out["footnote"]

    # Caption & footnote may share size at footnote_min when body shrinks low
    tight_src = {"body": 7.5, "caption": 7.0, "footnote": 6.5}
    tight_prop = {"body": 7.0, "caption": 6.5, "footnote": 6.5}
    tight_out = enforce_hierarchy_sizes(tight_prop, tight_src, cfg)
    assert tight_out["body"] > tight_out["caption"] >= tight_out["footnote"]


def test_compute_role_min_size_ratios_and_floors():
    cfg = AdaptiveLayoutConfig()
    # 0.75x for title, 0.70x for other roles
    assert compute_role_min_size("title", 20.0, cfg) == 15.0
    assert compute_role_min_size("title", 15.0, cfg) == 12.0  # absolute floor
    assert compute_role_min_size("title", 10.5, cfg) == 10.5  # never enlarges above source
    assert compute_role_min_size("heading", 16.0, cfg) == 11.2
    assert compute_role_min_size("subheading", 14.0, cfg) == 9.8
    assert compute_role_min_size("body", 12.0, cfg) == 8.4
    assert compute_role_min_size("body", 9.5, cfg) == 7.0  # 7.0pt body floor
    assert compute_role_min_size("body", 6.5, cfg) == 6.5  # never enlarges above source
    assert compute_role_min_size("caption", 10.0, cfg) == 7.0
    assert compute_role_min_size("caption", 8.5, cfg) == 6.5
    assert compute_role_min_size("caption", 6.0, cfg) == 6.0
    assert compute_role_min_size("footnote", 9.0, cfg) == 6.3
    assert compute_role_min_size("footnote", 7.5, cfg) == 6.0
    assert compute_role_min_size("footnote", 5.5, cfg) == 5.5


def test_cjk_nospace_wrapping_and_rotated_flag(tmp_path):
    pdf = tmp_path / "cjk_rot.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 50, 220, 120), "Short label", fontsize=11)
    page.insert_text((450, 300), "Rotated Note", fontsize=10, rotate=90)
    doc.save(pdf)
    doc.close()

    h = PdfHandler()
    segs = h.extract(pdf)
    tr = {
        segs[0].id: "これはスペースを含まない非常に長い日本語の文字列であり折り返しを確認します。",
        segs[1].id: "Translated rotated note",
    }
    data, report = h.render(pdf, segs, tr, ApplyOptions(lang="ja"))
    out = tmp_path / "out.pdf"
    out.write_bytes(data)
    assert any(f.get("reason") == "rotated_or_vertical_text" for f in report.flags)
    d_out = pymupdf.open(out)
    try:
        assert d_out.page_count == 1
        txt = "".join((d_out[0].get_text("text") or "").split())
        assert "日本語の文字列" in txt
    finally:
        d_out.close()


def test_find_collision_free_expansion_respects_obstacles_margins_and_reading_order():
    rect = (50.0, 100.0, 250.0, 140.0)
    page_rect = (0.0, 0.0, 595.0, 842.0)
    obstacles = [
        (50.0, 200.0, 250.0, 240.0),  # obstacle below
        (300.0, 100.0, 450.0, 180.0),  # obstacle to the right
    ]
    cands = find_collision_free_expansion(
        rect,
        page_rect,
        obstacles,
        next_reading_y0=180.0,
        min_gap=2.0,
    )
    assert len(cands) > 0
    # Sorted by smallest area increase
    areas = [(c[2] - c[0]) * (c[3] - c[1]) for c in cands]
    assert areas == sorted(areas)
    for cx0, cy0, cx1, cy1 in cands:
        assert cx1 <= 595.0 - 8.0 + 1e-6
        assert cy1 <= 842.0 - 8.0 + 1e-6
        assert cy1 <= 180.0 - 2.0 + 1e-6  # respects next_reading_y0 - min_gap
        # Must not overlap padded obstacles
        for ox0, oy0, ox1, oy1 in obstacles:
            assert not (cx0 < ox1 + 2.0 and cx1 > ox0 - 2.0 and cy0 < oy1 + 2.0 and cy1 > oy0 - 2.0)


def test_fonts_glyph_coverage_and_css_line_breaking():
    assert "helv" in FONT_REGISTRY and "cjk" in FONT_REGISTRY and "Noto Naskh Arabic" in FONT_REGISTRY
    assert ACCEPTANCE_THRESHOLDS["page_count_diff_max"] == 0

    latin_ok = check_glyph_coverage("Halo dunia! Café — 100%", "id")
    assert latin_ok["covered"] is True
    assert latin_ok["missing_chars"] == []
    assert latin_ok["font_family"] == "Nimbus Sans"

    cjk_ok = check_glyph_coverage("日本語テスト 123", "ja")
    assert cjk_ok["covered"] is True
    assert cjk_ok["font_family"] == "Droid Sans Fallback"

    ar_ok = check_glyph_coverage("مرحبا بالعالم", "ar")
    assert ar_ok["covered"] is True
    assert ar_ok["font_family"] == "Noto Naskh Arabic"

    missing = check_glyph_coverage("Hello 😀", "en")
    assert missing["covered"] is False
    assert "😀" in missing["missing_chars"]

    assert "overflow-wrap: anywhere" in line_break_css("ja")
    assert "word-break: break-all" in line_break_css("zh-Hans")
    rtl_css = line_break_css("ar", align="left")
    assert "direction: rtl" in rtl_css and "text-align: right;" in rtl_css
    rtl_center = line_break_css("he", align="center")
    assert "text-align: center;" in rtl_center
    assert "overflow-wrap: break-word" in line_break_css("id", align="justify")


def test_pdf_inspect_risky_layouts(tmp_path):
    pdf = tmp_path / "risky.pdf"
    doc = pymupdf.open()

    # Page 1: Multi-column + text over image + table grid
    p1 = doc.new_page(width=595, height=842)
    p1.insert_textbox(
        pymupdf.Rect(40, 50, 270, 200),
        "Left column paragraph with enough words to represent a realistic first column block in a document.",
        fontsize=11,
    )
    p1.insert_textbox(
        pymupdf.Rect(310, 50, 540, 200),
        "Right column paragraph with enough words to represent a realistic second column block in a document.",
        fontsize=11,
    )
    img = Image.new("RGB", (200, 100), (200, 220, 240))
    buf = BytesIO()
    img.save(buf, format="PNG")
    p1.insert_image(pymupdf.Rect(50, 250, 250, 350), stream=buf.getvalue())
    p1.insert_text((70, 300), "Text overlapping raster image", fontsize=12)

    # Grid lines for table on page 1
    for y in (420, 450, 480, 510):
        p1.draw_line((50, y), (450, y))
    for x in (50, 250, 450):
        p1.draw_line((x, 420), (x, 510))
    p1.insert_text((60, 440), "Header A", fontsize=10)
    p1.insert_text((260, 440), "Header B", fontsize=10)
    p1.insert_text((60, 470), "Value 1", fontsize=10)
    p1.insert_text((260, 470), "Value 2", fontsize=10)

    # Page 2: Rotated text + interactive form widget
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((100, 300), "Rotated vertical label", fontsize=12, rotate=90)
    widget = pymupdf.Widget()
    widget.field_name = "user_name"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(100, 400, 300, 430)
    widget.field_value = "Alice"
    p2.add_widget(widget)

    doc.set_toc([[1, "First Section", 1], [1, "Second Section", 2]])
    doc.save(pdf)
    doc.close()

    info = PyMuPdfEngine().inspect(pdf)
    assert info["bookmarks"] == 2
    assert 1 in info["multi_column_pages"]
    assert 1 in info["text_over_image_pages"]
    assert 1 in info["fixed_table_cell_pages"]
    assert 2 in info["rotated_or_vertical_text_pages"]
    assert 2 in info["form_field_pages"]
    kinds = {item["kind"] for item in info["risky_layouts"]}
    assert kinds == {
        "multi_column",
        "text_over_image",
        "rotated_or_vertical_text",
        "form_fields",
        "fixed_table_cells",
    }


def test_pdf_role_harmonization_expansion_and_bookmarks_roundtrip(tmp_path):
    pdf = tmp_path / "layout_doc.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 70), "Annual Report", fontsize=18)
    # Tight 2-line body block 1 (constrained below by body block 2)
    page.insert_textbox(
        pymupdf.Rect(50, 110, 420, 155),
        "First short body paragraph here. Second sentence fits neatly on line two.",
        fontsize=12,
    )
    # Body block 2 with ample whitespace below it
    page.insert_textbox(
        pymupdf.Rect(50, 180, 420, 215),
        "Second short body paragraph here.",
        fontsize=12,
    )
    page.insert_text((50, 500), "Figure 1: Summary chart.", fontsize=10)
    doc.set_toc([[1, "Annual Report", 1]])
    doc.save(pdf)
    doc.close()

    h = PdfHandler()
    segs = h.extract(pdf)
    block_segs = [s for s in segs if s.type == "block"]
    bm_segs = [s for s in segs if s.type == "bookmark"]
    assert len(bm_segs) == 1 and bm_segs[0].id == "pdfbm0001"
    assert block_segs[0].style["role"] == "title"
    assert block_segs[1].style["role"] == "body"
    assert block_segs[2].style["role"] == "body"
    assert block_segs[3].style["role"] == "caption"
    assert "font_name" in block_segs[0].style and "align" in block_segs[0].style

    # Expand body block 1 slightly so body role harmonizes down, and expand body block 2 heavily into whitespace
    translations = {
        block_segs[0].id: "Annual Report",
        block_segs[1].id: (
            "First body paragraph slightly longer than source text so body font size harmonizes down."
        ),
        block_segs[2].id: (
            "Second body paragraph sufficiently long to require downward box expansion into open "
            "whitespace below without colliding against other elements on the same page."
        ),
        block_segs[3].id: "Figure 1: Summary chart.",
        bm_segs[0].id: "Annual Report",
    }
    data, report = h.render(pdf, segs, translations, ApplyOptions(lang="id"))
    out_pdf = tmp_path / "out.pdf"
    out_pdf.write_bytes(data)

    assert "layout_summary" in report.metadata
    summary = report.metadata["layout_summary"]
    assert summary["bookmarks_updated"] == 1
    role_sizes = summary["role_sizes"]
    assert role_sizes["title"] > role_sizes["body"] > role_sizes["caption"]

    d_out = pymupdf.open(out_pdf)
    try:
        assert d_out.get_toc(simple=True) == [[1, "Annual Report", 1]]
        normalized_txt = " ".join(d_out[0].get_text("text").split())
        assert "Second body" in normalized_txt
        assert "whitespace below" in normalized_txt
        assert report.flags == []
        assert summary["blocks_expanded"] >= 1
    finally:
        d_out.close()


def test_cli_apply_includes_layout_metadata(tmp_path):
    pdf = tmp_path / "doc.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((50, 70), "Title Here", fontsize=18)
    p.insert_textbox(pymupdf.Rect(50, 120, 450, 160), "Body text paragraph.", fontsize=12)
    doc.set_toc([[1, "Title Here", 1]])
    doc.save(pdf)
    doc.close()

    res = run_roundtrip(pdf, tmp_path, translate=lambda s: s.text + " (translated)")
    assert res[3].report.metadata.get("layout_summary", {}).get("bookmarks_updated") == 1

    # Also check CLI cmd_apply JSON output includes layout_metadata
    r_init = cli("init", pdf, "--to", "id", "--out-root", tmp_path / "ws")
    assert r_init.returncode == 0
    ws = Path(r_init.stdout.strip())
    r_ext = cli("extract", pdf, "--result", ws)
    assert r_ext.returncode == 0
    seg_lines = (ws / "work" / "segments.jsonl").read_text(encoding="utf-8").splitlines()
    tr_lines = [
        json.dumps({"id": json.loads(ln)["id"], "text": json.loads(ln)["text"] + " (ID)"})
        for ln in seg_lines
    ]
    tr_dir = ws / "work" / "translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    (tr_dir / "b1.jsonl").write_text("\n".join(tr_lines) + "\n", encoding="utf-8")
    r_app = cli("apply", "--result", ws)
    assert r_app.returncode == 0, r_app.stderr
    payload = json.loads(r_app.stdout)
    assert "layout_metadata" in payload
    assert payload["layout_metadata"]["layout_summary"]["bookmarks_updated"] == 1


def test_export_flagged_crops_accepts_adaptive_overflow_reason(tmp_path):
    pdf = tmp_path / "crop.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((50, 100), "Flagged overflow block", fontsize=12)
    doc.save(pdf)
    doc.close()

    seg = Segment(
        id="pdf0001",
        type="block",
        text="Flagged overflow block",
        style={"review_flags": ["overflow_after_adaptive_fit"]},
        loc={"page": 1, "bbox": [45.0, 80.0, 220.0, 115.0]},
    )
    crops = export_flagged_crops(pdf, [seg], tmp_path / "crops")
    assert len(crops) == 1 and crops[0].is_file()


def test_zero_core_deps_lazy_imports():
    code = (
        "import sys; "
        "sys.modules['pymupdf'] = None; "
        "import tlate.pdf, tlate.pdf.layout, tlate.pdf.fonts; "
        "print('OK')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
