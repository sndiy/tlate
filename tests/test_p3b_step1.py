"""Tests for Phase P3b Step 1: limits, skip rules, checkpoints, images, streaming, and alt-text."""

from __future__ import annotations

import json
import zipfile
from io import BytesIO

import pytest
from ooxml_fixtures import write_docx, write_pptx
from PIL import Image

from tlate.checkpoint import ExtractCheckpoint, SegmentStateLog
from tlate.errors import (
    BudgetExceededError,
    ExitCode,
    OverwriteRefusedError,
    ResourceLimitError,
    SafetyError,
)
from tlate.formats.base import ApplyOptions
from tlate.formats.epub import EpubHandler
from tlate.formats.ooxml import DocxHandler, PptxHandler
from tlate.formats.subtitles import SrtHandler, VttHandler
from tlate.images import export_flagged_crops, inspect_embedded_images
from tlate.limits import (
    ResourceLimits,
    check_file_size,
    check_image_pixels,
    check_page_count,
    check_segment_count,
    check_zip_safety,
    flag_oversized_segment,
)
from tlate.ocr import OcrBox, OcrEngine, run_ocr
from tlate.pipeline import apply_translations, stream_extract_to
from tlate.segments import Segment, read_meta, read_segments, read_translations, stream_write_segments
from tlate.skip_rules import classify_skip_reason


def test_error_exit_codes_and_subclasses():
    assert ExitCode.BUDGET == 7
    assert ResourceLimitError("too big").exit_code == ExitCode.SAFETY == 4
    assert issubclass(ResourceLimitError, SafetyError)
    assert BudgetExceededError("over budget").exit_code == ExitCode.BUDGET == 7


def test_resource_limits_and_checks(tmp_path, monkeypatch):
    monkeypatch.setenv("TLATE_MAX_PAGES", "12")
    monkeypatch.setenv("TLATE_MAX_SEGMENTS", "50")
    lim = ResourceLimits.from_env(max_file_bytes=1024)
    assert lim.max_pages == 12
    assert lim.max_segments == 50
    assert lim.max_file_bytes == 1024

    p = tmp_path / "small.txt"
    p.write_bytes(b"hello")
    assert check_file_size(p, lim) == 5

    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * 2048)
    with pytest.raises(ResourceLimitError):
        check_file_size(big, lim)

    check_page_count(12, lim)
    with pytest.raises(ResourceLimitError):
        check_page_count(13, lim)

    check_segment_count(50, lim)
    with pytest.raises(ResourceLimitError):
        check_segment_count(51, lim)

    check_image_pixels(100, 100, ResourceLimits(max_image_pixels=10_000))
    with pytest.raises(ResourceLimitError):
        check_image_pixels(101, 100, ResourceLimits(max_image_pixels=10_000))


@pytest.mark.parametrize(
    "bad_name",
    ["../evil.txt", "a\\..\\evil.txt", "/etc/passwd", "C:evil.txt"],
)
def test_check_zip_safety_rejects_path_traversal(tmp_path, bad_name):
    zp = tmp_path / "bad.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr(bad_name, "boom")
    with pytest.raises(SafetyError) as exc_info:
        check_zip_safety(zp)
    assert not isinstance(exc_info.value, ResourceLimitError)


def test_check_zip_safety_limits(tmp_path):
    zp = tmp_path / "many.zip"
    with zipfile.ZipFile(zp, "w") as z:
        for i in range(5):
            z.writestr(f"f{i}.txt", "hi")
    with pytest.raises(ResourceLimitError):
        check_zip_safety(zp, ResourceLimits(max_zip_entries=4))

    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("zeros.bin", b"\x00" * 1_200_000)
    with pytest.raises(ResourceLimitError):
        check_zip_safety(bomb, ResourceLimits(max_zip_ratio=10.0))
    with pytest.raises(ResourceLimitError):
        check_zip_safety(bomb, ResourceLimits(max_zip_uncompressed_bytes=500_000))


