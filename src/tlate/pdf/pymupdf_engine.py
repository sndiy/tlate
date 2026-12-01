"""PyMuPDF implementation of ``PdfEngine`` (optional extra ``[pdf]``).

PyMuPDF is dual-licensed under GNU AGPL-3.0 or an Artifex commercial license. It is never
vendored and is imported lazily only when PDF features are used.
"""

from __future__ import annotations

import html
import importlib.util
import math
import re
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

from tlate.errors import DependencyMissingError, EncryptedInputError, InputError
from tlate.limits import check_page_count
from tlate.pdf import PdfBlock, PdfEdit, PdfEngine, PdfRenderResult
from tlate.pdf.fonts import check_glyph_coverage, line_break_css
from tlate.pdf.layout import (
    ROLE_HIERARCHY,
    AdaptiveLayoutConfig,
    classify_roles,
    compute_role_min_size,
    enforce_hierarchy_sizes,
    find_collision_free_expansion,
)

MIN_FONT_SCALE = 0.90  # legacy constant preserved for backward compatibility
_METRIC_TOLERANCE_SCALE = 0.98  # absorb <=2% Base-14 vs Story font metric variance
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_RTL_LTR_TOKEN_RE = re.compile(
    r"https?://[^\s<>\"']+|"
    r"\{\{[^{}]*\}\}|\$\{[^{}]*\}|\{[A-Za-z0-9_.:-]+\}|"
    r"%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[sdif]"
)
_RTL_LANGS = frozenset({"ar", "he", "fa", "ur"})
SCAN_MIN_CHARS_PER_PAGE = 40
SCAN_PAGE_RATIO = 0.80


def _to_markup(text: str, target_lang: str = "und") -> str:
    escaped = html.escape(text)
    base_lang = (target_lang or "und").strip().lower().split("-")[0]
    if base_lang in _RTL_LANGS:
        # Isolate LTR placeholders and URLs with Unicode LRI/PDI so UAX #9 does not mirror braces.
        escaped = _RTL_LTR_TOKEN_RE.sub(lambda m: f"\u2066{m.group(0)}\u2069", escaped)

    def _wrap_url(m: re.Match[str]) -> str:
        url = m.group(0)
        if len(url) <= 60:
            return f'<span style="white-space: nowrap;">{url}</span>'
        return url

    return _URL_RE.sub(_wrap_url, escaped).replace("\n", "<br/>")


def _pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError as exc:
        raise DependencyMissingError(
            "PyMuPDF is not installed. Install optional extra: pip install 'tlate[pdf]'"
        ) from exc


def _int_to_rgb(color: int) -> tuple[float, float, float]:
    r = ((color >> 16) & 0xFF) / 255.0
    g = ((color >> 8) & 0xFF) / 255.0
    b = (color & 0xFF) / 255.0
    return (round(r, 3), round(g, 3), round(b, 3))


def _rgb_css(rgb: tuple[float, float, float]) -> str:
    return f"rgb({int(rgb[0] * 255)}, {int(rgb[1] * 255)}, {int(rgb[2] * 255)})"


def _join_block_lines(lines: list[dict]) -> str:
    parts: list[str] = []
    for ln in lines:
        s = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
        if not s:
            continue
        if parts and parts[-1].endswith("-") and not parts[-1].endswith(" -"):
            parts[-1] = parts[-1][:-1] + s
        else:
            parts.append(s)
    return " ".join(parts)


def _dominant_style(lines: list[dict]) -> tuple[float, tuple[float, float, float], bool, bool, bool, str]:
    best_len = -1
    size = 11.0
    color = (0.0, 0.0, 0.0)
    bold = italic = serif = False
    raw_font = ""
    for ln in lines:
        for sp in ln.get("spans", []):
            txt = (sp.get("text") or "").strip()
            if len(txt) > best_len:
                best_len = len(txt)
                size = round(float(sp.get("size", 11.0)), 2)
                color = _int_to_rgb(int(sp.get("color", 0)))
                flags = int(sp.get("flags", 0))
                raw_font = str(sp.get("font", ""))
                font_low = raw_font.lower()
                bold = bool(flags & 16) or ("bold" in font_low)
                italic = bool(flags & 2) or ("italic" in font_low or "oblique" in font_low)
                serif = bool(flags & 4) or ("times" in font_low or "serif" in font_low)
    return size, color, bold, italic, serif, raw_font


def _block_rotation(lines: list[dict]) -> float:
    for ln in lines:
        txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
        if not txt:
            continue
        direction = ln.get("dir")
        if isinstance(direction, (list, tuple)) and len(direction) == 2:
            dx, dy = float(direction[0]), float(direction[1])
            angle = round(math.degrees(math.atan2(dy, dx)) % 360.0, 1)
            if abs(angle - 360.0) < 0.05 or abs(angle) < 0.05:
                return 0.0
            return angle
    return 0.0


