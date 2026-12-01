"""Safe embedded image inspection and flagged PDF crop export (Phase P3b).

All optional packages (``Pillow``, ``lxml``, ``pypdfium2``, ``pymupdf``) remain lazy imports
so core ``tlate`` has zero mandatory third-party dependencies.
"""

from __future__ import annotations

import importlib.util
import math
import re
import struct
import zipfile
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any

from tlate.errors import DependencyMissingError, InputError, ResourceLimitError
from tlate.formats.textdoc import read_text_doc
from tlate.limits import (
    ResourceLimits,
    check_file_size,
    check_image_pixels,
    check_page_count,
    check_zip_safety,
)
from tlate.safety import check_epub_drm, check_ole_encrypted, unique_path, write_new_bytes
from tlate.segments import Segment

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
_FLAGGED_CROP_REASONS = frozenset(
    {"low_ocr_confidence", "overflow_after_adaptive_fit", "overflow_after_10pct_shrink"}
)

_WP_DOCPR_TAG = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"
_P_CNVPR_TAG = "{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr"
_XDR_CNVPR_TAG = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}cNvPr"


def _is_decorative_small(width: int | None, height: int | None) -> bool:
    if width is None or height is None:
        return False
    return (width <= 32 and height <= 32) or (width * height <= 1500)


def _detect_image_format(data: bytes | None, filename: str = "") -> str:
    if data:
        if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
            return "png"
        if len(data) >= 2 and data[:2] == b"\xff\xd8":
            return "jpeg"
        if len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a"):
            return "gif"
        if len(data) >= 2 and data[:2] == b"BM":
            return "bmp"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "webp"
        if len(data) >= 4 and data[:4] in (b"II*\x00", b"MM\x00*"):
            return "tiff"
    ext = Path(filename.split("?", 1)[0].split("#", 1)[0]).suffix.lstrip(".").lower()
    return ext or "unknown"


def _pillow_image_module():
    try:
        from PIL import Image  # type: ignore

        return Image
    except ImportError:
        return None


def _stdlib_image_size(data: bytes) -> tuple[int, int] | tuple[None, None]:
    """Read width/height from PNG/GIF/BMP/JPEG headers in pure stdlib without decoding pixels."""
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h)
    if len(data) >= 26 and data[:2] == b"BM":
        w, h = struct.unpack("<ii", data[18:26])
        return abs(int(w)), abs(int(h))
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 3 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            i += 2
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if seg_len < 2 or i + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if seg_len >= 7:
                    h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                    return int(w), int(h)
                break
            i += seg_len
    return None, None


def _parse_xml_safe(data: bytes):
    try:
        from lxml import etree  # type: ignore

        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        return etree.fromstring(data, parser=parser)
    except ImportError:
        import xml.etree.ElementTree as ET

        return ET.fromstring(data)


