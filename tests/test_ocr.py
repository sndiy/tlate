"""Tests for Phase P3 hybrid OCR pipeline (pypdfium2 + pluggable OcrEngine + tlate ocr)."""

from __future__ import annotations

import json
import sys
from io import BytesIO
from pathlib import Path

import pytest
from helpers import cli
from PIL import Image, ImageDraw

from tlate.cli import main as cli_main
from tlate.errors import DependencyMissingError, EncryptedInputError, OverwriteRefusedError
from tlate.ocr import (
    OcrBox,
    OcrEngine,
    TesseractOcrEngine,
    TesserocrEngine,
    get_ocr_engine,
    ocr_to_segments,
    register_ocr_engine,
    run_ocr,
)
from tlate.ocr.engines import (
    _OCR_ENGINES,
    _map_tesseract_lang,
    _parse_rapidocr_result,
    _parse_tesseract_data,
    find_tessdata_dir,
)
from tlate.ocr.pipeline import _is_text_garbled
from tlate.ocr.render import check_pdf_access_pypdfium2

pymupdf = pytest.importorskip("pymupdf", reason="OCR fixture generation/apply tests require optional [pdf] extra")


def _make_text_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 60, 540, 180),
        "This pure text layer PDF contains enough selectable characters to avoid OCR completely.",
        fontsize=12,
    )
    page.insert_textbox(
        pymupdf.Rect(50, 200, 540, 280),
        "Second paragraph in the same document with normal punctuation and URL https://example.com/guide.",
        fontsize=12,
    )
    doc.save(path)
    doc.close()
    return path


def _render_banner_image(text: str, width: int = 800, height: int = 240) -> bytes:
    img = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, width - 20, height - 20), outline=(40, 40, 40), width=2)
    draw.text((40, 90), text, fill=(10, 10, 10))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    img_bytes = _render_banner_image("Scanned invoice total is 4200 USD", width=900, height=300)
    page.insert_image(pymupdf.Rect(50, 80, 545, 245), stream=img_bytes)
    doc.save(path)
    doc.close()
    return path


def _make_mixed_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 60, 540, 160),
        "Header paragraph from real text layer with more than forty characters for routing.",
        fontsize=12,
    )
    img_bytes = _render_banner_image("Diagram caption inside raster image", width=900, height=240)
    page.insert_image(pymupdf.Rect(50, 320, 545, 480), stream=img_bytes)
    doc.save(path)
    doc.close()
    return path


def _make_encrypted_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), "Confidential", fontsize=12)
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    doc.close()
    return path


class _FakeOcrEngine(OcrEngine):
    name = "fakeocr"

    def __init__(self, boxes_fn):
        self._boxes_fn = boxes_fn
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
        self.calls += 1
        return self._boxes_fn(image, lang)


def test_pure_text_pdf_uses_text_layer_and_skips_ocr_engine(tmp_path):
    src = _make_text_pdf(tmp_path / "text.pdf")
    fake = _FakeOcrEngine(lambda img, lang: [OcrBox((10, 10, 100, 40), "Should not run", 0.99)])

    res = run_ocr(src, engine=fake, source_lang="en", target_lang="id")

    assert res.page_modes == {1: "text_layer"}
    assert res.meta["page_modes"] == {"1": "text_layer"}
    assert fake.calls == 0
    assert len(res.segments) >= 2
    assert all(s.style["ocr_source"] == "text_layer" for s in res.segments)
    assert all(s.style["ocr_confidence"] == 1.0 for s in res.segments)
    assert any("https://example.com/guide" in s.protect.values() for s in res.segments)


def test_scanned_pdf_runs_ocr_flags_low_confidence_and_writes_overlay(tmp_path):
    src = _make_scanned_pdf(tmp_path / "scan.pdf")
    overlay_dir = tmp_path / "overlays"

    def boxes_fn(img, _lang):
        w, h = img.size
        return [
            OcrBox((w * 0.10, h * 0.12, w * 0.85, h * 0.18), "Scanned invoice header", 0.94),
            OcrBox((w * 0.10, h * 0.20, w * 0.65, h * 0.25), "Blurry total 4200 USD", 0.52),
        ]

    fake = _FakeOcrEngine(boxes_fn)
    seg_path = tmp_path / "segments.jsonl"
    res = ocr_to_segments(
        src,
        seg_path,
        engine=fake,
        source_lang="en",
        target_lang="id",
        dpi=150,
        min_confidence=0.75,
        overlay_dir=overlay_dir,
    )

    assert fake.calls == 1
    assert res.page_modes == {1: "ocr"}
    assert len(res.segments) == 2
    assert res.segments[0].style["review_flags"] == []
    assert res.segments[1].style["review_flags"] == ["low_ocr_confidence"]
    assert res.low_confidence_ids == [res.segments[1].id]
    assert res.meta["low_confidence_segments"] == [res.segments[1].id]
    assert len(res.overlay_files) == 1
    assert res.overlay_files[0].is_file()
    with Image.open(res.overlay_files[0]) as ov:
        assert ov.format == "PNG"
        assert ov.width > 100 and ov.height > 100

    # Exclusive write invariant: re-running to same path must refuse overwrite
    with pytest.raises(OverwriteRefusedError):
        ocr_to_segments(src, seg_path, engine=fake)