def test_flag_oversized_segment():
    seg = Segment(id="s1", type="p", text="a" * 20)
    flag_oversized_segment(seg, ResourceLimits(max_segment_chars=10))
    assert seg.style["review_flags"] == ["oversized_segment"]
    assert seg.style["char_count"] == 20


def test_classify_skip_reason_conservative():
    assert classify_skip_reason("") == "empty_or_whitespace"
    assert classify_skip_reason("   \n\t ") == "empty_or_whitespace"
    assert classify_skip_reason("⟦S1⟧   ⟦/S1⟧") == "empty_or_whitespace"
    assert classify_skip_reason("⟦P1⟧") == "url_or_email_or_path"
    assert classify_skip_reason("https://example.com/docs") == "url_or_email_or_path"
    assert classify_skip_reason("user@example.com") == "url_or_email_or_path"
    assert classify_skip_reason("2026-11-29") == "date_or_timestamp"
    assert classify_skip_reason("29/11/2026") == "date_or_timestamp"
    assert classify_skip_reason("00:12:34,500") == "date_or_timestamp"
    assert classify_skip_reason("1,234.56") == "numbers_or_symbols_only"
    assert classify_skip_reason("$49.99") == "numbers_or_symbols_only"
    assert classify_skip_reason("snake_case_id") == "code_or_identifier"
    assert classify_skip_reason("camelCaseVar") == "code_or_identifier"
    assert classify_skip_reason("CONSTANT_NAME") == "code_or_identifier"
    assert classify_skip_reason("pkg.mod.Class") == "code_or_identifier"
    assert classify_skip_reason("--cli-flag") == "code_or_identifier"
    assert classify_skip_reason("com.example.app") == "code_or_identifier"

    # Conservative non-skips
    assert classify_skip_reason("Hello") is None
    assert classify_skip_reason("SUMMARY") is None
    assert classify_skip_reason("Dashboard") is None
    assert classify_skip_reason("100 km") is None

    # Already target language
    assert (
        classify_skip_reason(
            "Dies ist ein sehr wichtiges Dokument für unser Team und alle Mitarbeiter.",
            source_lang="en",
            target_lang="de",
        )
        == "already_target_language"
    )
    assert (
        classify_skip_reason(
            "Dies ist ein sehr wichtiges Dokument für unser Team und alle Mitarbeiter.",
            source_lang="auto",
            target_lang="de",
        )
        == "already_target_language"
    )
    assert (
        classify_skip_reason(
            "これは日本語のテスト用の長い文章であり翻訳は不要です。",
            source_lang="en",
            target_lang="ja",
        )
        == "already_target_language"
    )
    assert classify_skip_reason("これは日本語と English mixed text.", source_lang="en", target_lang="ja") is None
    assert classify_skip_reason("Zu kurz", source_lang="en", target_lang="de") is None


def test_segment_skip_reason_and_stream_write_and_compact_translations(tmp_path):
    segs = [
        Segment(id="s1", type="p", text="Hello world"),
        Segment(id="s2", type="p", text="123", status="skip", skip_reason="numbers_or_symbols_only"),
    ]
    out = tmp_path / "segs.jsonl"
    _, mp, meta = stream_write_segments(out, iter(segs), {"format": "txt"})
    assert meta["segment_count"] == 2
    assert meta["pending_count"] == 1
    assert meta["skip_count"] == 1
    assert meta["skipped_by_reason"] == {"numbers_or_symbols_only": 1}
    assert meta["estimated_input_tokens"] > 0

    loaded = read_segments(out)
    assert loaded[0].skip_reason is None
    assert '"skip_reason"' not in out.read_text(encoding="utf-8").splitlines()[0]
    assert loaded[1].skip_reason == "numbers_or_symbols_only"
    assert read_meta(out)["skip_count"] == 1

    with pytest.raises(OverwriteRefusedError):
        stream_write_segments(out, iter(segs), {"format": "txt"})

    tr = tmp_path / "tr.jsonl"
    tr.write_text(
        json.dumps({"i": "s1", "t": "Halo dunia"}) + "\n" + json.dumps({"id": "s3", "text": "Tes"}) + "\n",
        encoding="utf-8",
    )
    assert read_translations(tr) == {"s1": "Halo dunia", "s3": "Tes"}