class _HtmlImgParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.images: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "img":
            self._record(attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "img":
            self._record(attrs)

    def _record(self, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        w = _try_int(amap.get("width"))
        h = _try_int(amap.get("height"))
        alt = amap.get("alt", "")
        dec = _is_decorative_small(w, h)
        src = amap.get("src", "")
        if src.startswith("data:image/"):
            fmt = src[len("data:image/") :].split(";", 1)[0].split(",", 1)[0].lower() or "unknown"
        else:
            fmt = _detect_image_format(None, src)
        entry: dict[str, Any] = {
            "index": len(self.images) + 1,
            "src": src,
            "format": fmt,
            "alt": alt,
            "width": w,
            "height": h,
            "decorative_skipped": dec,
        }
        if dec:
            entry["decorative_reason"] = "decorative_small_image"
        self.images.append(entry)


def _try_int(val: str | None) -> int | None:
    if not val:
        return None
    cleaned = val.strip().removesuffix("px")
    if cleaned.isdigit():
        return int(cleaned)
    return None


def _is_zip_image_member(name: str, fmt: str) -> bool:
    low = name.lower()
    if fmt == "docx":
        return low.startswith("word/media/")
    if fmt == "pptx":
        return low.startswith("ppt/media/")
    if fmt == "xlsx":
        return low.startswith("xl/media/")
    if fmt == "epub":
        return ("/images/" in low or low.startswith("images/")) or low.endswith(_IMAGE_EXTS)
    return low.endswith(_IMAGE_EXTS)


def _extract_zip_alt_texts(zf: zipfile.ZipFile, names: list[str], fmt: str) -> list[str]:
    alt_texts: list[str] = []
    if fmt == "docx":
        parts = [n for n in names if re.match(r"^word/(document|header\d*|footer\d*)\.xml$", n)]
        tag = _WP_DOCPR_TAG
    elif fmt == "pptx":
        parts = [n for n in names if re.match(r"^ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml$", n)]
        tag = _P_CNVPR_TAG
    elif fmt == "xlsx":
        parts = [n for n in names if re.match(r"^xl/drawings/drawing\d+\.xml$", n)]
        tag = _XDR_CNVPR_TAG
    elif fmt == "epub":
        for n in names:
            if n.lower().endswith((".xhtml", ".html", ".htm")):
                parser = _HtmlImgParser()
                parser.feed(zf.read(n).decode("utf-8", "replace"))
                parser.close()
                for im in parser.images:
                    if im["alt"].strip():
                        alt_texts.append(im["alt"].strip())
        return alt_texts
    else:
        return alt_texts

    for part in sorted(parts):
        try:
            root = _parse_xml_safe(zf.read(part))
        except Exception:
            continue
        for el in root.iter(tag):
            descr = (el.get("descr") or "").strip()
            if descr:
                alt_texts.append(descr)
    return alt_texts


def _inspect_zip_images(path: Path, fmt: str, limits: ResourceLimits | None) -> dict[str, Any]:
    if fmt in {"docx", "pptx", "xlsx"}:
        check_ole_encrypted(path)
        check_zip_safety(path, limits)
    else:
        check_zip_safety(path, limits)
        check_epub_drm(path)

    pil_image = _pillow_image_module()
    images: list[dict[str, Any]] = []
    decorative_count = 0
    total_bytes = 0

    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise InputError(f"not a valid {fmt.upper()}/ZIP file: {path}") from exc

    with zf:
        infos = zf.infolist()
        names = [i.filename for i in infos if not i.is_dir()]
        for info in infos:
            if info.is_dir() or not _is_zip_image_member(info.filename, fmt):
                continue
            total_bytes += info.file_size
            w: int | None = None
            h: int | None = None
            data: bytes | None = None
            if info.filename.lower().endswith(_IMAGE_EXTS):
                data = zf.read(info.filename)
                w, h = _stdlib_image_size(data)
                if w is not None and h is not None:
                    check_image_pixels(w, h, limits)
                elif pil_image is not None:
                    try:
                        with pil_image.open(BytesIO(data)) as im:
                            w, h = int(im.width), int(im.height)
                    except pil_image.DecompressionBombError as exc:
                        raise ResourceLimitError(
                            f"image {info.filename!r} exceeds decompression bomb pixel limit: {exc}"
                        ) from exc
                    except Exception:
                        w = h = None
            if w is not None and h is not None:
                check_image_pixels(w, h, limits)
            dec = _is_decorative_small(w, h)
            if dec:
                decorative_count += 1
            entry: dict[str, Any] = {
                "name": info.filename,
                "format": _detect_image_format(data, info.filename),
                "bytes": info.file_size,
                "width": w,
                "height": h,
                "decorative_skipped": dec,
            }
            if dec:
                entry["decorative_reason"] = "decorative_small_image"
            images.append(entry)

        alt_texts = _extract_zip_alt_texts(zf, names, fmt)

    return {
        "count": len(images),
        "decorative_skipped": decorative_count,
        "total_bytes": total_bytes,
        "images": images,
        "alt_text_count": len(alt_texts),
        "alt_texts": alt_texts,
    }


def _inspect_html_images(path: Path) -> dict[str, Any]:
    text = read_text_doc(path).text
    parser = _HtmlImgParser()
    parser.feed(text)
    parser.close()
    dec_count = sum(1 for im in parser.images if im["decorative_skipped"])
    alt_texts = [im["alt"].strip() for im in parser.images if im["alt"].strip()]
    return {
        "count": len(parser.images),
        "decorative_skipped": dec_count,
        "total_bytes": 0,
        "images": parser.images,
        "alt_text_count": len(alt_texts),
        "alt_texts": alt_texts,
    }


def _inspect_pdf_images(path: Path, limits: ResourceLimits | None) -> dict[str, Any]:
    images: list[dict[str, Any]] = []
    decorative_count = 0

    if importlib.util.find_spec("pypdfium2") is not None:
        import pypdfium2.raw as pdfium_c  # type: ignore

        from tlate.ocr.render import _open_pdfium

        doc = _open_pdfium(path, limits=limits)
        try:
            check_page_count(len(doc), limits)
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                try:
                    for img_idx, obj in enumerate(page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]), 1):
                        try:
                            w, h = obj.get_px_size()
                            w_int, h_int = int(w), int(h)
                            check_image_pixels(w_int, h_int, limits)
                            dec = _is_decorative_small(w_int, h_int)
                            if dec:
                                decorative_count += 1
                            entry: dict[str, Any] = {
                                "page": page_idx + 1,
                                "index": img_idx,
                                "format": "pdf_image",
                                "width": w_int,
                                "height": h_int,
                                "decorative_skipped": dec,
                            }
                            if dec:
                                entry["decorative_reason"] = "decorative_small_image"
                            images.append(entry)
                        finally:
                            obj.close()
                finally:
                    page.close()
        finally:
            doc.close()
        return {
            "count": len(images),
            "decorative_skipped": decorative_count,
            "total_bytes": 0,
            "images": images,
        }

    if importlib.util.find_spec("pymupdf") is not None:
        from tlate.pdf.pymupdf_engine import PyMuPdfEngine

        engine = PyMuPdfEngine()
        doc = engine._open(path)
        try:
            check_page_count(doc.page_count, limits)
            for page_idx, page in enumerate(doc, 1):
                for img_idx, item in enumerate(page.get_images(full=True), 1):
                    w_int, h_int = int(item[2]), int(item[3])
                    check_image_pixels(w_int, h_int, limits)
                    dec = _is_decorative_small(w_int, h_int)
                    if dec:
                        decorative_count += 1
                    entry = {
                        "page": page_idx,
                        "index": img_idx,
                        "xref": int(item[0]),
                        "format": "pdf_image",
                        "width": w_int,
                        "height": h_int,
                        "decorative_skipped": dec,
                    }
                    if dec:
                        entry["decorative_reason"] = "decorative_small_image"
                    images.append(entry)
        finally:
            doc.close()
        return {
            "count": len(images),
            "decorative_skipped": decorative_count,
            "total_bytes": 0,
            "images": images,
        }

    raise DependencyMissingError(
        "inspecting PDF images requires pypdfium2 (pip install 'tlate[ocr]') or pymupdf (pip install 'tlate[pdf]')"
    )