def _block_align_and_indent(
    lines: list[dict],
    bbox: tuple[float, float, float, float],
    page_width: float,
) -> tuple[str, float]:
    non_empty = [ln for ln in lines if "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()]
    if not non_empty:
        return "left", 0.0

    bx0, _, bx1, _ = bbox
    block_w = max(1.0, bx1 - bx0)

    if len(non_empty) == 1:
        line_center = (bx0 + bx1) / 2.0
        page_center = page_width / 2.0
        if (
            abs(line_center - page_center) <= 12.0
            and bx0 > page_width * 0.18
            and (page_width - bx1) > page_width * 0.18
        ):
            return "center", 0.0
        return "left", 0.0

    lx0s = [float(ln["bbox"][0]) for ln in non_empty if "bbox" in ln]
    lx1s = [float(ln["bbox"][2]) for ln in non_empty if "bbox" in ln]
    if len(lx0s) < 2:
        return "left", 0.0

    indent = max(0.0, round(lx0s[0] - min(lx0s[1:]), 2))
    left_margins = [x0 - bx0 for x0 in lx0s]
    right_margins = [bx1 - x1 for x1 in lx1s]
    block_center = (bx0 + bx1) / 2.0
    center_offsets = [abs(((x0 + x1) / 2.0) - block_center) for x0, x1 in zip(lx0s, lx1s)]

    avg_left = sum(left_margins) / len(left_margins)
    avg_right = sum(right_margins) / len(right_margins)
    avg_center = sum(center_offsets) / len(center_offsets)

    if avg_center <= 3.0 and avg_left > 4.0 and avg_right > 4.0:
        return "center", indent
    if avg_right <= 2.5 and avg_left > 4.0:
        return "right", indent

    body_lines = non_empty[:-1]
    if len(body_lines) >= 2 and block_w > 150.0:
        full_width_lines = sum(
            1
            for ln in body_lines
            if "bbox" in ln
            and abs(float(ln["bbox"][0]) - bx0) <= 2.5
            and abs(bx1 - float(ln["bbox"][2])) <= 2.5
        )
        if full_width_lines >= 2:
            return "justify", indent

    return "left", indent


def _rect_overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def _rects_intersect(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _detect_page_risks(page) -> dict[str, bool]:
    raw = page.get_text("dict")
    page_w = float(page.rect.width)

    rotated_or_vertical = False
    text_blocks: list[tuple[tuple[float, float, float, float], int]] = []
    for b in raw.get("blocks", []):
        if b.get("type") != 0:
            continue
        lines = b.get("lines", [])
        txt = _join_block_lines(lines).strip()
        if not txt:
            continue
        for ln in lines:
            ltxt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if not ltxt:
                continue
            wmode = int(ln.get("wmode", 0))
            direction = ln.get("dir", (1.0, 0.0))
            dx, dy = float(direction[0]), float(direction[1])
            if wmode != 0 or abs(dy) > 0.1 or dx < 0.9:
                rotated_or_vertical = True
                break
        bx0, by0, bx1, by1 = (float(v) for v in b["bbox"])
        text_blocks.append(((bx0, by0, bx1, by1), len(txt)))

    # Multi-column heuristic
    narrow_blocks = [(bb, tlen) for bb, tlen in text_blocks if (bb[2] - bb[0]) < page_w * 0.55]
    multi_column = False
    pair_hits = 0
    for i, (b1, len1) in enumerate(narrow_blocks):
        for b2, len2 in narrow_blocks[i + 1 :]:
            v_overlap = min(b1[3], b2[3]) - max(b1[1], b2[1])
            h_gap = max(b2[0] - b1[2], b1[0] - b2[2])
            if v_overlap > 6.0 and h_gap >= 10.0:
                pair_hits += 1
                if (len1 >= 40 and len2 >= 40) or pair_hits >= 2:
                    multi_column = True
                    break
        if multi_column:
            break

    # Text over raster image heuristic
    img_rects: list[tuple[float, float, float, float]] = []
    for img in page.get_images(full=True):
        for r in page.get_image_rects(img[0]):
            if r.width > 16 and r.height > 16:
                img_rects.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
    text_over_image = False
    for tb, _ in text_blocks:
        tb_area = max(1.0, (tb[2] - tb[0]) * (tb[3] - tb[1]))
        for ir in img_rects:
            ov = _rect_overlap_area(tb, ir)
            if ov > 25.0 and ov > 0.15 * tb_area:
                text_over_image = True
                break
        if text_over_image:
            break

    # Interactive form fields
    form_field = any(True for _ in page.widgets())

    # Fixed table cell heuristic (grid lines or bordered small cells containing text)
    h_lines = 0
    v_lines = 0
    cell_rects: list[tuple[float, float, float, float]] = []
    for d in page.get_drawings():
        dr = d.get("rect")
        if dr is None:
            continue
        w, h = float(dr.width), float(dr.height)
        if h <= 2.0 and w >= 20.0:
            h_lines += 1
        elif w <= 2.0 and h >= 12.0:
            v_lines += 1
        elif 10.0 <= w <= page_w * 0.6 and 10.0 <= h <= 80.0:
            cell_rects.append((float(dr.x0), float(dr.y0), float(dr.x1), float(dr.y1)))
        for item in d.get("items", []):
            if item and item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) <= 1.5 and abs(p1.x - p2.x) >= 20.0:
                    h_lines += 1
                elif abs(p1.x - p2.x) <= 1.5 and abs(p1.y - p2.y) >= 12.0:
                    v_lines += 1

    cells_with_text = 0
    if cell_rects and text_blocks:
        for cr in cell_rects:
            if any(_rect_overlap_area(cr, tb) > 10.0 for tb, _ in text_blocks):
                cells_with_text += 1
    fixed_table_cell = (h_lines >= 3 and v_lines >= 2 and len(text_blocks) >= 4) or cells_with_text >= 4

    return {
        "multi_column": multi_column,
        "text_over_image": text_over_image,
        "rotated_or_vertical": rotated_or_vertical,
        "form_field": form_field,
        "fixed_table_cell": fixed_table_cell,
    }


def _build_css(ed: PdfEdit, font_size: float, line_height: float) -> str:
    family = "serif" if ed.serif else "sans-serif"
    weight = "bold" if ed.bold else "normal"
    style = "italic" if ed.italic else "normal"
    lb_css = line_break_css(ed.target_lang, ed.align)
    if "direction: rtl" in lb_css and "text-align: right;" in lb_css:
        # MuPDF Story flips physical left/right under direction:rtl; text-align:start aligns right.
        lb_css = lb_css.replace("text-align: right;", "text-align: start;")
    indent_css = f" text-indent: {ed.indent:.2f}pt;" if ed.indent > 0.5 else ""
    return (
        f"* {{ font-family: {family}; font-size: {font_size:.2f}pt; "
        f"font-weight: {weight}; font-style: {style}; "
        f"color: {_rgb_css(ed.color_rgb)}; line-height: {line_height:.2f}; "
        f"margin: 0; padding: 0; {lb_css}{indent_css} }}"
    )


class PyMuPdfEngine(PdfEngine):
    name = "pymupdf"

    def is_available(self) -> bool:
        return importlib.util.find_spec("pymupdf") is not None

    def _open(self, path: Path):
        fitz = _pymupdf()
        try:
            doc = fitz.open(path)
        except Exception as exc:
            raise InputError(f"cannot open PDF {path}: {exc}") from exc
        if doc.is_encrypted or doc.needs_pass:
            doc.close()
            raise EncryptedInputError(
                f"{path.name} is encrypted or password-protected. Refusing to process; "
                "tlate never removes passwords or DRM."
            )
        return doc

    def check_access(self, path: Path) -> None:
        doc = self._open(path)
        doc.close()

    def page_count(self, path: Path) -> int:
        doc = self._open(path)
        try:
            return doc.page_count
        finally:
            doc.close()

    def inspect(self, path: Path) -> dict:
        doc = self._open(path)
        try:
            check_page_count(doc.page_count)
            low_text: list[int] = []
            fonts: dict[str, int] = {}
            imgs = links = chars = 0
            sizes: set[tuple[float, float]] = set()
            multi_col_pages: list[int] = []
            text_over_img_pages: list[int] = []
            rotated_pages: list[int] = []
            form_pages: list[int] = []
            table_pages: list[int] = []

            for idx, page in enumerate(doc, 1):
                r = page.rect
                sizes.add((round(r.width, 1), round(r.height, 1)))
                txt = (page.get_text("text") or "").strip()
                chars += len(txt)
                if len(txt) < SCAN_MIN_CHARS_PER_PAGE:
                    low_text.append(idx)
                imgs += len(page.get_images(full=True))
                links += len(page.get_links())
                for f in page.get_fonts(full=True):
                    fname = f[3]
                    fonts[fname] = fonts.get(fname, 0) + 1

                risks = _detect_page_risks(page)
                if risks["multi_column"]:
                    multi_col_pages.append(idx)
                if risks["text_over_image"]:
                    text_over_img_pages.append(idx)
                if risks["rotated_or_vertical"]:
                    rotated_pages.append(idx)
                if risks["form_field"]:
                    form_pages.append(idx)
                if risks["fixed_table_cell"]:
                    table_pages.append(idx)

            bookmarks_count = len(doc.get_toc())
            risky_layouts: list[dict] = []
            for kind, pages, note in (
                (
                    "multi_column",
                    multi_col_pages,
                    "Multi-column text blocks detected; verify column reading order and spacing.",
                ),
                (
                    "text_over_image",
                    text_over_img_pages,
                    "Text overlays raster images; text-layer edits preserve images, OCR edits paint white fill.",
                ),
                (
                    "rotated_or_vertical_text",
                    rotated_pages,
                    "Rotated or vertical text detected; horizontal box rewrite may alter orientation.",
                ),
                (
                    "form_fields",
                    form_pages,
                    "Interactive PDF form fields detected; widget values are not translated automatically.",
                ),
                (
                    "fixed_table_cells",
                    table_pages,
                    "Grid/table-like cells detected; long translations may trigger cell overflow flags.",
                ),
            ):
                if pages:
                    risky_layouts.append({"kind": kind, "pages": pages[:100], "note": note})

            ratio = len(low_text) / max(doc.page_count, 1)
            is_scan = chars == 0 or ratio > SCAN_PAGE_RATIO
            verdict = (
                "Likely a scanned PDF (no text layer). Requires OCR before translation; "
                "layout fidelity is lower and OCR may misread text."
                if is_scan
                else "Text layer present. Strategy: extract per block with bbox and role, redact text without "
                "removing images/vectors, rewrite with adaptive role-harmonized layout."
            )
            return {
                "pages": doc.page_count,
                "page_sizes": sorted(sizes),
                "text_chars": chars,
                "images": imgs,
                "links": links,
                "bookmarks": bookmarks_count,
                "fonts": dict(sorted(fonts.items(), key=lambda kv: -kv[1])[:25]),
                "pages_with_little_text": low_text[:100],
                "is_likely_scan": is_scan,
                "multi_column_pages": multi_col_pages[:100],
                "text_over_image_pages": text_over_img_pages[:100],
                "rotated_or_vertical_text_pages": rotated_pages[:100],
                "form_field_pages": form_pages[:100],
                "fixed_table_cell_pages": table_pages[:100],
                "risky_layouts": risky_layouts,
                "verdict": verdict,
            }
        finally:
            doc.close()

    def iter_extract_blocks(self, path: Path) -> Iterator[PdfBlock]:
        doc = self._open(path)
        seen = 0
        blocks: list[PdfBlock] = []
        page_heights: dict[int, float] = {}
        try:
            check_page_count(doc.page_count)
            for p_idx, page in enumerate(doc, 1):
                page_w = float(page.rect.width)
                page_heights[p_idx] = round(float(page.rect.height), 2)
                raw = page.get_text("dict")
                for b in raw.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    lines = b.get("lines", [])
                    text = _join_block_lines(lines)
                    if not text.strip():
                        continue
                    size, color, bold, italic, serif, font_name = _dominant_style(lines)
                    x0, y0, x1, y1 = (round(float(v), 2) for v in b["bbox"])
                    align, indent = _block_align_and_indent(lines, (x0, y0, x1, y1), page_w)
                    rotation = _block_rotation(lines)
                    blocks.append(
                        PdfBlock(
                            page=p_idx,
                            block_no=int(b.get("number", seen)),
                            bbox=(x0, y0, x1, y1),
                            text=text,
                            font_size=size,
                            color_rgb=color,
                            bold=bold,
                            italic=italic,
                            serif=serif,
                            align=align,
                            indent=indent,
                            font_name=font_name,
                            rotation=rotation,
                        )
                    )
                    seen += 1
        finally:
            doc.close()

        classify_roles(blocks, page_heights)
        yield from blocks

    def extract_blocks(self, path: Path) -> list[PdfBlock]:
        return list(self.iter_extract_blocks(path))

    def iter_plain_text(self, path: Path) -> Iterator[str]:
        doc = self._open(path)
        try:
            for page in doc:
                yield page.get_text("text") or ""
        finally:
            doc.close()

    def extract_plain_text(self, path: Path) -> str:
        return "\n".join(self.iter_plain_text(path))

    def extract_bookmarks(self, path: Path) -> list[dict]:
        doc = self._open(path)
        try:
            return [
                {
                    "index": i,
                    "level": int(item[0]),
                    "title": str(item[1]),
                    "page": int(item[2]),
                }
                for i, item in enumerate(doc.get_toc(simple=True), 1)
                if len(item) >= 3 and str(item[1]).strip()
            ]
        finally:
            doc.close()

    def apply_edits(
        self,
        path: Path,
        edits: list[PdfEdit],
        *,
        bookmarks: dict[int, str] | None = None,
        config: AdaptiveLayoutConfig | None = None,
        neutralize_signatures: bool = False,
        allow_extra_pages: bool = False,
    ) -> PdfRenderResult:
        fitz = _pymupdf()
        cfg = config or AdaptiveLayoutConfig()
        doc = self._open(path)
        probe_doc = fitz.open()
        probe_page_indices: dict[int, int] = {}

        flags: list[dict] = []
        notes: list[str] = []
        by_page: dict[int, list[PdfEdit]] = {}
        for ed in edits:
            by_page.setdefault(ed.page, []).append(ed)

        def _get_probe_page(page_no: int):
            if page_no not in probe_page_indices:
                src_rect = doc[page_no - 1].rect
                probe_doc.new_page(width=src_rect.width, height=src_rect.height)
                probe_page_indices[page_no] = probe_doc.page_count - 1
            return probe_doc[probe_page_indices[page_no]]

        def _probe_fits(
            page_no: int,
            rect_t: tuple[float, float, float, float],
            markup: str,
            ed: PdfEdit,
            fs: float,
            lh: float,
            scale_low: float = 1.0,
        ) -> bool:
            p_page = _get_probe_page(page_no)
            css = _build_css(ed, fs, lh)
            spare, _ = p_page.insert_htmlbox(fitz.Rect(rect_t), markup, css=css, scale_low=scale_low)
            return spare >= 0

        try:
            work_rects: dict[int, tuple[float, float, float, float]] = {}
            markups: dict[int, str] = {}
            required_sizes: dict[int, float] = {}

            # Steps 1-3 (per-block probing on scratch probe doc without mutating target doc)
            for ed in edits:
                cov = check_glyph_coverage(ed.text, ed.target_lang, serif=ed.serif)
                if not cov["covered"]:
                    notes.append(
                        f"Page {ed.page} ({ed.segment_id}): missing glyphs in {cov['font_family']}: "
                        f"{''.join(cov['missing_chars'][:10])}"
                    )

                pr = doc[ed.page - 1].rect
                x0, y0, x1, y1 = (float(v) for v in ed.bbox)
                x1 = max(x0 + 1.0, x1)
                y1 = max(y0 + 1.0, max(y1, min(float(pr.y1) - 8.0, y1 + 2.0)))
                w_rect = (x0, y0, x1, y1)
                work_rects[id(ed)] = w_rect

                markup = _to_markup(ed.text, ed.target_lang)
                markups[id(ed)] = markup

                # Step 1 & Step 2: test at source font_size across line_height_steps
                fitted_at_source = False
                for lh in cfg.line_height_steps:
                    if _probe_fits(
                        ed.page, w_rect, markup, ed, float(ed.font_size), lh, scale_low=_METRIC_TOLERANCE_SCALE
                    ):
                        fitted_at_source = True
                        break
                if fitted_at_source:
                    required_sizes[id(ed)] = float(ed.font_size)
                    continue

                # Step 3: search font_size in [role_min .. ed.font_size]
                role_min = compute_role_min_size(ed.role, float(ed.font_size), cfg)
                step = max(0.1, float(cfg.font_step_pt))
                tight_lh = cfg.line_height_steps[-1]
                cand_sizes: list[float] = []
                cur = round(float(ed.font_size) - step, 2)
                while cur > role_min + 1e-6:
                    cand_sizes.append(cur)
                    cur = round(cur - step, 2)
                cand_sizes.append(round(role_min, 2))

                found_sz: float | None = None
                for c_sz in cand_sizes:
                    if _probe_fits(ed.page, w_rect, markup, ed, c_sz, tight_lh):
                        found_sz = c_sz
                        break
                required_sizes[id(ed)] = found_sz if found_sz is not None else round(role_min, 2)

            # Document-wide role harmonization (uniform across text-layer and OCR edits) + hierarchy enforcement
            source_role_sizes: dict[str, float] = {}
            min_role_floors: dict[str, float] = {}
            raw_role_sizes: dict[str, float] = {}
            role_has_shrink: dict[str, bool] = {}
            for ed in edits:
                role = ed.role
                src_fs = float(ed.font_size)
                req_fs = required_sizes[id(ed)]
                blk_min = compute_role_min_size(role, src_fs, cfg)
                source_role_sizes[role] = max(source_role_sizes.get(role, 0.0), src_fs)
                min_role_floors[role] = max(min_role_floors.get(role, 0.0), blk_min)
                if req_fs < src_fs - 1e-6:
                    role_has_shrink[role] = True
                raw_role_sizes[role] = min(raw_role_sizes.get(role, float("inf")), req_fs)

            for role, src_sz in source_role_sizes.items():
                if not role_has_shrink.get(role, False):
                    raw_role_sizes[role] = src_sz
                elif role in min_role_floors:
                    raw_role_sizes[role] = max(raw_role_sizes[role], min_role_floors[role])

            harmonized = enforce_hierarchy_sizes(raw_role_sizes, source_role_sizes, cfg) if raw_role_sizes else {}
            role_changes: list[dict] = []
            for role in ROLE_HIERARCHY:
                if role in harmonized:
                    src_sz = round(source_role_sizes[role], 2)
                    fin_sz = round(harmonized[role], 2)
                    if fin_sz < src_sz - 1e-6:
                        role_changes.append({"role": role, "source_size": src_sz, "final_size": fin_sz})

            blocks_shrunk = 0
            blocks_expanded = 0
            blocks_overflow_flagged = 0
            pending_continuations: list[tuple[bytes, float, float, dict]] = []

            # Apply redactions and render on each page
            for page_no, page_edits in sorted(by_page.items()):
                page = doc[page_no - 1]
                pr = page.rect
                page_rect_t = (float(pr.x0), float(pr.y0), float(pr.x1), float(pr.y1))

                if any(True for _ in page.widgets()):
                    notes.append(
                        f"Page {page_no}: interactive form fields present; "
                        "widget values are not translated automatically."
                    )

                saved_links = page.get_links()

                # 1. Redact old text without removing images or vector graphics
                for ed in page_edits:
                    rect = fitz.Rect(ed.bbox)
                    if ed.ocr_source == "ocr":
                        page.add_redact_annot(rect, fill=(1, 1, 1))
                        flags.append(
                            {
                                "page": page_no,
                                "segment_id": ed.segment_id,
                                "reason": "ocr_overlay_replacement",
                                "bbox": list(ed.bbox),
                            }
                        )
                    else:
                        page.add_redact_annot(rect, fill=None)
                page.apply_redactions(
                    images=fitz.PDF_REDACT_IMAGE_NONE,
                    graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                )

                if saved_links:
                    def _link_key(lnk: dict) -> tuple:
                        rect = lnk.get("from")
                        r_t = (
                            tuple(round(float(v), 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1))
                            if rect is not None
                            else ()
                        )
                        return (lnk.get("kind"), r_t, lnk.get("uri"), lnk.get("page"))

                    remaining_keys = {_link_key(lnk) for lnk in page.get_links()}
                    for lnk in saved_links:
                        if _link_key(lnk) not in remaining_keys:
                            clean_lnk = {k: v for k, v in lnk.items() if k not in ("xref", "id")}
                            try:
                                page.insert_link(clean_lnk)
                            except Exception:
                                pass

                # Collect static page obstacles (images + drawings)
                img_rects: list[tuple[float, float, float, float]] = []
                for img in page.get_images(full=True):
                    for ir in page.get_image_rects(img[0]):
                        img_rects.append((float(ir.x0), float(ir.y0), float(ir.x1), float(ir.y1)))

                drawing_rects: list[tuple[float, float, float, float]] = []
                for drw in page.get_drawings():
                    dr = drw.get("rect")
                    if dr is not None:
                        drawing_rects.append((float(dr.x0), float(dr.y0), float(dr.x1), float(dr.y1)))

                resolved_bboxes: dict[int, tuple[float, float, float, float]] = {
                    id(ed): tuple(float(v) for v in ed.bbox) for ed in page_edits
                }

                # Render blocks in top-to-bottom reading order
                for ed in sorted(page_edits, key=lambda e: (e.bbox[1], e.bbox[0])):
                    if abs(float(ed.rotation)) > 5.0:
                        flags.append(
                            {
                                "page": page_no,
                                "segment_id": ed.segment_id,
                                "reason": "rotated_or_vertical_text",
                                "rotation": ed.rotation,
                                "bbox": list(ed.bbox),
                            }
                        )
                    w_rect = work_rects[id(ed)]
                    markup = markups[id(ed)]
                    if role_has_shrink.get(ed.role, False) or (
                        harmonized.get(ed.role, float(ed.font_size))
                        < source_role_sizes.get(ed.role, float(ed.font_size)) - 1e-6
                    ):
                        target_size = min(float(ed.font_size), harmonized.get(ed.role, float(ed.font_size)))
                    else:
                        target_size = float(ed.font_size)

                    render_scale_low = (
                        _METRIC_TOLERANCE_SCALE
                        if abs(target_size - float(ed.font_size)) < 1e-6
                        else 1.0
                    )
                    chosen_lh: float | None = None
                    for lh in cfg.line_height_steps:
                        if _probe_fits(page_no, w_rect, markup, ed, target_size, lh, scale_low=render_scale_low):
                            chosen_lh = lh
                            break

                    if chosen_lh is not None:
                        css = _build_css(ed, target_size, chosen_lh)
                        page.insert_htmlbox(fitz.Rect(w_rect), markup, css=css, scale_low=render_scale_low)
                        if target_size < float(ed.font_size) - 1e-6:
                            blocks_shrunk += 1
                            notes.append(
                                f"Page {page_no} ({ed.segment_id}): font size adjusted "
                                f"{ed.font_size:.1f}pt -> {target_size:.1f}pt for role '{ed.role}'."
                            )
                        continue

                    # Step 4: Collision-free expansion
                    ed_bbox_t = tuple(float(v) for v in ed.bbox)
                    obstacles: list[tuple[float, float, float, float]] = [
                        resolved_bboxes[id(other)] for other in page_edits if other is not ed
                    ]
                    obstacles.extend(img_rects)
                    for dr in drawing_rects:
                        if not _rects_intersect(dr, ed_bbox_t):
                            obstacles.append(dr)

                    below_same_band = [
                        resolved_bboxes[id(other)][1]
                        for other in page_edits
                        if other is not ed
                        and other.bbox[1] > ed.bbox[1]
                        and other.bbox[0] < ed.bbox[2]
                        and other.bbox[2] > ed.bbox[0]
                    ]
                    next_reading_y0 = min(below_same_band) if below_same_band else None

                    cands = find_collision_free_expansion(
                        w_rect,
                        page_rect_t,
                        obstacles,
                        next_reading_y0=next_reading_y0,
                        min_gap=cfg.expansion_min_gap_pt,
                    )

                    expanded_box: tuple[float, float, float, float] | None = None
                    expanded_lh = cfg.line_height_steps[-1]
                    for cand in cands:
                        if _probe_fits(page_no, cand, markup, ed, target_size, cfg.line_height_steps[-1]):
                            expanded_box = cand
                            for lh in cfg.line_height_steps:
                                if _probe_fits(page_no, cand, markup, ed, target_size, lh):
                                    expanded_lh = lh
                                    break
                            break

                    if expanded_box is not None:
                        css = _build_css(ed, target_size, expanded_lh)
                        page.insert_htmlbox(fitz.Rect(expanded_box), markup, css=css, scale_low=1.0)
                        resolved_bboxes[id(ed)] = expanded_box
                        blocks_expanded += 1
                        if target_size < float(ed.font_size) - 1e-6:
                            blocks_shrunk += 1
                        notes.append(
                            f"Page {page_no} ({ed.segment_id}): expanded box collision-free to fit role '{ed.role}'."
                        )
                        continue

                    # Step 5: Fallback without clipping/dropping text
                    final_box = cands[-1] if cands else w_rect
                    css_min = _build_css(ed, target_size, cfg.line_height_steps[-1])
                    if allow_extra_pages:
                        story = fitz.Story(html=markup, user_css=css_min)
                        bio = BytesIO()
                        writer = fitz.DocumentWriter(bio)
                        dev = writer.begin_page(page.rect)
                        more, _ = story.place(fitz.Rect(final_box))
                        story.draw(dev, None)
                        writer.end_page()
                        cont_rect = fitz.Rect(
                            36.0,
                            48.0,
                            max(72.0, float(pr.width) - 36.0),
                            max(96.0, float(pr.height) - 48.0),
                        )
                        cont_count = 0
                        while more and cont_count < 20:
                            dev = writer.begin_page(page.rect)
                            more, filled = story.place(cont_rect)
                            story.draw(dev, None)
                            writer.end_page()
                            cont_count += 1
                            if filled[2] <= filled[0] or filled[3] <= filled[1]:
                                break
                        writer.close()
                        story_bytes = bio.getvalue()
                        sdoc = fitz.open(stream=story_bytes, filetype="pdf")
                        try:
                            page.show_pdf_page(page.rect, sdoc, 0)
                            spilled_pages = sdoc.page_count - 1
                        finally:
                            sdoc.close()
                        resolved_bboxes[id(ed)] = final_box
                        if final_box != w_rect:
                            blocks_expanded += 1
                        if target_size < float(ed.font_size) - 1e-6:
                            blocks_shrunk += 1
                        if spilled_pages > 0:
                            blocks_overflow_flagged += 1
                            flag_entry = {
                                "page": page_no,
                                "segment_id": ed.segment_id,
                                "reason": "overflow_after_adaptive_fit",
                                "role": ed.role,
                                "source_font_size": ed.font_size,
                                "final_font_size": round(target_size, 2),
                                "bbox": list(ed.bbox),
                                "final_bbox": [round(v, 2) for v in final_box],
                                "expanded_fit": True,
                                "spilled_to_extra_pages": True,
                            }
                            flags.append(flag_entry)
                            pending_continuations.append(
                                (story_bytes, float(pr.width), float(pr.height), flag_entry)
                            )
                        continue

                    spare2, used_scale = page.insert_htmlbox(
                        fitz.Rect(final_box), markup, css=css_min, scale_low=0.0
                    )
                    resolved_bboxes[id(ed)] = final_box
                    if final_box != w_rect:
                        blocks_expanded += 1
                    if target_size < float(ed.font_size) - 1e-6 or used_scale < 0.995:
                        blocks_shrunk += 1
                    blocks_overflow_flagged += 1
                    flags.append(
                        {
                            "page": page_no,
                            "segment_id": ed.segment_id,
                            "reason": "overflow_after_adaptive_fit",
                            "role": ed.role,
                            "source_font_size": ed.font_size,
                            "final_font_size": round(target_size * used_scale, 2),
                            "bbox": list(ed.bbox),
                            "final_bbox": [round(v, 2) for v in final_box],
                            "expanded_fit": spare2 >= 0,
                        }
                    )

            extra_pages_added = 0
            for story_bytes, cw, ch, flag_entry in pending_continuations:
                sdoc = fitz.open(stream=story_bytes, filetype="pdf")
                cont_page_nos: list[int] = []
                try:
                    for s_idx in range(1, sdoc.page_count):
                        cp = doc.new_page(width=cw, height=ch)
                        cp.show_pdf_page(cp.rect, sdoc, s_idx)
                        extra_pages_added += 1
                        cont_page_nos.append(doc.page_count)
                finally:
                    sdoc.close()
                flag_entry["continuation_pages"] = cont_page_nos
                notes.append(
                    f"Page {flag_entry['page']} ({flag_entry['segment_id']}): overflowing text spilled "
                    f"onto appended continuation page(s) {cont_page_nos} (--allow-extra-pages)."
                )

            bookmarks_updated = 0
            if bookmarks:
                toc = doc.get_toc(simple=False)
                changed_toc = False
                for idx_1based, item in enumerate(toc, 1):
                    if idx_1based in bookmarks and len(item) >= 2:
                        item[1] = bookmarks[idx_1based]
                        bookmarks_updated += 1
                        changed_toc = True
                if changed_toc:
                    doc.set_toc(toc)

            try:
                doc.subset_fonts()
            except Exception as exc:
                notes.append(f"font subsetting skipped: {exc}")

            if neutralize_signatures:
                for pg in doc:
                    for wg in list(pg.widgets()):
                        if wg.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                            pg.delete_widget(wg)
                cat = doc.pdf_catalog()
                doc.xref_set_key(cat, "Perms", "null")
                acro = doc.xref_get_key(cat, "AcroForm")
                if acro[0] == "xref":
                    ax = int(acro[1].split()[0])
                    doc.xref_set_key(ax, "SigFlags", "null")
                elif acro[0] == "dict":
                    doc.xref_set_key(cat, "AcroForm/SigFlags", "null")
                # Neutralize any detached /Type /Sig or /FT /Sig dictionary objects.
                for xr in range(1, doc.xref_length()):
                    try:
                        obj_str = doc.xref_object(xr, compressed=False)
                    except Exception:
                        continue
                    if "/Type /Sig" in obj_str or "/Type/Sig" in obj_str or "/ByteRange" in obj_str:
                        doc.update_object(xr, "<<>>")
                    elif "/FT /Sig" in obj_str or "/FT/Sig" in obj_str:
                        doc.xref_set_key(xr, "V", "null")
                        doc.xref_set_key(xr, "FT", "/Tx")
                notes.append(
                    "PDF digital signature fields/dictionaries were removed from the output; output is unsigned."
                )

            data = doc.tobytes(garbage=3, deflate=True)
            if neutralize_signatures:
                verify_doc = fitz.open(stream=data, filetype="pdf")
                try:
                    if verify_doc.page_count < 1:
                        raise InputError("neutralized PDF has zero pages")
                    if verify_doc.get_sigflags() > 0:
                        raise InputError("PDF signature flags remained in neutralized output")
                    for pg in verify_doc:
                        if any(wg.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE for wg in pg.widgets()):
                            raise InputError("PDF signature widget remained in neutralized output")
                finally:
                    verify_doc.close()
            layout_summary = {
                "role_sizes": harmonized,
                "source_role_sizes": {k: round(v, 2) for k, v in source_role_sizes.items()},
                "blocks_total": len(edits),
                "blocks_shrunk": blocks_shrunk,
                "blocks_expanded": blocks_expanded,
                "blocks_overflow_flagged": blocks_overflow_flagged,
                "bookmarks_updated": bookmarks_updated,
                "extra_pages_added": extra_pages_added,
            }
            return PdfRenderResult(
                data=data,
                flags=flags,
                notes=notes,
                role_changes=role_changes,
                layout_summary=layout_summary,
            )
        finally:
            probe_doc.close()
            doc.close()

    def side_by_side_png(self, source: Path, translated: Path, page_index: int, zoom: float = 1.5) -> bytes:
        fitz = _pymupdf()
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError as exc:
            raise DependencyMissingError(
                "compare requires Pillow: pip install 'tlate[compare]'"
            ) from exc

        doc_s = self._open(source)
        doc_t = self._open(translated)
        try:
            if page_index < 0 or page_index >= doc_s.page_count or page_index >= doc_t.page_count:
                raise InputError(
                    f"page {page_index + 1} out of range (source: {doc_s.page_count}, "
                    f"translated: {doc_t.page_count})"
                )
            mat = fitz.Matrix(zoom, zoom)
            pix_s = doc_s[page_index].get_pixmap(matrix=mat, alpha=False)
            pix_t = doc_t[page_index].get_pixmap(matrix=mat, alpha=False)
            img_s = Image.frombytes("RGB", (pix_s.width, pix_s.height), pix_s.samples)
            img_t = Image.frombytes("RGB", (pix_t.width, pix_t.height), pix_t.samples)
        finally:
            doc_s.close()
            doc_t.close()

        header_h = 36
        gap = 12
        width = img_s.width + gap + img_t.width
        height = header_h + max(img_s.height, img_t.height)
        canvas = Image.new("RGB", (width, height), (245, 245, 245))
        draw = ImageDraw.Draw(canvas)
        try:
            font = ImageFont.truetype("arial.ttf", 16)
        except OSError:
            font = ImageFont.load_default()
        draw.text((12, 9), f"SOURCE — {source.name} (p. {page_index + 1})", fill=(20, 20, 20), font=font)
        draw.text(
            (img_s.width + gap + 12, 9),
            f"TRANSLATION — {translated.name} (p. {page_index + 1})",
            fill=(20, 20, 20),
            font=font,
        )
        canvas.paste(img_s, (0, header_h))
        canvas.paste(img_t, (img_s.width + gap, header_h))
        draw.line([(img_s.width + gap // 2, 0), (img_s.width + gap // 2, height)], fill=(180, 180, 180), width=2)
        buf = BytesIO()
        canvas.save(buf, format="PNG")
        return buf.getvalue()