def test_checkpoint_and_state_log(tmp_path):
    log = SegmentStateLog(tmp_path / "state.jsonl")
    log.record("s1", "pending")
    log.record("s1", "done")
    log.record("s2", "flagged", reason="low_ocr_confidence")
    latest = log.latest_states()
    assert latest["s1"]["state"] == "done"
    assert latest["s2"]["state"] == "flagged"
    assert latest["s2"]["reason"] == "low_ocr_confidence"

    ckpt = ExtractCheckpoint(tmp_path / "ckpt.jsonl")
    ckpt.write_header(source_sha256="abc123", fmt="docx", source_lang="en", target_lang="id")
    ckpt.record_unit("part:word/document.xml", [Segment(id="dx0001", type="paragraph", text="Hello")])
    header, units = ckpt.load(expected_sha256="abc123", expected_format="docx")
    assert header is not None and "part:word/document.xml" in units
    with pytest.raises(SafetyError):
        ckpt.load(expected_sha256="different_sha")


def _png_bytes(w: int, h: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), (50, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def test_docx_and_pptx_alt_text_roundtrip_and_image_inspection(tmp_path):
    docx_path = tmp_path / "with_img.docx"
    write_docx(
        docx_path,
        paragraphs=["Document body text."],
        images=[(_png_bytes(16, 16), ""), (_png_bytes(160, 90), "Workflow architecture diagram")],
    )

    img_info = inspect_embedded_images(docx_path, "docx")
    assert img_info["count"] == 2
    assert img_info["decorative_skipped"] == 1
    assert img_info["alt_texts"] == ["Workflow architecture diagram"]

    h = DocxHandler()
    segs = h.extract(docx_path)
    assert segs == list(h.iter_extract(docx_path))
    alt_segs = [s for s in segs if s.type == "alt_text"]
    assert len(alt_segs) == 1 and alt_segs[0].text == "Workflow architecture diagram"
    out_docx = tmp_path / "out.docx"
    data, _ = h.render(
        docx_path,
        segs,
        {segs[0].id: "Teks isi dokumen.", alt_segs[0].id: "Diagram arsitektur alur kerja"},
        ApplyOptions(),
    )
    out_docx.write_bytes(data)
    assert any(s.text == "Diagram arsitektur alur kerja" for s in h.extract(out_docx) if s.type == "alt_text")

    # PPTX alt-text roundtrip
    pptx_path = tmp_path / "with_img.pptx"
    write_pptx(pptx_path, slides=[{"images": [(_png_bytes(120, 80), "Quarterly chart")]}])

    ph = PptxHandler()
    psegs = ph.extract(pptx_path)
    assert psegs == list(ph.iter_extract(pptx_path))
    p_alt = [s for s in psegs if s.type == "alt_text"]
    assert len(p_alt) == 1
    pdata, _ = ph.render(pptx_path, psegs, {p_alt[0].id: "Grafik kuartalan"}, ApplyOptions())
    out_pptx = tmp_path / "out.pptx"
    out_pptx.write_bytes(pdata)
    assert any(s.text == "Grafik kuartalan" for s in ph.extract(out_pptx) if s.type == "alt_text")


def test_html_images_and_subtitles_and_epub_iter_extract(tmp_path):
    html_file = tmp_path / "a.html"
    html_file.write_text(
        '<html><body><img src="icon.png" width="16" height="16"><img src="hero.png" alt="Hero banner"></body></html>',
        encoding="utf-8",
    )
    info = inspect_embedded_images(html_file, "html")
    assert info["count"] == 2 and info["decorative_skipped"] == 1 and info["alt_texts"] == ["Hero banner"]

    srt = tmp_path / "a.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nHello world.\n\n2\n00:00:04,000 --> 00:00:06,000\nLine two.\n",
        encoding="utf-8",
    )
    sh = SrtHandler()
    assert list(sh.iter_extract(srt)) == sh.extract(srt)

    vtt = tmp_path / "a.vtt"
    vtt.write_text("WEBVTT\n\n00:01.000 --> 00:03.000\nHello VTT.\n", encoding="utf-8")
    vh = VttHandler()
    assert list(vh.iter_extract(vtt)) == vh.extract(vtt)

    epub = tmp_path / "book.epub"
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("OEBPS/ch1.xhtml", "<html><body><p>Chapter one.</p></body></html>")
    eh = EpubHandler()
    assert list(eh.iter_extract(epub)) == eh.extract(epub)


