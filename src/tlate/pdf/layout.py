"""Adaptive PDF layout rules: role classification, hierarchy sizing, and collision-free expansion.

Pure-Python module with zero third-party dependencies so core ``tlate`` stays dependency-free.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tlate.pdf import PdfBlock

ROLE_HIERARCHY: tuple[str, ...] = (
    "title",
    "heading",
    "subheading",
    "body",
    "caption",
    "footnote",
)

ACCEPTANCE_THRESHOLDS: dict[str, int | float] = {
    "page_count_diff_max": 0,
    "page_size_delta_max_pt": 0.1,
    "hierarchy_inversions_max": 0,
    "clipped_blocks_max": 0,
    "overlap_pairs_max": 0,
    "overlap_tolerance_pt": 1.0,
    "below_min_unflagged_max": 0,
    "role_size_stddev_max_pt": 0.5,
    "outside_text_pixel_diff_max_pct": 0.5,
    "missing_glyphs_max": 0,
    "text_match_min_ratio": 0.95,
}

_CAPTION_PREFIX_RE = re.compile(r"^(?:Figure\b|Fig\.|Table\b|Source:|Note:)", re.IGNORECASE)
_MARGIN_PT = 8.0


@dataclass
class AdaptiveLayoutConfig:
    role_min_sizes: dict[str, float] = field(
        default_factory=lambda: {
            "title": 12.0,
            "heading": 10.0,
            "subheading": 9.0,
            "body": 7.0,
            "caption": 6.5,
            "footnote": 6.0,
        }
    )
    role_min_ratios: dict[str, float] = field(
        default_factory=lambda: {
            "title": 0.75,
            "heading": 0.70,
            "subheading": 0.70,
            "body": 0.70,
            "caption": 0.70,
            "footnote": 0.70,
        }
    )
    line_height_steps: tuple[float, ...] = (1.15, 1.08, 1.02)
    min_role_gap_pt: float = 0.5
    font_step_pt: float = 0.5
    expansion_min_gap_pt: float = 2.0


def compute_role_min_size(
    role: str,
    source_size: float,
    config: AdaptiveLayoutConfig | None = None,
) -> float:
    """Return minimum allowed font size for ``role`` given ``source_size``.

    Combines the per-role relative ratio (``0.75x`` for ``title``, ``0.70x`` for other roles)
    with the per-role absolute floor (e.g., ``7.0pt`` for ``body``), while never enlarging
    above ``source_size`` when the source block is already smaller than the floor.
    """
    cfg = config or AdaptiveLayoutConfig()
    src = float(source_size)
    abs_floor = float(cfg.role_min_sizes.get(role, 7.0))
    ratio = float(cfg.role_min_ratios.get(role, 0.70))
    floor = max(abs_floor, round(src * ratio, 2))
    return round(min(src, floor), 2)


def _weighted_median_font_size(blocks: list[PdfBlock], fallback: float = 11.0) -> float:
    weighted: list[tuple[float, int]] = []
    for blk in blocks:
        weight = len(blk.text.strip())
        if weight > 0 and blk.font_size > 0:
            weighted.append((float(blk.font_size), weight))
    if not weighted:
        return fallback
    weighted.sort(key=lambda item: item[0])
    total = sum(w for _, w in weighted)
    half = total / 2.0
    acc = 0
    for size, w in weighted:
        acc += w
        if acc >= half:
            return size
    return weighted[-1][0]


def classify_roles(blocks: list[PdfBlock], page_heights: dict[int, float]) -> list[PdfBlock]:
    """Classify each ``PdfBlock.role`` in-place using document-wide character-weighted body size."""
    if not blocks:
        return blocks

    body_size = _weighted_median_font_size(blocks, fallback=11.0)
    max_p1_short = max(
        (b.font_size for b in blocks if b.page == 1 and len(b.text.strip()) <= 180),
        default=0.0,
    )

    has_distinct_p1_title = max_p1_short >= body_size * 1.65

    for blk in blocks:
        txt = blk.text.strip()
        fs = float(blk.font_size)
        page_h = float(page_heights.get(blk.page, 842.0))
        y0 = float(blk.bbox[1])

        if (
            (fs >= body_size * 1.45 and (not has_distinct_p1_title or fs >= max_p1_short * 0.88))
            or (
                blk.page == 1
                and fs >= body_size * 1.35
                and len(txt) <= 180
                and abs(fs - max_p1_short) < 1e-6
            )
        ):
            blk.role = "title"
        elif fs >= body_size * 1.20:
            blk.role = "heading"
        elif fs >= body_size * 1.06 or (blk.bold and len(txt) <= 120 and fs >= body_size * 0.98):
            blk.role = "subheading"
        elif fs <= body_size * 0.85 and y0 >= page_h * 0.78:
            blk.role = "footnote"
        elif fs <= body_size * 0.90 or (_CAPTION_PREFIX_RE.match(txt) and fs <= body_size * 0.95):
            blk.role = "caption"
        else:
            blk.role = "body"

    return blocks


def enforce_hierarchy_sizes(
    role_sizes: dict[str, float],
    source_role_sizes: dict[str, float],
    config: AdaptiveLayoutConfig,
) -> dict[str, float]:
    """Clamp sizes to source sizes and enforce descending ``ROLE_HIERARCHY`` order."""
    out: dict[str, float] = {}
    for role in ROLE_HIERARCHY:
        if role in role_sizes:
            src_limit = source_role_sizes.get(role, role_sizes[role])
            out[role] = round(min(float(role_sizes[role]), float(src_limit)), 2)

    present = [role for role in ROLE_HIERARCHY if role in out]
    gap = float(config.min_role_gap_pt)
    footnote_min = float(config.role_min_sizes.get("footnote", 6.5))

    for i in range(1, len(present)):
        higher = present[i - 1]
        lower = present[i]
        higher_sz = out[higher]

        if higher == "caption" and lower == "footnote":
            # Footnote may share size with caption if shrinking further would go below footnote_min,
            # while remaining strictly smaller than body when body is present.
            gapped = round(higher_sz - gap, 2)
            if out[lower] > gapped:
                if gapped >= footnote_min:
                    out[lower] = gapped
                else:
                    out[lower] = round(min(out[lower], higher_sz), 2)
            if "body" in out and out[lower] >= out["body"]:
                out[lower] = round(max(1.0, out["body"] - gap), 2)
            continue

        max_allowed = round(max(1.0, higher_sz - gap), 2)
        if out[lower] > max_allowed:
            out[lower] = max_allowed

    return out


def _rects_intersect(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def find_collision_free_expansion(
    rect: tuple[float, float, float, float],
    page_rect: tuple[float, float, float, float],
    obstacles: list[tuple[float, float, float, float]],
    next_reading_y0: float | None = None,
    min_gap: float = 2.0,
) -> list[tuple[float, float, float, float]]:
    """Return candidate expanded rects sorted by smallest area increase.

    Expands primarily downward into whitespace (and optionally rightward if clear) while:
    - staying within ``page_rect`` (8 pt margins),
    - having zero intersection between the expanded area and any obstacle padded by ``min_gap``,
    - keeping ``expanded_y1 <= next_reading_y0 - min_gap`` when ``next_reading_y0`` is below ``rect[1]``.
    """
    x0, y0, x1, y1 = (float(v) for v in rect)
    _, _, px1, py1 = (float(v) for v in page_rect)
    safe_x1 = max(x1, px1 - _MARGIN_PT)
    safe_y1 = max(y1, py1 - _MARGIN_PT)

    reading_limit = safe_y1
    if next_reading_y0 is not None and next_reading_y0 > y0:
        reading_limit = min(reading_limit, float(next_reading_y0) - min_gap)

    def _is_valid(cx1: float, cy1: float) -> bool:
        if cx1 <= x1 + 0.5 and cy1 <= y1 + 0.5:
            return False
        if cx1 > safe_x1 + 1e-6 or cy1 > safe_y1 + 1e-6:
            return False
        if next_reading_y0 is not None and next_reading_y0 > y0 and cy1 > float(next_reading_y0) - min_gap + 1e-6:
            return False
        for ox0, oy0, ox1, oy1 in obstacles:
            if ox1 <= x0 or oy1 <= y0:
                continue
            padded = (ox0 - min_gap, oy0 - min_gap, ox1 + min_gap, oy1 + min_gap)
            if cy1 > y1 and oy1 > y1 and _rects_intersect((x0, y1, cx1, cy1), padded):
                return False
            if cx1 > x1 and ox1 > x1 and _rects_intersect((x1, y0, cx1, cy1), padded):
                return False
        return True

    def _down_limit_for_width(cx1: float) -> float:
        limit = reading_limit
        for ox0, oy0, ox1, oy1 in obstacles:
            if ox1 <= x0 or oy1 <= y1:
                continue
            if ox0 - min_gap < cx1 and ox1 + min_gap > x0:
                if oy0 - min_gap >= y1:
                    limit = min(limit, oy0 - min_gap)
                else:
                    return y1
        return max(y1, limit)

    def _right_limit_for_height(cy1: float) -> float:
        limit = safe_x1
        for ox0, oy0, ox1, oy1 in obstacles:
            if oy1 <= y0 or ox1 <= x1:
                continue
            if oy0 - min_gap < cy1 and oy1 + min_gap > y0:
                if ox0 - min_gap >= x1:
                    limit = min(limit, ox0 - min_gap)
                else:
                    return x1
        return max(x1, limit)

    h = max(1.0, y1 - y0)
    w = max(1.0, x1 - x0)
    down_max = _down_limit_for_width(x1)
    y_targets: list[float] = []
    if down_max > y1 + 0.5:
        for delta in (10.0, 20.0, 36.0, 60.0, 100.0, 160.0, 240.0, h * 0.5, h, h * 2.0):
            cand_y = round(y1 + delta, 2)
            if y1 + 0.5 < cand_y < down_max:
                y_targets.append(cand_y)
        y_targets.append(round(down_max, 2))

    right_max_same_h = _right_limit_for_height(y1)
    x_targets: list[float] = [x1]
    if right_max_same_h > x1 + 4.0:
        for delta in (w * 0.25, w * 0.5, right_max_same_h - x1):
            cand_x = round(x1 + delta, 2)
            if x1 + 4.0 <= cand_x <= right_max_same_h:
                x_targets.append(cand_x)

    orig_area = (x1 - x0) * (y1 - y0)
    seen: set[tuple[float, float, float, float]] = set()
    candidates: list[tuple[float, float, float, float]] = []

    # Pure downward expansions first
    for cy1 in y_targets:
        cand = (round(x0, 2), round(y0, 2), round(x1, 2), round(cy1, 2))
        if cand not in seen and _is_valid(cand[2], cand[3]):
            seen.add(cand)
            candidates.append(cand)

    # Optional rightward and combined expansions
    for cx1 in x_targets[1:]:
        cand_r = (round(x0, 2), round(y0, 2), round(cx1, 2), round(y1, 2))
        if cand_r not in seen and _is_valid(cand_r[2], cand_r[3]):
            seen.add(cand_r)
            candidates.append(cand_r)
        down_max_wide = _down_limit_for_width(cx1)
        if down_max_wide > y1 + 0.5:
            for cy1 in y_targets:
                if cy1 <= down_max_wide + 1e-6:
                    cand_b = (round(x0, 2), round(y0, 2), round(cx1, 2), round(cy1, 2))
                    if cand_b not in seen and _is_valid(cand_b[2], cand_b[3]):
                        seen.add(cand_b)
                        candidates.append(cand_b)

    candidates.sort(key=lambda c: (((c[2] - c[0]) * (c[3] - c[1])) - orig_area, c[2] - x1))
    return candidates
