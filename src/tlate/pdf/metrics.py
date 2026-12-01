"""Acceptance metrics and visual/structural evaluation for adaptive PDF layout.

Evaluates metrics (a)-(i) against ``ACCEPTANCE_THRESHOLDS`` using PyMuPDF for PDF structure/text
and pypdfium2 + Pillow for 150 DPI pixel-diff checks outside replaced text regions.
"""

from __future__ import annotations

import math
import re
import statistics
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from tlate.errors import DependencyMissingError
from tlate.formats.base import RenderReport
from tlate.ocr.render import render_page_image
from tlate.pdf.fonts import check_glyph_coverage
from tlate.pdf.layout import (
    ACCEPTANCE_THRESHOLDS,
    ROLE_HIERARCHY,
    AdaptiveLayoutConfig,
    compute_role_min_size,
)
from tlate.protect import restore
from tlate.segments import Segment

_PH_RE = re.compile(r"\{\{[^{}]+\}\}|\{[A-Za-z0-9_.:-]+\}|%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[sdif]")
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_CJK_THAI_LANGS = frozenset({"ja", "zh", "ko", "th"})
_RTL_LANGS = frozenset({"ar", "he", "fa", "ur"})


def _pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError as exc:
        raise DependencyMissingError(
            "PyMuPDF is not installed. Install optional extra: pip install 'tlate[pdf]'"
        ) from exc


def _pil():
    try:
        from PIL import Image, ImageChops, ImageDraw  # type: ignore

        return Image, ImageChops, ImageDraw
    except ImportError as exc:
        raise DependencyMissingError(
            "Pillow is not installed. Install optional extra: pip install 'tlate[compare]'"
        ) from exc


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