def test_mixed_pdf_merges_text_layer_and_filters_overlapping_ocr(tmp_path):
    src = _make_mixed_pdf(tmp_path / "mixed.pdf")

    def boxes_fn(img, _lang):
        w, h = img.size
        # Page is 595x842 pt.
        # Box 1 overlaps the text layer around y=60..160 pt -> MUST be filtered out.
        # Box 2 is in the image area y=340..420 pt -> MUST be kept.
        return [
            OcrBox((w * (50 / 595), h * (62 / 842), w * (480 / 595), h * (78 / 842)), "Header duplicate", 0.95),
            OcrBox((w * (70 / 595), h * (360 / 842), w * (480 / 595), h * (410 / 842)), "Diagram caption text", 0.88),
        ]

    fake = _FakeOcrEngine(boxes_fn)
    res = run_ocr(src, engine=fake, source_lang="en", target_lang="id", dpi=144)

    assert fake.calls == 1
    assert res.page_modes == {1: "mixed"}
    texts = [s.text for s in res.segments]
    assert any("Header paragraph from real text layer" in t for t in texts)
    assert any("Diagram caption text" in t for t in texts)
    assert not any("Header duplicate" in t for t in texts)
    sources = {s.style["ocr_source"] for s in res.segments}
    assert sources == {"text_layer", "ocr"}


def test_encrypted_pdf_rejected_with_exit_4_without_pymupdf(tmp_path, monkeypatch):
    src = _make_encrypted_pdf(tmp_path / "locked.pdf")
    before = src.read_bytes()

    # Prove pypdfium2 access check and run_ocr do not import or require pymupdf
    monkeypatch.setitem(sys.modules, "pymupdf", None)
    with pytest.raises(EncryptedInputError):
        check_pdf_access_pypdfium2(src)
    with pytest.raises(EncryptedInputError):
        run_ocr(src, engine=_FakeOcrEngine(lambda *_: []))

    r = cli("ocr", src, "--out", tmp_path / "segs.jsonl", "--to", "id")
    assert r.returncode == 4, r.stderr
    assert src.read_bytes() == before
    assert not (tmp_path / "segs.jsonl").exists()


def test_end_to_end_ocr_batch_apply_qa_verify(tmp_path, monkeypatch):
    src = _make_scanned_pdf(tmp_path / "scan_doc.pdf")
    before_sha = src.read_bytes()

    r_init = cli("init", src, "--from", "en", "--to", "id", "--out-root", tmp_path / "out")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())

    def boxes_fn(img, _lang):
        w, h = img.size
        return [
            OcrBox((w * 0.10, h * 0.11, w * 0.85, h * 0.18), "Scanned invoice total is 4200 USD", 0.91),
        ]

    monkeypatch.setitem(_OCR_ENGINES, "fakee2e", lambda: _FakeOcrEngine(boxes_fn))
    monkeypatch.setenv("TLATE_OCR_ENGINE", "fakee2e")
    rc = cli_main(["ocr", str(src), "--result", str(res_dir), "--overlays"])
    assert rc == 0
    assert (res_dir / "work" / "segments.jsonl").is_file()
    assert (res_dir / "reports" / "ocr-overlays" / "page-0001.png").is_file()

    r_batch = cli("batch", res_dir / "work" / "segments.jsonl", "--max-tokens", "500")
    assert r_batch.returncode == 0, r_batch.stderr
    plan = json.loads(r_batch.stdout)
    index = json.loads((Path(plan["batch_dir"]) / "index.json").read_text(encoding="utf-8"))
    first = index["files"][0]
    tr_file = Path(first["translations_file"])
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    seg_lines = (Path(plan["batch_dir"]) / first["file"]).read_text(encoding="utf-8").splitlines()
    tr_lines = [
        json.dumps({"id": json.loads(ln)["id"], "text": "Total faktur pindaian sebesar 4200 USD"}, ensure_ascii=False)
        for ln in seg_lines
    ]
    tr_file.write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

    r_apply = cli("apply", "--result", res_dir)
    assert r_apply.returncode == 0, r_apply.stderr
    apply_info = json.loads(r_apply.stdout)
    out_pdf = Path(apply_info["output"])
    assert out_pdf.is_file()
    assert any(f["reason"] == "ocr_overlay_replacement" for f in apply_info["review_flags"])

    # Verify translated text appears in the output PDF
    out_doc = pymupdf.open(out_pdf)
    try:
        normalized_out = " ".join(out_doc[0].get_text("text").split())
        assert "Total faktur pindaian sebesar 4200 USD" in normalized_out
    finally:
        out_doc.close()

    r_qa = cli("qa", src, out_pdf, "--from", "en", "--to", "id")
    assert r_qa.returncode == 0, r_qa.stdout
    assert "**ERRORS: 0" in r_qa.stdout

    r_ver = cli("verify", res_dir)
    assert r_ver.returncode == 0, r_ver.stdout
    assert src.read_bytes() == before_sha