def inspect_embedded_images(path: Path, fmt: str, limits: ResourceLimits | None = None) -> dict[str, Any]:
    """Inspect embedded images safely without altering ``path``."""
    path = Path(path)
    check_file_size(path, limits)
    fmt_low = fmt.lower().strip()
    if fmt_low in {"docx", "pptx", "xlsx", "epub"}:
        return _inspect_zip_images(path, fmt_low, limits)
    if fmt_low == "html":
        return _inspect_html_images(path)
    if fmt_low == "pdf":
        return _inspect_pdf_images(path, limits)
    return {"count": 0, "decorative_skipped": 0, "total_bytes": 0, "images": []}


def export_flagged_crops(
    pdf_path: Path,
    segments: list[Segment],
    out_dir: Path,
    *,
    max_side: int = 512,
    dpi: int = 150,
    limits: ResourceLimits | None = None,
) -> list[Path]:
    """Export cropped PNG images ONLY for segments flagged with OCR or overflow review issues."""
    flagged_by_page: dict[int, list[Segment]] = {}
    for seg in segments:
        flags = set(seg.style.get("review_flags") or [])
        if not (flags & _FLAGGED_CROP_REASONS):
            continue
        bbox = seg.loc.get("bbox")
        page = seg.loc.get("page")
        if page is None or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        flagged_by_page.setdefault(int(page), []).append(seg)

    if not flagged_by_page:
        return []

    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)
    check_file_size(pdf_path, limits)

    try:
        from PIL import Image  # type: ignore
    except ImportError as exc:
        raise DependencyMissingError(
            "export_flagged_crops requires Pillow: pip install 'tlate[ocr]' or pip install 'tlate[compare]'"
        ) from exc

    from tlate.ocr.render import page_count_pypdfium2, render_page_image

    total_pages = page_count_pypdfium2(pdf_path, limits=limits)
    written: list[Path] = []
    resampling = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS

    for page_no, page_segs in sorted(flagged_by_page.items()):
        if page_no < 1 or page_no > total_pages:
            raise InputError(f"flagged segment references out-of-range page {page_no} (1..{total_pages})")
        pil_img, (width_pt, height_pt) = render_page_image(pdf_path, page_no - 1, dpi=dpi, limits=limits)
        try:
            sx = pil_img.width / max(float(width_pt), 1.0)
            sy = pil_img.height / max(float(height_pt), 1.0)
            pad_x = 6.0 * sx
            pad_y = 6.0 * sy
            for seg in page_segs:
                x0, y0, x1, y1 = (float(v) for v in seg.loc["bbox"])
                left = max(0, int(math.floor(x0 * sx - pad_x)))
                top = max(0, int(math.floor(y0 * sy - pad_y)))
                right = min(pil_img.width, max(left + 1, int(math.ceil(x1 * sx + pad_x))))
                bottom = min(pil_img.height, max(top + 1, int(math.ceil(y1 * sy + pad_y))))
                crop = pil_img.crop((left, top, right, bottom))
                try:
                    if max(crop.width, crop.height) > max_side:
                        crop.thumbnail((max_side, max_side), resampling)
                    buf = BytesIO()
                    crop.save(buf, format="PNG")
                finally:
                    crop.close()
                crop_path = unique_path(out_dir / f"page-{page_no:04d}-{seg.id}.png")
                write_new_bytes(crop_path, buf.getvalue())
                written.append(crop_path)
        finally:
            pil_img.close()

    return written
