"""Resource limits, archive safety, oversized-segment flagging, and streaming memory tests (Phase P3b)."""

from __future__ import annotations

import tracemalloc
import zipfile
from io import BytesIO

import pytest
from ooxml_fixtures import write_docx
from PIL import Image

from tlate.cli import main as cli_main
from tlate.errors import ExitCode, ResourceLimitError, SafetyError
from tlate.images import inspect_embedded_images
from tlate.limits import (
    ResourceLimits,
    check_file_size,
    check_image_pixels,
    check_page_count,
    check_segment_count,
    check_zip_safety,
    flag_oversized_segment,
)
from tlate.pipeline import extract_file, stream_extract_to
from tlate.segments import Segment, meta_path_for, read_segments, stream_write_segments


def _make_minimal_docx_bytes(body_text: str = "Hello world.") -> bytes:
    buf = BytesIO()
    write_docx(buf, paragraphs=[body_text])
    return buf.getvalue()


def _png_bytes(w: int, h: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), (30, 90, 180)).save(buf, format="PNG")
    return buf.getvalue()


def test_zip_bomb_rejected_ratio_and_uncompressed_size(tmp_path, monkeypatch):
    # High compression ratio (> 100:1 on > 1 MiB entry)
    bomb = tmp_path / "bomb_ratio.docx"
    base_bytes = _make_minimal_docx_bytes()
    with zipfile.ZipFile(BytesIO(base_bytes), "r") as zin, zipfile.ZipFile(
        bomb, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info.filename))
        zout.writestr("word/zeros.bin", b"\x00" * 1_500_000)

    with pytest.raises(ResourceLimitError) as exc_info:
        check_zip_safety(bomb)
    assert exc_info.value.exit_code == ExitCode.SAFETY == 4
    assert cli_main(["inspect", str(bomb), "--to", "id"]) == ExitCode.SAFETY
    assert cli_main(["extract", str(bomb), "--out", str(tmp_path / "out.jsonl"), "--to", "id"]) == ExitCode.SAFETY

    # Excessive uncompressed size (with modest ratio using non-compressible/small limit)
    size_bomb = tmp_path / "bomb_size.docx"
    with zipfile.ZipFile(BytesIO(base_bytes), "r") as zin, zipfile.ZipFile(
        size_bomb, "w", compression=zipfile.ZIP_STORED
    ) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info.filename))
        zout.writestr("word/payload.bin", b"A" * 600_000)

    with pytest.raises(ResourceLimitError):
        check_zip_safety(size_bomb, ResourceLimits(max_zip_uncompressed_bytes=500_000))
    monkeypatch.setenv("TLATE_MAX_ZIP_UNCOMPRESSED_BYTES", "500000")
    assert cli_main(["inspect", str(size_bomb), "--to", "id"]) == ExitCode.SAFETY


@pytest.mark.parametrize("bad_entry", ["../escape.txt", "/abs.txt", "sub\\..\\escape.txt"])
def test_zip_path_traversal_rejected(tmp_path, bad_entry):
    bad_docx = tmp_path / "traversal.docx"
    with zipfile.ZipFile(BytesIO(_make_minimal_docx_bytes()), "r") as zin, zipfile.ZipFile(
        bad_docx, "w"
    ) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info.filename))
        zout.writestr(bad_entry, "malicious")

    with pytest.raises(SafetyError) as exc_info:
        check_zip_safety(bad_docx)
    assert exc_info.value.exit_code == ExitCode.SAFETY == 4
    assert not isinstance(exc_info.value, ResourceLimitError)
    assert cli_main(["inspect", str(bad_docx), "--to", "id"]) == ExitCode.SAFETY
    assert cli_main(["extract", str(bad_docx), "--out", str(tmp_path / "segs.jsonl"), "--to", "id"]) == ExitCode.SAFETY


def test_oversized_image_pixels_rejected(tmp_path, monkeypatch):
    with pytest.raises(ResourceLimitError) as exc_info:
        check_image_pixels(10_000, 10_000, ResourceLimits(max_image_pixels=50_000_000))
    assert exc_info.value.exit_code == ExitCode.SAFETY == 4

    docx_path = tmp_path / "big_img.docx"
    write_docx(docx_path, paragraphs=["Image below."], images=[(_png_bytes(200, 200), "")])

    with pytest.raises(ResourceLimitError):
        inspect_embedded_images(docx_path, "docx", limits=ResourceLimits(max_image_pixels=10_000))

    monkeypatch.setenv("TLATE_MAX_IMAGE_PIXELS", "10000")
    assert cli_main(["inspect", str(docx_path), "--to", "id"]) == ExitCode.SAFETY