def test_parse_rapidocr_result_formats():
    quad = [[[10, 20], [110, 20], [110, 50], [10, 50]], "Hello OCR", 0.91]
    res1 = _parse_rapidocr_result(([quad], [0.12]))
    assert res1 == [OcrBox(bbox=(10.0, 20.0, 110.0, 50.0), text="Hello OCR", confidence=0.91)]

    class _NdLike:
        """Simulates numpy.ndarray whose __bool__ raises ValueError when len > 1."""

        def __init__(self, items):
            self._items = items

        def __bool__(self):
            raise ValueError("The truth value of an array with more than one element is ambiguous.")

        def __len__(self):
            return len(self._items)

        def __iter__(self):
            return iter(self._items)

        def tolist(self):
            return list(self._items)

    class _V2Obj:
        boxes = _NdLike([[[5, 10], [85, 10], [85, 30], [5, 30]], [[5, 40], [95, 40], [95, 60], [5, 60]]])
        txts = _NdLike(["Line two", "Line three"])
        scores = _NdLike([0.64, 0.88])

    res2 = _parse_rapidocr_result(_V2Obj())
    assert res2 == [
        OcrBox(bbox=(5.0, 10.0, 85.0, 30.0), text="Line two", confidence=0.64),
        OcrBox(bbox=(5.0, 40.0, 95.0, 60.0), text="Line three", confidence=0.88),
    ]
    assert _parse_rapidocr_result(None) == []


def test_tesserocr_engine_live_version_mock_recognize_and_missing_tessdata(tmp_path, monkeypatch):
    tesserocr = pytest.importorskip("tesserocr")
    assert "tesseract" in tesserocr.tesseract_version().lower()

    # Clear env vars and point TLATE_TESSDATA_DIR to an empty dir -> missing tessdata error
    empty_dir = tmp_path / "empty_tessdata"
    empty_dir.mkdir()
    monkeypatch.setenv("TLATE_TESSDATA_DIR", str(empty_dir))
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    monkeypatch.setattr("tlate.ocr.engines._candidate_tessdata_dirs", lambda: [empty_dir])

    eng = TesserocrEngine()
    assert eng.is_available() is False
    with pytest.raises(DependencyMissingError) as exc_info:
        eng.recognize(Image.new("RGB", (100, 40), "white"), lang="en")
    msg = str(exc_info.value)
    assert "eng.traineddata" in msg
    assert "tessdata_fast" in msg
    assert "consent" in msg.lower()

    # Provide eng.traineddata locally and mock PyTessBaseAPI to verify GetComponentImages flow
    (empty_dir / "eng.traineddata").write_bytes(b"stub")
    assert find_tessdata_dir("eng") == empty_dir
    assert eng.is_available() is True

    class _FakeApi:
        def __init__(self, path: str, lang: str):
            self.path = path
            self.lang = lang
            self._rect = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def SetImage(self, _img):
            pass

        def GetComponentImages(self, level, text_only):
            assert level == tesserocr.RIL.TEXTLINE and text_only is True
            return [
                (None, {"x": 10, "y": 20, "w": 120, "h": 24}, 0, None),
                (None, {"x": 10, "y": 55, "w": 90, "h": 20}, 0, None),
            ]

        def Recognize(self):
            return True

        def SetRectangle(self, x, y, w, h):
            self._rect = (x, y, w, h)

        def GetUTF8Text(self):
            return "First line\n" if self._rect[1] == 20 else "Second line\n"

        def MeanTextConf(self):
            return 92 if self._rect[1] == 20 else 65

    monkeypatch.setattr(tesserocr, "PyTessBaseAPI", _FakeApi)
    boxes = eng.recognize(Image.new("RGB", (200, 100), "white"), lang="en")
    assert boxes == [
        OcrBox(bbox=(10.0, 20.0, 130.0, 44.0), text="First line", confidence=0.92),
        OcrBox(bbox=(10.0, 55.0, 100.0, 75.0), text="Second line", confidence=0.65),
    ]


