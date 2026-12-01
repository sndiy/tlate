"""PDF rasterization, text-layer inspection, and bbox overlay rendering using pypdfium2 + Pillow.

This module intentionally does NOT import or require PyMuPDF (AGPL-3.0). It uses ``pypdfium2``
(BSD-3-Clause / Apache-2.0) and ``Pillow`` (MIT-CMU) only.
"""

from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Any

from tlate.errors import DependencyMissingError, EncryptedInputError, InputError
from tlate.limits import (
    ResourceLimits,
    check_file_size,
    check_image_pixels,
    check_page_count,
)


def _pdfium():
    try:
        import pypdfium2 as pdfium  # type: ignore

        return pdfium
    except ImportError as exc:
        raise DependencyMissingError(
            "pypdfium2 is not installed. Install optional extra: pip install 'tlate[ocr]'"
        ) from exc


def _pil():
    try:
        from PIL import Image, ImageDraw  # type: ignore

        return Image, ImageDraw
    except ImportError as exc:
        raise DependencyMissingError(
            "Pillow is not installed. Install optional extra: pip install 'tlate[ocr]'"
        ) from exc


def _open_pdfium(path: Path, *, limits: ResourceLimits | None = None):
    path = Path(path)
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    check_file_size(path, limits)
    pdfium = _pdfium()
    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        msg = str(exc).lower()
        if "password" in msg or "encrypt" in msg:
            raise EncryptedInputError(
                f"{path.name} is encrypted or password-protected. Refusing to process; "
                "tlate never removes passwords or DRM."
            ) from exc
        raise InputError(f"cannot open PDF {path}: {exc}") from exc


def check_pdf_access_pypdfium2(path: Path, *, limits: ResourceLimits | None = None) -> None:
    """Open and close a PDF via pypdfium2, raising EncryptedInputError if password-protected."""
    doc = _open_pdfium(path, limits=limits)
    try:
        _ = len(doc)
    finally:
        doc.close()


def page_count_pypdfium2(path: Path, *, limits: ResourceLimits | None = None) -> int:
    """Return total page count of a PDF using pypdfium2."""
    doc = _open_pdfium(path, limits=limits)
    try:
        count = len(doc)
        check_page_count(count, limits)
        return count
    finally:
        doc.close()


def render_page_image(
    path: Path,
    page_index: int,
    dpi: int = 200,
    *,
    limits: ResourceLimits | None = None,
) -> tuple[Any, tuple[float, float]]:
    """Render 0-based ``page_index`` at ``dpi`` to an RGB ``PIL.Image.Image``.

    Returns ``(pil_image, (width_pt, height_pt))``.
    """
    _pil()
    doc = _open_pdfium(path, limits=limits)
    page = None
    bmp = None
    try:
        check_page_count(len(doc), limits)
        if page_index < 0 or page_index >= len(doc):
            raise InputError(f"page {page_index + 1} out of range (1..{len(doc)})")
        page = doc[page_index]
        width_pt, height_pt = page.get_size()
        scale = dpi / 72.0
        est_w = max(1, int(math.ceil(float(width_pt) * scale)))
        est_h = max(1, int(math.ceil(float(height_pt) * scale)))
        check_image_pixels(est_w, est_h, limits)
        bmp = page.render(scale=scale)
        raw_img = bmp.to_pil()
        try:
            check_image_pixels(raw_img.width, raw_img.height, limits)
            if raw_img.mode != "RGB":
                pil_img = raw_img.convert("RGB")
            else:
                pil_img = raw_img.copy()
        finally:
            raw_img.close()
        return pil_img, (float(width_pt), float(height_pt))
    finally:
        if bmp is not None:
            bmp.close()
        if page is not None:
            page.close()
        doc.close()


def _join_lines(parts: list[str]) -> str:
    joined: list[str] = []
    for raw in parts:
        s = " ".join(raw.split())
        if not s:
            continue
        if joined and joined[-1].endswith("-") and not joined[-1].endswith(" -"):
            joined[-1] = joined[-1][:-1] + s
        else:
            joined.append(s)
    return " ".join(joined)


