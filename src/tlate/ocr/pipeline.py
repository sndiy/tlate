"""Per-page hybrid OCR extraction pipeline (text_layer / ocr / mixed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tlate.checkpoint import ExtractCheckpoint
from tlate.errors import OverwriteRefusedError, SafetyError
from tlate.images import export_flagged_crops
from tlate.languages import normalize_lang
from tlate.limits import (
    ResourceLimits,
    check_file_size,
    check_page_count,
    check_segment_count,
    flag_oversized_segment,
)
from tlate.ocr.engines import OcrEngine, get_ocr_engine
from tlate.ocr.render import (
    check_pdf_access_pypdfium2,
    draw_bbox_overlay,
    extract_text_layer_pypdfium2,
    page_count_pypdfium2,
    render_page_image,
)
from tlate.ocr.types import OcrBox, OcrPipelineResult, PageOcrSummary
from tlate.pdf import PdfBlock
from tlate.pdf.layout import classify_roles
from tlate.protect import DEFAULT_OPTIONS, has_translatable_text, mask
from tlate.protection import (
    LEGAL_NOTICE_MESSAGE,
    LegalContentScanner,
    enforce_protection_policy,
)
from tlate.safety import sha256_file, unique_path, write_new_bytes
from tlate.segments import Segment, meta_path_for, stream_write_segments
from tlate.skip_rules import classify_skip_reason

MIN_TEXT_LAYER_CHARS = 40
MAX_BAD_CHAR_RATIO = 0.15
MIN_ALNUM_RATIO = 0.35


def _is_text_garbled(text: str) -> bool:
    """Return True when extracted text layer is empty, too short, or corrupted/garbled."""
    stripped = "".join(text.split())
    if len(stripped) < MIN_TEXT_LAYER_CHARS:
        return True
    bad = 0
    alnum = 0
    for ch in stripped:
        code = ord(ch)
        if ch == "\ufffd" or (0xE000 <= code <= 0xF8FF) or (0xF0000 <= code <= 0x10FFFF):
            bad += 1
        elif code < 32 or (0x7F <= code <= 0x9F):
            bad += 1
        if ch.isalnum():
            alnum += 1
    if (bad / len(stripped)) > MAX_BAD_CHAR_RATIO:
        return True
    if (alnum / len(stripped)) < MIN_ALNUM_RATIO:
        return True
    return False


def _box_area(b: tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _overlap_metrics(
    ocr_box: tuple[float, float, float, float],
    text_box: tuple[float, float, float, float],
) -> tuple[float, float]:
    """Return ``(iou, intersection / ocr_area)``."""
    ix0 = max(ocr_box[0], text_box[0])
    iy0 = max(ocr_box[1], text_box[1])
    ix1 = min(ocr_box[2], text_box[2])
    iy1 = min(ocr_box[3], text_box[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0, 0.0
    ocr_area = _box_area(ocr_box)
    txt_area = _box_area(text_box)
    union = ocr_area + txt_area - inter
    iou = inter / union if union > 0 else 0.0
    cov = inter / ocr_area if ocr_area > 0 else 0.0
    return iou, cov


def _overlaps_any_text_box(
    ocr_box: tuple[float, float, float, float],
    text_boxes: list[tuple[float, float, float, float]],
) -> bool:
    for tb in text_boxes:
        iou, cov = _overlap_metrics(ocr_box, tb)
        if iou > 0.35 or cov > 0.60:
            return True
    return False


def _scale_ocr_box(
    box: OcrBox,
    img_size: tuple[int, int],
    page_size_pt: tuple[float, float],
) -> OcrBox:
    img_w, img_h = img_size
    page_w, page_h = page_size_pt
    sx = page_w / max(float(img_w), 1.0)
    sy = page_h / max(float(img_h), 1.0)
    x0, y0, x1, y1 = box.bbox
    scaled = (
        round(max(0.0, min(page_w, x0 * sx)), 2),
        round(max(0.0, min(page_h, y0 * sy)), 2),
        round(max(0.0, min(page_w, x1 * sx)), 2),
        round(max(0.0, min(page_h, y1 * sy)), 2),
    )
    return OcrBox(bbox=scaled, text=box.text, confidence=box.confidence)


def _resolve_engine(engine: OcrEngine | str | None) -> OcrEngine:
    if isinstance(engine, OcrEngine):
        return engine
    return get_ocr_engine(engine)


def _build_page_segment(
    item: dict[str, Any],
    *,
    temp_id: str,
    src_lang: str,
    tgt_lang: str | None,
    min_confidence: float,
    limits: ResourceLimits | None,
) -> Segment:
    masked, protect = mask(item["text"], DEFAULT_OPTIONS)
    conf = round(float(item["confidence"]), 4)
    src_kind = str(item["source"])
    flags: list[str] = []
    if src_kind == "ocr" and conf < min_confidence:
        flags.append("low_ocr_confidence")

    skip_reason = classify_skip_reason(masked, source_lang=src_lang, target_lang=tgt_lang)
    if skip_reason is None and not has_translatable_text(masked):
        skip_reason = "no_translatable_text"
    status = "skip" if skip_reason is not None else "pending"

    seg = Segment(
        id=temp_id,
        type="block",
        text=masked,
        style={
            "font_size": item["font_size"],
            "color_rgb": [0.0, 0.0, 0.0],
            "bold": False,
            "italic": False,
            "serif": False,
            "ocr_source": src_kind,
            "ocr_confidence": conf,
            "review_flags": flags,
        },
        loc={
            "page": item["page"],
            "bbox": list(item["bbox"]),
            "source": src_kind,
        },
        protect=protect,
        status=status,
        source_lang=src_lang,
        target_lang=tgt_lang,
        skip_reason=skip_reason,
    )
    return flag_oversized_segment(seg, limits)


def run_ocr(
    source: Path,
    *,
    engine: OcrEngine | str | None = None,
    source_lang: str = "auto",
    target_lang: str | None = None,
    dpi: int = 200,
    min_confidence: float = 0.75,
    overlay_dir: Path | None = None,
    dry_run: bool = False,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    crop_dir: Path | None = None,
    crop_max_side: int = 512,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
) -> OcrPipelineResult:
    """Run per-page hybrid OCR extraction on ``source`` PDF without modifying it."""
    source = Path(source)
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False) if target_lang is not None else None

    check_file_size(source, limits)
    prot_report = enforce_protection_policy(
        source,
        command="ocr",
        fmt="pdf",
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        limits=limits,
    )
    check_pdf_access_pypdfium2(source, limits=limits)
    digest = sha256_file(source)
    total_pages = page_count_pypdfium2(source, limits=limits)
    check_page_count(total_pages, limits)

    resolved_engine: OcrEngine | None = engine if isinstance(engine, OcrEngine) else None
    used_engine_name = resolved_engine.name if resolved_engine is not None else "none(text_layer)"

    ckpt: ExtractCheckpoint | None = None
    saved_units: dict[str, dict] = {}
    if checkpoint_path is not None:
        ckpt = ExtractCheckpoint(checkpoint_path)
        if resume and Path(checkpoint_path).is_file():
            header, saved_units = ckpt.load(expected_sha256=digest, expected_format="pdf")
            if header is None and not dry_run:
                ckpt.write_header(
                    source_sha256=digest,
                    fmt="pdf",
                    source_lang=src_lang,
                    target_lang=tgt_lang,
                )
        elif not dry_run:
            if Path(checkpoint_path).exists() and not resume:
                raise OverwriteRefusedError(f"refusing to overwrite existing checkpoint: {checkpoint_path}")
            ckpt.write_header(
                source_sha256=digest,
                fmt="pdf",
                source_lang=src_lang,
                target_lang=tgt_lang,
            )

    segments: list[Segment] = []
    page_modes: dict[int, str] = {}
    page_heights: dict[int, float] = {}
    page_summaries: list[PageOcrSummary] = []
    overlay_files: list[Path] = []

    for page_no in range(1, total_pages + 1):
        unit_key = f"page:{page_no}"
        if resume and unit_key in saved_units:
            rec = saved_units[unit_key]
            page_segs = [Segment.from_dict(d) for d in rec["segments"]]
            segments.extend(page_segs)
            umeta = rec.get("meta") or {}
            page_heights[page_no] = float(umeta.get("height_pt", 842.0))
            default_text_cnt = sum(1 for s in page_segs if s.style.get("ocr_source") == "text_layer")
            text_cnt = int(umeta.get("text_blocks", default_text_cnt))
            ocr_cnt = int(umeta.get("ocr_blocks", sum(1 for s in page_segs if s.style.get("ocr_source") == "ocr")))
            low_cnt = int(
                umeta.get(
                    "low_confidence",
                    sum(1 for s in page_segs if "low_ocr_confidence" in (s.style.get("review_flags") or [])),
                )
            )
            mode = str(
                umeta.get(
                    "mode",
                    "mixed" if (text_cnt and ocr_cnt) else ("ocr" if ocr_cnt else "text_layer"),
                )
            )
            if umeta.get("engine") and umeta["engine"] != "none(text_layer)":
                used_engine_name = str(umeta["engine"])
            page_modes[page_no] = mode
            page_summaries.append(
                PageOcrSummary(
                    page=page_no,
                    mode=mode,
                    text_blocks=text_cnt,
                    ocr_blocks=ocr_cnt,
                    low_confidence=low_cnt,
                )
            )
            continue

        layer = extract_text_layer_pypdfium2(source, page_no - 1, limits=limits)
        width_pt = float(layer["width_pt"])
        height_pt = float(layer["height_pt"])
        page_heights[page_no] = height_pt
        plain_text = layer["plain_text"]
        has_images = bool(layer["has_images"])
        text_blocks = list(layer["blocks"])
        garbled = _is_text_garbled(plain_text)

        if not garbled and not has_images:
            mode = "text_layer"
        elif garbled:
            mode = "ocr"
        else:
            mode = "mixed"
        page_modes[page_no] = mode

        page_text_items: list[dict[str, Any]] = []
        if mode in ("text_layer", "mixed"):
            for blk in text_blocks:
                page_text_items.append(
                    {
                        "page": page_no,
                        "bbox": tuple(float(v) for v in blk["bbox"]),
                        "text": blk["text"],
                        "font_size": float(blk.get("font_size", 11.0)),
                        "source": "text_layer",
                        "confidence": 1.0,
                    }
                )

        page_ocr_items: list[dict[str, Any]] = []
        pil_img = None
        try:
            if mode in ("ocr", "mixed"):
                if resolved_engine is None:
                    resolved_engine = _resolve_engine(engine)
                used_engine_name = resolved_engine.name
                pil_img, (width_pt, height_pt) = render_page_image(source, page_no - 1, dpi=dpi, limits=limits)
                detections = resolved_engine.recognize(pil_img, lang=src_lang)
                text_bboxes = [item["bbox"] for item in page_text_items]
                for det in detections:
                    scaled = _scale_ocr_box(det, pil_img.size, (width_pt, height_pt))
                    if not scaled.text.strip():
                        continue
                    if mode == "mixed" and _overlaps_any_text_box(scaled.bbox, text_bboxes):
                        continue
                    box_h = max(scaled.bbox[3] - scaled.bbox[1], 8.0)
                    line_count = max(1, len(scaled.text.splitlines()))
                    est_size = round(max(7.0, min(36.0, (box_h / line_count) * 0.72)), 2)
                    page_ocr_items.append(
                        {
                            "page": page_no,
                            "bbox": scaled.bbox,
                            "text": scaled.text,
                            "font_size": est_size,
                            "source": "ocr",
                            "confidence": scaled.confidence,
                        }
                    )

            if overlay_dir is not None and not dry_run:
                if pil_img is None:
                    pil_img, (width_pt, height_pt) = render_page_image(source, page_no - 1, dpi=dpi, limits=limits)
                png = draw_bbox_overlay(
                    pil_img,
                    (width_pt, height_pt),
                    [item["bbox"] for item in page_text_items],
                    [(item["bbox"], item["confidence"]) for item in page_ocr_items],
                    min_confidence=min_confidence,
                )
                ov_path = unique_path(Path(overlay_dir) / f"page-{page_no:04d}.png")
                write_new_bytes(ov_path, png)
                overlay_files.append(ov_path)
        finally:
            if pil_img is not None:
                pil_img.close()

        combined = page_text_items + page_ocr_items
        combined.sort(key=lambda it: (it["page"], round(it["bbox"][1] / 8.0), it["bbox"][0]))

        page_segs = [
            _build_page_segment(
                item,
                temp_id=f"ocr_p{page_no}_{item_idx}",
                src_lang=src_lang,
                tgt_lang=tgt_lang,
                min_confidence=min_confidence,
                limits=limits,
            )
            for item_idx, item in enumerate(combined, 1)
        ]
        segments.extend(page_segs)

        low_page = sum(1 for it in page_ocr_items if it["confidence"] < min_confidence)
        page_summaries.append(
            PageOcrSummary(
                page=page_no,
                mode=mode,
                text_blocks=len(page_text_items),
                ocr_blocks=len(page_ocr_items),
                low_confidence=low_page,
            )
        )
        if ckpt is not None and not dry_run:
            ckpt.record_unit(
                unit_key,
                page_segs,
                unit_meta={
                    "mode": mode,
                    "text_blocks": len(page_text_items),
                    "ocr_blocks": len(page_ocr_items),
                    "low_confidence": low_page,
                    "engine": used_engine_name,
                    "height_pt": height_pt,
                },
            )

    if sha256_file(source) != digest:
        raise SafetyError(f"source changed during OCR: {source}")

    if segments:
        pdf_blocks = [
            PdfBlock(
                page=int(seg.loc.get("page", 1)),
                block_no=idx,
                bbox=tuple(float(v) for v in seg.loc["bbox"]),  # type: ignore[arg-type]
                text=seg.text,
                font_size=float(seg.style.get("font_size", 11.0)),
                color_rgb=(0.0, 0.0, 0.0),
            )
            for idx, seg in enumerate(segments)
        ]
        classify_roles(pdf_blocks, page_heights)
        for seg, blk in zip(segments, pdf_blocks):
            seg.style["role"] = blk.role

    check_segment_count(len(segments), limits)
    low_confidence_ids: list[str] = []
    for idx, seg in enumerate(segments, 1):
        seg.id = f"ocr{idx:04d}"
        if "low_ocr_confidence" in (seg.style.get("review_flags") or []):
            low_confidence_ids.append(seg.id)

    crop_files: list[Path] = []
    if crop_dir is not None and not dry_run:
        crop_files = export_flagged_crops(
            source,
            segments,
            crop_dir,
            max_side=crop_max_side,
            dpi=dpi,
            limits=limits,
        )

    legal_scanner = LegalContentScanner()
    for seg in segments:
        legal_scanner.feed(seg.text)
    legal_res = legal_scanner.result()
    legal_needed = bool(prot_report.legal_notice_needed or legal_res.needed)
    meta = {
        "format": "pdf",
        "source_path": str(source.resolve()),
        "source_name": source.name,
        "source_size_bytes": source.stat().st_size,
        "source_sha256": digest,
        "source_language": src_lang,
        "ocr_engine": used_engine_name,
        "ocr_dpi": dpi,
        "min_confidence": min_confidence,
        "page_modes": {str(p): m for p, m in page_modes.items()},
        "low_confidence_segments": low_confidence_ids,
        "overlay_files": [str(p) for p in overlay_files],
        "legal_notice_needed": legal_needed,
    }
    if legal_needed:
        meta["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if prot_report.detections:
        meta["protection_detections"] = [d.to_dict() for d in prot_report.detections]
    if tgt_lang is not None:
        meta["target_language"] = tgt_lang
    if crop_dir is not None:
        meta["crop_files"] = [str(p) for p in crop_files]
    return OcrPipelineResult(
        segments=segments,
        meta=meta,
        page_modes=page_modes,
        low_confidence_ids=low_confidence_ids,
        overlay_files=overlay_files,
        page_summaries=page_summaries,
    )


def ocr_to_segments(
    source: Path,
    out_segments: Path,
    *,
    engine: OcrEngine | str | None = None,
    source_lang: str = "auto",
    target_lang: str | None = None,
    dpi: int = 200,
    min_confidence: float = 0.75,
    overlay_dir: Path | None = None,
    dry_run: bool = False,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    crop_dir: Path | None = None,
    crop_max_side: int = 512,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
) -> OcrPipelineResult:
    """Run ``run_ocr`` and write ``segments.jsonl`` + ``segments.meta.json`` exclusively."""
    out_segments = Path(out_segments)
    if not dry_run:
        for candidate in (out_segments, meta_path_for(out_segments)):
            if candidate.exists():
                raise OverwriteRefusedError(f"refusing to overwrite existing file: {candidate}")
    res = run_ocr(
        source,
        engine=engine,
        source_lang=source_lang,
        target_lang=target_lang,
        dpi=dpi,
        min_confidence=min_confidence,
        overlay_dir=overlay_dir,
        dry_run=dry_run,
        checkpoint_path=checkpoint_path,
        resume=resume,
        crop_dir=crop_dir,
        crop_max_side=crop_max_side,
        limits=limits,
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
    )
    if not dry_run:
        _, _, full_meta = stream_write_segments(out_segments, res.segments, res.meta, limits=limits)
        res.meta = full_meta
    return res