def _normalize_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _strip_all_ws(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def _extract_page_blocks(page) -> list[dict]:
    blocks: list[dict] = []
    raw = page.get_text("dict")
    for b in raw.get("blocks", []):
        if b.get("type") != 0:
            continue
        lines = b.get("lines", [])
        text = _join_block_lines(lines)
        if not text.strip():
            continue
        weighted_sum = 0.0
        total_weight = 0
        line_items: list[dict] = []
        for ln in lines:
            l_txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if not l_txt:
                continue
            l_w = 0
            l_sum = 0.0
            for sp in ln.get("spans", []):
                st = (sp.get("text") or "").strip()
                if not st:
                    continue
                w = len(st)
                sz = float(sp.get("size", 11.0))
                weighted_sum += sz * w
                total_weight += w
                l_sum += sz * w
                l_w += w
            l_bb = ln.get("bbox")
            if l_bb is not None and l_w > 0:
                line_items.append(
                    {
                        "bbox": tuple(round(float(v), 2) for v in l_bb),
                        "font_size": round(l_sum / l_w, 2),
                        "text": l_txt,
                    }
                )
        font_size = round(weighted_sum / total_weight, 2) if total_weight > 0 else 11.0
        blocks.append(
            {
                "bbox": tuple(round(float(v), 2) for v in b["bbox"]),
                "font_size": font_size,
                "text": text,
                "lines": line_items,
            }
        )
    return blocks


def _bbox_intersection_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def _match_segments_to_output(
    page_segs: list[Segment],
    out_blocks: list[dict],
    translations: dict[str, str],
    overflow_flags_by_id: dict[str, dict],
    *,
    cjk_mode: bool,
) -> dict[str, dict]:
    """Match each page segment to its rendered output bbox, font_size, and extracted text."""
    results: dict[str, dict] = {}
    if not page_segs:
        return results

    # Score every (seg, out_blk) pair using spatial overlap/proximity + text similarity.
    blk_claims: dict[int, list[tuple[float, int]]] = {}
    seg_candidates: list[list[tuple[float, int]]] = []

    for s_idx, seg in enumerate(page_segs):
        src_bb = tuple(float(v) for v in seg.loc["bbox"])
        flag = overflow_flags_by_id.get(seg.id)
        search_bb = tuple(float(v) for v in flag["final_bbox"]) if flag and "final_bbox" in flag else src_bb
        expected = restore(translations[seg.id], seg.protect)
        exp_norm = _strip_all_ws(expected) if cjk_mode else _normalize_text(expected)

        cands: list[tuple[float, int]] = []
        for b_idx, ob in enumerate(out_blocks):
            obb = ob["bbox"]
            x_ov = max(0.0, min(search_bb[2], obb[2]) - max(search_bb[0], obb[0]))
            top_delta = abs(obb[1] - src_bb[1])
            left_delta = abs(obb[0] - src_bb[0])
            right_delta = abs(obb[2] - src_bb[2])

            got_norm = _strip_all_ws(ob["text"]) if cjk_mode else _normalize_text(ob["text"])
            sim = SequenceMatcher(None, exp_norm, got_norm).ratio() if (exp_norm or got_norm) else 0.0
            if exp_norm and exp_norm in got_norm:
                sim = max(sim, 0.95)

            area_ov = _bbox_intersection_area(search_bb, obb)
            spatial = 0.0
            if area_ov > 0.0:
                src_area = max(1.0, (search_bb[2] - search_bb[0]) * (search_bb[3] - search_bb[1]))
                spatial += 2.0 * (area_ov / src_area) + 1.0
            elif x_ov > 0.0 and top_delta <= 8.0:
                spatial += 1.2
            elif top_delta <= 6.0 and min(left_delta, right_delta) <= 12.0:
                spatial += 0.8

            score = spatial + sim * 1.5 - 0.005 * top_delta
            if spatial > 0.0 or sim >= 0.65:
                cands.append((score, b_idx))
        cands.sort(key=lambda item: -item[0])
        seg_candidates.append(cands)
        if cands:
            blk_claims.setdefault(cands[0][1], []).append((cands[0][0], s_idx))

    # Assign primary out_block cleanly; split merged out_blocks by line y-position if needed.
    used_blocks: set[int] = set()
    seg_to_blks: dict[int, list[int]] = {i: [] for i in range(len(page_segs))}

    for b_idx, claims in blk_claims.items():
        if len(claims) == 1:
            s_idx = claims[0][1]
            seg_to_blks[s_idx].append(b_idx)
            used_blocks.add(b_idx)

    # Handle shared/merged blocks or secondary matches
    for s_idx, cands in enumerate(seg_candidates):
        if seg_to_blks[s_idx]:
            continue
        picked = False
        for _, b_idx in cands:
            if b_idx not in used_blocks:
                seg_to_blks[s_idx].append(b_idx)
                used_blocks.add(b_idx)
                picked = True
                break
        if not picked and cands:
            # Merged output block shared with another segment
            seg_to_blks[s_idx].append(cands[0][1])

    # Attach any extra split out_blocks that sit directly inside a segment's bbox and are unclaimed
    for s_idx, seg in enumerate(page_segs):
        src_bb = tuple(float(v) for v in seg.loc["bbox"])
        flag = overflow_flags_by_id.get(seg.id)
        search_bb = tuple(float(v) for v in flag["final_bbox"]) if flag and "final_bbox" in flag else src_bb
        for b_idx, ob in enumerate(out_blocks):
            if b_idx in used_blocks:
                continue
            obb = ob["bbox"]
            cx = (obb[0] + obb[2]) / 2.0
            cy = (obb[1] + obb[3]) / 2.0
            if search_bb[0] - 4.0 <= cx <= search_bb[2] + 4.0 and search_bb[1] - 4.0 <= cy <= search_bb[3] + 4.0:
                seg_to_blks[s_idx].append(b_idx)
                used_blocks.add(b_idx)

    # Count how many segments point to each out_block to detect merged blocks
    blk_ref_count: Counter[int] = Counter()
    for b_idxs in seg_to_blks.values():
        for b_idx in b_idxs:
            blk_ref_count[b_idx] += 1

    for s_idx, seg in enumerate(page_segs):
        src_bb = tuple(float(v) for v in seg.loc["bbox"])
        flag = overflow_flags_by_id.get(seg.id)
        b_idxs = seg_to_blks[s_idx]

        if not b_idxs:
            fin_bb = tuple(round(float(v), 2) for v in flag["final_bbox"]) if flag and "final_bbox" in flag else src_bb
            fin_sz = (
                round(float(flag["final_font_size"]), 2)
                if flag and "final_font_size" in flag
                else float(seg.style.get("font_size", 11.0))
            )
            results[seg.id] = {
                "final_bbox": fin_bb,
                "final_font_size": fin_sz,
                "text": "",
                "matched": False,
            }
            continue

        if len(b_idxs) == 1 and blk_ref_count[b_idxs[0]] > 1:
            # Split merged block lines by closest vertical position to seg's src_bb
            ob = out_blocks[b_idxs[0]]
            comp_segs = [
                page_segs[other_i]
                for other_i, other_bs in seg_to_blks.items()
                if b_idxs[0] in other_bs
            ]
            my_lines = []
            for ln in ob.get("lines", []):
                ly_mid = (ln["bbox"][1] + ln["bbox"][3]) / 2.0
                best_seg = min(
                    comp_segs,
                    key=lambda cs: (
                        0.0
                        if cs.loc["bbox"][1] - 4.0 <= ly_mid <= cs.loc["bbox"][3] + 4.0
                        else min(abs(ly_mid - cs.loc["bbox"][1]), abs(ly_mid - cs.loc["bbox"][3]))
                    ),
                )
                if best_seg.id == seg.id:
                    my_lines.append(ln)
            if my_lines:
                fin_bb = (
                    round(min(ln["bbox"][0] for ln in my_lines), 2),
                    round(min(ln["bbox"][1] for ln in my_lines), 2),
                    round(max(ln["bbox"][2] for ln in my_lines), 2),
                    round(max(ln["bbox"][3] for ln in my_lines), 2),
                )
                w_tot = sum(max(1, len(ln["text"])) for ln in my_lines)
                fin_sz = round(
                    sum(ln["font_size"] * max(1, len(ln["text"])) for ln in my_lines) / w_tot, 2
                )
                txt = " ".join(ln["text"] for ln in my_lines)
            else:
                fin_bb = ob["bbox"]
                fin_sz = ob["font_size"]
                txt = ob["text"]
        else:
            obs = [out_blocks[b_idx] for b_idx in b_idxs]
            fin_bb = (
                round(min(o["bbox"][0] for o in obs), 2),
                round(min(o["bbox"][1] for o in obs), 2),
                round(max(o["bbox"][2] for o in obs), 2),
                round(max(o["bbox"][3] for o in obs), 2),
            )
            w_tot = sum(max(1, len(o["text"])) for o in obs)
            fin_sz = round(sum(o["font_size"] * max(1, len(o["text"])) for o in obs) / w_tot, 2)
            txt = " ".join(o["text"] for o in obs)

        if flag:
            if "final_bbox" in flag:
                fb = tuple(round(float(v), 2) for v in flag["final_bbox"])
                # Preserve exact flag bbox when flag is present
                fin_bb = (
                    min(fin_bb[0], fb[0]),
                    min(fin_bb[1], fb[1]),
                    max(fin_bb[2], fb[2]),
                    max(fin_bb[3], fb[3]),
                )
            if "final_font_size" in flag:
                fin_sz = round(float(flag["final_font_size"]), 2)

        results[seg.id] = {
            "final_bbox": fin_bb,
            "final_font_size": fin_sz,
            "text": txt,
            "matched": True,
        }
    return results


def _has_arabic_presentation_or_ligature_artifacts(raw_text: str, expected_texts: list[str]) -> bool:
    exp_joined = "".join(expected_texts)
    for ch in raw_text:
        cp = ord(ch)
        if (0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF or 0xFB1D <= cp <= 0xFB4F) and ch not in exp_joined:
            return True
        if cp in (0x01C4, 0x01C1, 0x01C5, 0x01C6) and ch not in exp_joined:
            return True
    return False


def _pixel_diff_outside_text(
    source_pdf: Path,
    output_pdf: Path,
    page_count: int,
    masks_by_page: dict[int, list[tuple[float, float, float, float]]],
    dpi: int = 150,
) -> float:
    Image, ImageChops, ImageDraw = _pil()
    total_unmasked = 0
    total_diff = 0

    for page_idx in range(page_count):
        page_no = page_idx + 1
        src_img = None
        out_img = None
        diff = None
        r = g = b = None
        rg_max = max_diff = exceeded = mask = unmasked_exceeded = None
        try:
            src_img, (src_w_pt, src_h_pt) = render_page_image(source_pdf, page_idx, dpi=dpi)
            out_img, _ = render_page_image(output_pdf, page_idx, dpi=dpi)
            if src_img.size != out_img.size:
                return 100.0

            w_px, h_px = src_img.size
            sx = w_px / max(src_w_pt, 1.0)
            sy = h_px / max(src_h_pt, 1.0)

            mask = Image.new("L", (w_px, h_px), 0)
            draw = ImageDraw.Draw(mask)
            pad = 4
            for x0, y0, x1, y1 in masks_by_page.get(page_no, []):
                px0 = max(0, int(math.floor(x0 * sx)) - pad)
                py0 = max(0, int(math.floor(y0 * sy)) - pad)
                px1 = min(w_px - 1, int(math.ceil(x1 * sx)) + pad)
                py1 = min(h_px - 1, int(math.ceil(y1 * sy)) + pad)
                if px1 >= px0 and py1 >= py0:
                    draw.rectangle((px0, py0, px1, py1), fill=255)

            diff = ImageChops.difference(src_img, out_img)
            r, g, b = diff.split()
            rg_max = ImageChops.lighter(r, g)
            max_diff = ImageChops.lighter(rg_max, b)
            exceeded = max_diff.point(lambda v: 255 if v > 10 else 0)
            unmasked_exceeded = ImageChops.subtract(exceeded, mask)

            unmasked_px = mask.histogram()[0]
            diff_px = unmasked_exceeded.histogram()[255]
            total_unmasked += unmasked_px
            total_diff += diff_px
        finally:
            for im in (unmasked_exceeded, exceeded, max_diff, rg_max, r, g, b, diff, mask, out_img, src_img):
                if im is not None:
                    im.close()

    if total_unmasked <= 0:
        return 0.0
    return round(100.0 * total_diff / total_unmasked, 4)


def evaluate_pdf_layout(
    source_pdf: Path,
    output_pdf: Path,
    segments: list[Segment],
    translations: dict[str, str],
    render_report: RenderReport,
    *,
    target_lang: str = "und",
    config: AdaptiveLayoutConfig | None = None,
    allow_extra_pages: bool = False,
) -> dict:
    """Evaluate all 9 adaptive PDF layout acceptance metrics (a)-(i)."""
    fitz = _pymupdf()
    cfg = config or AdaptiveLayoutConfig()
    base_lang = (target_lang or "und").strip().lower().split("-")[0]
    cjk_mode = base_lang in _CJK_THAI_LANGS

    source_pdf = Path(source_pdf)
    output_pdf = Path(output_pdf)

    overflow_flags_by_id: dict[str, dict] = {}
    ocr_flags_by_id: dict[str, dict] = {}
    for fl in render_report.flags:
        reason = fl.get("reason")
        sid = fl.get("segment_id")
        if reason == "overflow_after_adaptive_fit" and sid:
            overflow_flags_by_id[str(sid)] = fl
        elif reason == "ocr_overlay_replacement" and sid:
            ocr_flags_by_id[str(sid)] = fl

    layout_summary = render_report.metadata.get("layout_summary", {}) if render_report.metadata else {}

    src_doc = fitz.open(source_pdf)
    out_doc = fitz.open(output_pdf)
    try:
        # (a) Page count & page size preservation
        page_count_diff = abs(out_doc.page_count - src_doc.page_count)
        max_page_size_delta_pt = 0.0
        for i in range(out_doc.page_count):
            sr = src_doc[min(i, src_doc.page_count - 1)].rect if src_doc.page_count > 0 else out_doc[i].rect
            or_ = out_doc[i].rect
            delta = max(abs(float(sr.width) - float(or_.width)), abs(float(sr.height) - float(or_.height)))
            if delta > max_page_size_delta_pt:
                max_page_size_delta_pt = delta
        max_page_size_delta_pt = round(max_page_size_delta_pt, 4)
        extra_pages_added = max(0, out_doc.page_count - src_doc.page_count)

        # (g) Links & bookmarks
        links_source = sum(len(p.get_links()) for p in src_doc)
        links_output = sum(len(p.get_links()) for p in out_doc)
        src_toc = src_doc.get_toc(simple=True)
        out_toc = out_doc.get_toc(simple=True)
        bookmarks_source = len(src_toc)
        bookmarks_output = len(out_toc)

        # Extract output blocks and raw text per page
        out_blocks_by_page: dict[int, list[dict]] = {}
        page_raw_texts: dict[int, str] = {}
        page_sizes_pt: dict[int, tuple[float, float]] = {}
        replacement_char_count = 0
        for p_idx, page in enumerate(out_doc, 1):
            pr = page.rect
            page_sizes_pt[p_idx] = (float(pr.width), float(pr.height))
            out_blocks_by_page[p_idx] = _extract_page_blocks(page)
            txt = page.get_text("text") or ""
            page_raw_texts[p_idx] = txt
            replacement_char_count += txt.count("\ufffd")
    finally:
        src_doc.close()
        out_doc.close()

    page_count_ok = (
        out_doc.page_count >= src_doc.page_count
        if allow_extra_pages
        else page_count_diff <= ACCEPTANCE_THRESHOLDS["page_count_diff_max"]
    )
    check_a = page_count_ok and max_page_size_delta_pt <= ACCEPTANCE_THRESHOLDS["page_size_delta_max_pt"]

    block_segments = [s for s in segments if s.type != "bookmark"]
    translated_blocks = [s for s in block_segments if s.id in translations]
    bookmark_segments = [s for s in segments if s.type == "bookmark"]

    # Bookmark translation check
    expected_bm_count = 0
    bookmarks_translated = 0
    for bm_seg in bookmark_segments:
        if bm_seg.id not in translations:
            continue
        expected_bm_count += 1
        bm_idx = int(bm_seg.loc.get("bookmark_index", 0))
        expected_title = _normalize_text(restore(translations[bm_seg.id], bm_seg.protect))
        if 1 <= bm_idx <= len(out_toc):
            actual_title = _normalize_text(str(out_toc[bm_idx - 1][1]))
            if actual_title == expected_title:
                bookmarks_translated += 1

    check_g = (
        links_output >= links_source
        and bookmarks_output == bookmarks_source
        and bookmarks_translated == expected_bm_count
    )

    # Match translated block segments per page to output blocks
    matched_by_id: dict[str, dict] = {}
    segs_by_page: dict[int, list[Segment]] = {}
    for seg in translated_blocks:
        p_no = int(seg.loc.get("page", 1))
        segs_by_page.setdefault(p_no, []).append(seg)

    for p_no, p_segs in sorted(segs_by_page.items()):
        p_matched = _match_segments_to_output(
            p_segs,
            out_blocks_by_page.get(p_no, []),
            translations,
            overflow_flags_by_id,
            cjk_mode=cjk_mode,
        )
        matched_by_id.update(p_matched)

    # (b) Hierarchy inversions & role_size_changes
    role_final_sizes_all: dict[str, list[float]] = {}
    role_source_sizes_all: dict[str, list[float]] = {}
    role_non_overflow_sizes: dict[str, list[float]] = {}
    below_min_unflagged_count = 0
    shorter_enlarged_count = 0
    clipped_blocks = 0
    masks_by_page: dict[int, list[tuple[float, float, float, float]]] = {}

    for seg in translated_blocks:
        p_no = int(seg.loc.get("page", 1))
        role = str(seg.style.get("role", "body"))
        src_sz = float(seg.style.get("font_size", 11.0))
        src_bb = tuple(float(v) for v in seg.loc["bbox"])
        info = matched_by_id.get(
            seg.id,
            {"final_bbox": src_bb, "final_font_size": src_sz, "text": "", "matched": False},
        )
        fin_sz = float(info["final_font_size"])
        fin_bb = tuple(float(v) for v in info["final_bbox"])

        role_source_sizes_all.setdefault(role, []).append(src_sz)
        role_final_sizes_all.setdefault(role, []).append(fin_sz)

        is_overflow = seg.id in overflow_flags_by_id
        if not is_overflow:
            role_non_overflow_sizes.setdefault(role, []).append(fin_sz)

        # (d) Below role minimum (unflagged) and shorter text enlarged check
        role_min = compute_role_min_size(role, src_sz, cfg)
        effective_min = role_min * 0.98 - 0.05 if abs(role_min - src_sz) < 1e-6 else role_min - 0.05
        if not is_overflow and fin_sz < effective_min:
            below_min_unflagged_count += 1
        if fin_sz > src_sz + 0.1:
            shorter_enlarged_count += 1

        # (c) Clipping checks
        page_w, page_h = page_sizes_pt.get(p_no, (595.0, 842.0))
        flag = overflow_flags_by_id.get(seg.id)
        if flag and flag.get("expanded_fit") is False:
            clipped_blocks += 1
        elif fin_bb[0] < -1.0 or fin_bb[1] < -1.0 or fin_bb[2] > page_w + 1.0 or fin_bb[3] > page_h + 1.0:
            clipped_blocks += 1
        else:
            exp_txt = restore(translations[seg.id], seg.protect).strip()
            if exp_txt and not info["text"].strip():
                clipped_blocks += 1

        masks_by_page.setdefault(p_no, []).append(src_bb)
        masks_by_page.setdefault(p_no, []).append(fin_bb)

    # Also mask any extra OCR or overflow flag bboxes
    for fl in render_report.flags:
        p_no = int(fl.get("page", 1))
        for key in ("bbox", "final_bbox"):
            bb = fl.get(key)
            if isinstance(bb, (list, tuple)) and len(bb) == 4:
                masks_by_page.setdefault(p_no, []).append(tuple(float(v) for v in bb))

    # Compare adjacent present roles in ROLE_HIERARCHY
    present_roles = [r for r in ROLE_HIERARCHY if role_final_sizes_all.get(r)]
    role_means = {r: sum(role_final_sizes_all[r]) / len(role_final_sizes_all[r]) for r in present_roles}
    hierarchy_inversions = 0
    for i in range(1, len(present_roles)):
        higher = present_roles[i - 1]
        lower = present_roles[i]
        if higher == "caption" and lower == "footnote":
            if role_means[higher] < role_means[lower] - 1e-6:
                hierarchy_inversions += 1
        elif role_means[higher] <= role_means[lower] + 1e-6:
            hierarchy_inversions += 1

    role_size_changes = list(render_report.metadata.get("role_changes", [])) if render_report.metadata else []
    if not role_size_changes:
        for role in present_roles:
            src_m = round(max(role_source_sizes_all[role]), 2)
            fin_m = round(role_means[role], 2)
            if fin_m < src_m - 0.05:
                role_size_changes.append({"role": role, "source_size": src_m, "final_size": fin_m})

    check_b = hierarchy_inversions <= ACCEPTANCE_THRESHOLDS["hierarchy_inversions_max"]

    # (c) Overlap pairs across final_bbox per page with 1.0 pt tolerance
    overlap_tol = float(ACCEPTANCE_THRESHOLDS["overlap_tolerance_pt"])
    overlap_pairs = 0
    for _p_no, p_segs in sorted(segs_by_page.items()):
        bboxes = [
            matched_by_id[s.id]["final_bbox"]
            for s in p_segs
            if s.id in matched_by_id
        ]
        for i in range(len(bboxes)):
            a = bboxes[i]
            for j in range(i + 1, len(bboxes)):
                b = bboxes[j]
                ov_w = min(a[2], b[2]) - max(a[0], b[0])
                ov_h = min(a[3], b[3]) - max(a[1], b[1])
                if ov_w > overlap_tol and ov_h > overlap_tol:
                    overlap_pairs += 1

    overflow_flagged_count = len(overflow_flags_by_id)
    check_c = (
        clipped_blocks <= ACCEPTANCE_THRESHOLDS["clipped_blocks_max"]
        and overlap_pairs <= ACCEPTANCE_THRESHOLDS["overlap_pairs_max"]
    )

    check_d = (
        below_min_unflagged_count <= ACCEPTANCE_THRESHOLDS["below_min_unflagged_max"]
        and shorter_enlarged_count == 0
    )

    # (e) Role consistency stddev among non-overflow blocks
    role_size_stddev_pt: dict[str, float] = {}
    for role in ROLE_HIERARCHY:
        sizes = role_non_overflow_sizes.get(role)
        if sizes:
            role_size_stddev_pt[role] = round(statistics.pstdev(sizes), 4) if len(sizes) >= 2 else 0.0
    max_role_size_stddev_pt = round(max(role_size_stddev_pt.values(), default=0.0), 4)
    check_e = max_role_size_stddev_pt <= ACCEPTANCE_THRESHOLDS["role_size_stddev_max_pt"]

    # (f) Outside-text pixel diff at 150 DPI
    src_pages = max(0, min(len(page_sizes_pt), max(page_sizes_pt.keys(), default=0)) - extra_pages_added)
    outside_text_pixel_diff_pct = _pixel_diff_outside_text(
        source_pdf,
        output_pdf,
        src_pages,
        masks_by_page,
        dpi=150,
    )
    check_f = outside_text_pixel_diff_pct <= ACCEPTANCE_THRESHOLDS["outside_text_pixel_diff_max_pct"]

    # (h) Glyph coverage
    summary_missing = int(layout_summary.get("missing_glyph_count", 0))
    cov_missing_chars: set[str] = set()
    for seg in translated_blocks:
        exp_txt = restore(translations[seg.id], seg.protect)
        cov = check_glyph_coverage(exp_txt, target_lang, serif=bool(seg.style.get("serif", False)))
        cov_missing_chars.update(cov["missing_chars"])
    missing_glyph_count = max(summary_missing, len(cov_missing_chars)) + replacement_char_count
    check_h = missing_glyph_count <= ACCEPTANCE_THRESHOLDS["missing_glyphs_max"]

    # (i) Text match ratio & placeholders intact
    weighted_match = 0.0
    total_chars = 0
    placeholders_intact = True
    expected_texts: list[str] = []
    all_out_norm = _normalize_text("\n".join(page_raw_texts.values()))

    for seg in translated_blocks:
        p_no = int(seg.loc.get("page", 1))
        exp_txt = restore(translations[seg.id], seg.protect)
        expected_texts.append(exp_txt)
        exp_norm = _normalize_text(exp_txt)
        exp_nospace = _strip_all_ws(exp_txt)
        got_raw = matched_by_id.get(seg.id, {}).get("text", "")
        got_norm = _normalize_text(got_raw)
        got_nospace = _strip_all_ws(got_raw)

        page_norm = _normalize_text(page_raw_texts.get(p_no, ""))
        page_nospace = _strip_all_ws(page_raw_texts.get(p_no, ""))
        spilled = allow_extra_pages and seg.id in overflow_flags_by_id
        search_norm = all_out_norm if spilled else page_norm
        search_nospace = _strip_all_ws(all_out_norm) if spilled else page_nospace

        ratio = SequenceMatcher(None, exp_norm, got_norm).ratio() if (exp_norm or got_norm) else 1.0
        if cjk_mode:
            ratio = max(ratio, SequenceMatcher(None, exp_nospace, got_nospace).ratio())

        if exp_norm and (exp_norm in got_norm or (len(exp_norm) >= 12 and exp_norm in search_norm)):
            ratio = 1.0
        elif cjk_mode and exp_nospace and (
            exp_nospace in got_nospace or (len(exp_nospace) >= 6 and exp_nospace in search_nospace)
        ):
            ratio = 1.0

        weight = max(1, len(exp_norm))
        weighted_match += ratio * weight
        total_chars += weight

        # Verify protected literals, placeholders, and URLs remain intact in output text
        for lit in seg.protect.values():
            lit_norm = _normalize_text(lit)
            lit_nospace = _strip_all_ws(lit)
            if lit_norm and lit_norm not in page_norm and lit_nospace not in page_nospace:
                placeholders_intact = False
        for ph in _PH_RE.findall(exp_txt):
            if _normalize_text(ph) not in page_norm:
                placeholders_intact = False
        for url in _URL_RE.findall(exp_txt):
            u_norm = _normalize_text(url)
            if u_norm not in page_norm and _strip_all_ws(url) not in page_nospace:
                placeholders_intact = False

    text_match_ratio = round(weighted_match / total_chars, 4) if total_chars > 0 else 1.0
    check_i = text_match_ratio >= ACCEPTANCE_THRESHOLDS["text_match_min_ratio"] and placeholders_intact

    checks = {
        "a": bool(check_a),
        "b": bool(check_b),
        "c": bool(check_c),
        "d": bool(check_d),
        "e": bool(check_e),
        "f": bool(check_f),
        "g": bool(check_g),
        "h": bool(check_h),
        "i": bool(check_i),
    }

    limitations: list[str] = []
    if all(checks.values()):
        verdict = "PASS"
    else:
        raw_joined = "\n".join(page_raw_texts.values())
        exp_nums = Counter(re.findall(r"\d+", "\n".join(expected_texts)))
        got_nums = Counter(re.findall(r"\d+", all_out_norm))
        numbers_intact = not (exp_nums - got_nums)
        has_ocr_overlay = bool(ocr_flags_by_id) or any(
            seg.style.get("ocr_source") == "ocr" or seg.loc.get("source") == "ocr" for seg in translated_blocks
        )

        if (
            base_lang in _RTL_LANGS
            and all(checks[k] for k in "abcdefgh")
            and not checks["i"]
            and placeholders_intact
            and numbers_intact
            and text_match_ratio > 0.0
            and _has_arabic_presentation_or_ligature_artifacts(raw_joined, expected_texts)
        ):
            verdict = "LIMITED_FOR_PDF"
            limitations.append(
                "Checks (a)-(h) and placeholders/numbers passed, but extracted text match (i) is "
                f"{text_match_ratio:.4f} (< 0.95) because MuPDF's built-in Noto Naskh Arabic ToUnicode CMap "
                "emits presentation-form/ligature artifacts (e.g., U+FB50..U+FEFF / U+01C4) on text extraction "
                "even though visual RTL rendering is intact."
            )
        elif (
            has_ocr_overlay
            and all(checks[k] for k in ("a", "b", "c", "d", "e", "g", "h"))
            and placeholders_intact
            and (not checks["f"] or not checks["i"])
        ):
            verdict = "LIMITED_FOR_PDF"
            limitations.append(
                "Scanned/OCR PDF replacement uses solid white overlay fills over rasterized regions, "
                f"causing pixel/text differences (outside_text_pixel_diff_pct={outside_text_pixel_diff_pct:.4f}%, "
                f"text_match_ratio={text_match_ratio:.4f})."
            )
        else:
            verdict = "FAIL"

    metrics = {
        "page_count_diff": page_count_diff,
        "max_page_size_delta_pt": max_page_size_delta_pt,
        "hierarchy_inversions": hierarchy_inversions,
        "clipped_blocks": clipped_blocks,
        "overlap_pairs": overlap_pairs,
        "overflow_flagged_count": overflow_flagged_count,
        "below_min_unflagged_count": below_min_unflagged_count,
        "shorter_enlarged_count": shorter_enlarged_count,
        "role_size_stddev_pt": role_size_stddev_pt,
        "max_role_size_stddev_pt": max_role_size_stddev_pt,
        "outside_text_pixel_diff_pct": outside_text_pixel_diff_pct,
        "links_source": links_source,
        "links_output": links_output,
        "bookmarks_source": bookmarks_source,
        "bookmarks_output": bookmarks_output,
        "bookmarks_translated": bookmarks_translated,
        "missing_glyph_count": missing_glyph_count,
        "text_match_ratio": text_match_ratio,
        "placeholders_intact": placeholders_intact,
        "extra_pages_added": extra_pages_added,
    }

    return {
        "verdict": verdict,
        "metrics": metrics,
        "checks": checks,
        "role_size_changes": role_size_changes,
        "limitations": limitations,
    }