def test_max_file_size_pages_and_segments_rejected(tmp_path):
    big_txt = tmp_path / "big.txt"
    big_txt.write_text(("This is a line of English text.\n\n" * 60), encoding="utf-8")

    # Max file size via limits and CLI --max-file-mb
    with pytest.raises(ResourceLimitError):
        check_file_size(big_txt, ResourceLimits(max_file_bytes=200))
    assert cli_main(["inspect", str(big_txt), "--to", "id", "--max-file-mb", "0.0001"]) == ExitCode.SAFETY
    assert (
        cli_main(
            ["extract", str(big_txt), "--out", str(tmp_path / "s1.jsonl"), "--to", "id", "--max-file-mb", "0.0001"]
        )
        == 4
    )

    # Max segments via limits and CLI --max-segments
    with pytest.raises(ResourceLimitError):
        check_segment_count(10, ResourceLimits(max_segments=5))
    assert cli_main(["inspect", str(big_txt), "--to", "id", "--max-segments", "5"]) == ExitCode.SAFETY
    seg_limited = tmp_path / "s_limited.jsonl"
    assert (
        cli_main(["extract", str(big_txt), "--out", str(seg_limited), "--to", "id", "--max-segments", "5"])
        == ExitCode.SAFETY
    )
    assert not meta_path_for(seg_limited).exists()

    seg_out = tmp_path / "s_ok.jsonl"
    assert cli_main(["extract", str(big_txt), "--out", str(seg_out), "--to", "id"]) == ExitCode.OK
    assert cli_main(["batch", str(seg_out), "--max-segments", "5"]) == ExitCode.SAFETY

    # Max pages via limits and CLI --max-pages on multi-page PDF
    with pytest.raises(ResourceLimitError):
        check_page_count(5, ResourceLimits(max_pages=3))

    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "three_pages.pdf"
    pdf = pymupdf.open()
    for pno in range(1, 4):
        page = pdf.new_page(width=595, height=842)
        page.insert_textbox(
            pymupdf.Rect(50, 60, 540, 160),
            f"Page {pno} contains enough selectable English text to test page limits properly.",
            fontsize=12,
        )
    pdf.save(pdf_path)
    pdf.close()

    assert cli_main(["inspect", str(pdf_path), "--to", "id", "--max-pages", "2"]) == ExitCode.SAFETY
    assert cli_main(["ocr", str(pdf_path), "--out", str(tmp_path / "pdf.jsonl"), "--to", "id", "--max-pages", "2"]) == 4


def test_oversized_single_segment_flagged_not_trimmed(tmp_path, monkeypatch):
    long_text = "word " * 80  # 400 chars
    seg = Segment(id="s1", type="paragraph", text=long_text)
    flag_oversized_segment(seg, ResourceLimits(max_segment_chars=120))
    assert "oversized_segment" in seg.style["review_flags"]
    assert seg.style["char_count"] == len(long_text)
    assert seg.text == long_text

    md_path = tmp_path / "long.md"
    md_path.write_text("# Title\n\n" + long_text + "\n", encoding="utf-8")
    monkeypatch.setenv("TLATE_MAX_SEGMENT_CHARS", "120")
    _, segs, _ = extract_file(md_path)
    assert "oversized_segment" in segs[1].style["review_flags"]
    assert len(segs[1].text) == len(long_text)


def test_streaming_extraction_bounded_memory(tmp_path):
    # 1. Pure generator streaming via stream_write_segments
    def _gen():
        for i in range(6000):
            yield Segment(
                id=f"g{i:05d}",
                type="paragraph",
                text=f"Synthetic paragraph number {i} for bounded memory streaming verification.",
            )

    gen_out = tmp_path / "stream_gen.jsonl"
    tracemalloc.start()
    _, _, gen_meta = stream_write_segments(gen_out, _gen(), {"format": "markdown"})
    _, gen_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert gen_meta["segment_count"] == 6000
    assert gen_peak < 8 * 1024 * 1024

    # 2. stream_extract_to on a large synthetic Markdown fixture (~1,500 paragraphs, ~250 KB)
    large_md = tmp_path / "large.md"
    lines = ["# Large Synthetic Document\n\n"]
    for i in range(1500):
        lines.append(f"Paragraph {i}: This synthetic sentence verifies streaming extraction memory bounds.\n\n")
    large_md.write_text("".join(lines), encoding="utf-8")

    out_segs = tmp_path / "large.segments.jsonl"
    ckpt = tmp_path / "large.ckpt.jsonl"
    tracemalloc.start()
    segs, meta = stream_extract_to(large_md, out_segs, checkpoint_path=ckpt)
    _, extract_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert meta["segment_count"] == 1501
    assert len(segs) == 1501
    assert len(read_segments(out_segs)) == 1501
    assert extract_peak < 32 * 1024 * 1024