def test_tesseract_cli_engine_tsv_without_pytesseract(monkeypatch):
    monkeypatch.setattr(
        "tlate.ocr.engines.shutil.which",
        lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None,
    )
    tsv_out = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t12\t18\t40\t16\t90\tHello\n"
        "5\t1\t1\t1\t1\t2\t58\t18\t45\t16\t80\tCLI\n"
    )

    class _Proc:
        returncode = 0
        stdout = tsv_out
        stderr = ""

    monkeypatch.setattr("tlate.ocr.engines.subprocess.run", lambda *a, **kw: _Proc())
    eng = TesseractOcrEngine()
    assert eng.is_available() is True
    boxes = eng.recognize(Image.new("RGB", (150, 60), "white"), lang="en")
    assert boxes == [OcrBox(bbox=(12.0, 18.0, 103.0, 34.0), text="Hello CLI", confidence=0.85)]


def test_parse_tesseract_data_and_lang_map():
    data = {
        "block_num": [1, 1, 1, 1],
        "par_num": [1, 1, 1, 1],
        "line_num": [1, 1, 1, 2],
        "left": [0, 10, 55, 12],
        "top": [0, 20, 20, 60],
        "width": [200, 40, 50, 80],
        "height": [200, 20, 22, 20],
        "conf": ["-1", "90", "80", "60"],
        "text": ["", "Hello", "world", "Next"],
    }
    boxes = _parse_tesseract_data(data)
    assert len(boxes) == 2
    assert boxes[0].text == "Hello world"
    assert boxes[0].bbox == (10.0, 20.0, 105.0, 42.0)
    assert boxes[0].confidence == pytest.approx(0.85)
    assert boxes[1].text == "Next"
    assert boxes[1].confidence == pytest.approx(0.60)

    assert _map_tesseract_lang("en") == "eng"
    assert _map_tesseract_lang("id") == "ind"
    assert _map_tesseract_lang("ja") == "jpn"
    assert _map_tesseract_lang("ar") == "ara"
    assert _map_tesseract_lang("zh-Hans") == "chi_sim"


def test_get_ocr_engine_missing_dependency_exits_5(tmp_path, monkeypatch):
    # Force all built-in engines to appear unavailable
    monkeypatch.setattr("tlate.ocr.engines.TesserocrEngine.is_available", lambda self: False)
    monkeypatch.setattr("tlate.ocr.engines.TesseractOcrEngine.is_available", lambda self: False)
    monkeypatch.setattr("tlate.ocr.engines.RapidOcrEngine.is_available", lambda self: False)
    monkeypatch.delenv("TLATE_OCR_ENGINE", raising=False)

    with pytest.raises(DependencyMissingError) as exc_info:
        get_ocr_engine("auto")
    assert exc_info.value.exit_code == 5
    assert "tessdata" in str(exc_info.value).lower() or "tlate[ocr]" in str(exc_info.value)

    # Registering a custom engine works via register_ocr_engine + get_ocr_engine
    register_ocr_engine("custom_test", lambda: _FakeOcrEngine(lambda *_: []))
    try:
        assert get_ocr_engine("custom_test").name == "fakeocr"
    finally:
        _OCR_ENGINES.pop("custom_test", None)

    # Verify CLI exit code 5 when OCR is needed but selected engine is unavailable
    scan = _make_scanned_pdf(tmp_path / "scan.pdf")
    monkeypatch.setenv("TLATE_OCR_ENGINE", "rapidocr")
    rc = cli_main(["ocr", str(scan), "--out", str(tmp_path / "s.jsonl"), "--to", "id"])
    assert rc == 5


def test_is_text_garbled_heuristics():
    assert _is_text_garbled("") is True
    assert _is_text_garbled("Too short") is True
    assert _is_text_garbled("\ufffd" * 20 + "abc" * 10) is True
    assert _is_text_garbled("!@#$%^&*()_+-=[]{};':\",./<>?" * 3) is True
    assert _is_text_garbled("This is a completely readable paragraph with normal English words.") is False