def test_stream_extract_resume_and_apply_state_log(tmp_path):
    src = tmp_path / "doc.txt"
    src.write_text("First English sentence.\n\n2026-11-29\n\nSecond English sentence.\n", encoding="utf-8")
    ckpt_path = tmp_path / "extract.ckpt.jsonl"
    seg_path = tmp_path / "segs.jsonl"

    segs, meta = stream_extract_to(src, seg_path, checkpoint_path=ckpt_path)
    assert meta["skip_count"] == 1
    assert segs[1].status == "skip" and segs[1].skip_reason == "date_or_timestamp"
    assert ckpt_path.is_file()

    # Resume with pre-existing checkpoint
    seg_path2 = tmp_path / "segs2.jsonl"
    segs2, _ = stream_extract_to(src, seg_path2, checkpoint_path=ckpt_path, resume=True)
    assert [s.id for s in segs2] == [s.id for s in segs]

    state_log = SegmentStateLog(tmp_path / "state.jsonl")
    out_txt = tmp_path / "out.txt"
    apply_translations(
        src,
        seg_path,
        {segs[0].id: "Kalimat Inggris pertama.", segs[2].id: "Kalimat Inggris kedua."},
        out_txt,
        state_log=state_log,
    )
    states = state_log.latest_states()
    assert states[segs[0].id]["state"] == "done"
    assert states[segs[1].id]["state"] == "skip"
    assert states[segs[2].id]["state"] == "done"


def test_ocr_checkpoint_resume_and_flagged_crops(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "scan2.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=595, height=842)
        buf = _png_bytes(600, 200)
        page.insert_image(pymupdf.Rect(50, 80, 545, 240), stream=buf)
    doc.save(pdf_path)
    doc.close()

    class _CountingOcr(OcrEngine):
        name = "counting"

        def __init__(self):
            self.calls = 0

        def is_available(self) -> bool:
            return True

        def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
            self.calls += 1
            w, h = image.size
            conf = 0.55 if self.calls == 1 else 0.92
            return [OcrBox((w * 0.1, h * 0.1, w * 0.8, h * 0.2), f"Detected line {self.calls}", conf)]

    ckpt = tmp_path / "ocr.ckpt.jsonl"
    crops = tmp_path / "crops"
    eng1 = _CountingOcr()
    res1 = run_ocr(pdf_path, engine=eng1, dpi=120, min_confidence=0.75, checkpoint_path=ckpt, crop_dir=crops)
    assert eng1.calls == 2
    assert len(res1.low_confidence_ids) == 1
    assert len(list(crops.glob("*.png"))) == 1
    with Image.open(next(crops.glob("*.png"))) as cim:
        assert max(cim.size) <= 512

    # Simulate partial checkpoint with only page 1 saved: page 2 only should invoke OCR engine
    ckpt_partial = tmp_path / "ocr_partial.ckpt.jsonl"
    lines = ckpt.read_text(encoding="utf-8").splitlines()
    ckpt_partial.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
    eng2 = _CountingOcr()
    res2 = run_ocr(pdf_path, engine=eng2, dpi=120, min_confidence=0.75, checkpoint_path=ckpt_partial, resume=True)
    assert eng2.calls == 1  # page 1 skipped!
    assert len(res2.segments) == 2

    # Also test standalone export_flagged_crops & PDF image inspection
    crops2 = tmp_path / "crops2"
    exported = export_flagged_crops(pdf_path, res1.segments, crops2, max_side=256, dpi=120)
    assert len(exported) == 1
    pdf_imgs = inspect_embedded_images(pdf_path, "pdf")
    assert pdf_imgs["count"] == 2