def _group_text_lines(lines: list[dict]) -> list[dict]:
    """Group extracted line rectangles into paragraph/line blocks in top-left PDF points."""
    if not lines:
        return []
    blocks: list[list[dict]] = [[lines[0]]]
    for cur in lines[1:]:
        prev = blocks[-1][-1]
        prev_h = max(prev["y1"] - prev["y0"], 4.0)
        cur_h = max(cur["y1"] - cur["y0"], 4.0)
        line_h = max(prev_h, cur_h)
        v_gap = cur["y0"] - prev["y1"]
        h_overlap = min(prev["x1"], cur["x1"]) - max(prev["x0"], cur["x0"])
        same_col = h_overlap > 0 or abs(cur["x0"] - prev["x0"]) <= max(36.0, line_h * 3.0)
        same_size = abs(cur_h - prev_h) <= max(3.5, prev_h * 0.35)
        vert_close = -line_h * 0.4 <= v_gap <= max(line_h * 0.9, 10.0)
        if vert_close and same_col and same_size:
            blocks[-1].append(cur)
        else:
            blocks.append([cur])

    out: list[dict] = []
    for grp in blocks:
        text = _join_lines([item["text"] for item in grp])
        if not text.strip():
            continue
        x0 = round(min(item["x0"] for item in grp), 2)
        y0 = round(min(item["y0"] for item in grp), 2)
        x1 = round(max(item["x1"] for item in grp), 2)
        y1 = round(max(item["y1"] for item in grp), 2)
        heights = sorted(max(item["y1"] - item["y0"], 6.0) for item in grp)
        est_size = round(max(6.0, min(72.0, heights[len(heights) // 2])), 2)
        out.append({"bbox": (x0, y0, x1, y1), "text": text, "font_size": est_size})
    return out


def _count_page_images(page) -> int:
    try:
        import pypdfium2.raw as pdfium_c  # type: ignore

        return sum(1 for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]))
    except Exception:
        return 0


def extract_text_layer_pypdfium2(
    path: Path,
    page_index: int,
    *,
    limits: ResourceLimits | None = None,
) -> dict:
    """Inspect a PDF page's text layer and image count using pypdfium2 only.

    Returns a dict with ``width_pt``, ``height_pt``, ``plain_text``, ``has_images``,
    ``image_count``, and ``blocks`` (list of ``{bbox, text, font_size}`` in top-left PDF points).
    """
    doc = _open_pdfium(path, limits=limits)
    page = None
    textpage = None
    try:
        check_page_count(len(doc), limits)
        if page_index < 0 or page_index >= len(doc):
            raise InputError(f"page {page_index + 1} out of range (1..{len(doc)})")
        page = doc[page_index]
        width_pt, height_pt = page.get_size()
        width_pt = float(width_pt)
        height_pt = float(height_pt)
        image_count = _count_page_images(page)
        textpage = page.get_textpage()
        plain_text = textpage.get_text_range() or ""

        line_items: list[dict] = []
        rect_count = textpage.count_rects()
        for idx in range(rect_count):
            left, bottom, right, top = textpage.get_rect(idx)
            txt = textpage.get_text_bounded(left, bottom, right, top) or ""
            if not txt.strip():
                continue
            x0 = max(0.0, min(width_pt, float(left)))
            x1 = max(x0, min(width_pt, float(right)))
            y0 = max(0.0, min(height_pt, height_pt - float(top)))
            y1 = max(y0, min(height_pt, height_pt - float(bottom)))
            line_items.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": txt})

        blocks = _group_text_lines(line_items)
        return {
            "width_pt": width_pt,
            "height_pt": height_pt,
            "plain_text": plain_text,
            "has_images": image_count > 0,
            "image_count": image_count,
            "blocks": blocks,
        }
    finally:
        if textpage is not None:
            textpage.close()
        if page is not None:
            page.close()
        doc.close()


def _extract_bbox(item: Any) -> tuple[float, float, float, float]:
    if hasattr(item, "bbox"):
        vals = item.bbox
    elif isinstance(item, dict):
        vals = item["bbox"]
    elif isinstance(item, (tuple, list)) and len(item) == 2 and isinstance(item[0], (tuple, list)):
        vals = item[0]
    else:
        vals = item
    return tuple(float(v) for v in vals)  # type: ignore[return-value]


def _extract_confidence(item: Any) -> float:
    if hasattr(item, "confidence"):
        return float(item.confidence)
    if isinstance(item, dict):
        return float(item.get("confidence", item.get("ocr_confidence", 1.0)))
    if isinstance(item, (tuple, list)) and len(item) == 2:
        return float(item[1])
    return 1.0


def draw_bbox_overlay(
    image,
    page_size_pt: tuple[float, float],
    text_boxes: list[Any],
    ocr_boxes: list[Any],
    min_confidence: float = 0.75,
) -> bytes:
    """Draw blue (text layer), green (OCR >= threshold), and red (low-confidence OCR) boxes onto ``image``."""
    _, ImageDraw = _pil()
    canvas = image.convert("RGB")
    draw = ImageDraw.Draw(canvas)
    width_pt, height_pt = page_size_pt
    sx = canvas.width / max(float(width_pt), 1.0)
    sy = canvas.height / max(float(height_pt), 1.0)
    stroke = max(2, round(min(canvas.width, canvas.height) / 500))

    def _to_px(b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = b
        return (x0 * sx, y0 * sy, max(x0 * sx + 1.0, x1 * sx), max(y0 * sy + 1.0, y1 * sy))

    for tb in text_boxes:
        px = _to_px(_extract_bbox(tb))
        draw.rectangle(px, outline=(30, 100, 220), width=stroke)

    for ob in ocr_boxes:
        px = _to_px(_extract_bbox(ob))
        conf = _extract_confidence(ob)
        color = (30, 170, 70) if conf >= min_confidence else (220, 40, 40)
        draw.rectangle(px, outline=color, width=stroke)

    buf = BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()
