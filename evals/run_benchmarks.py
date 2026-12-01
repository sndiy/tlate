#!/usr/bin/env python3
"""Deterministic synthetic benchmark suite for tlate (Phase P3b Step 3).

Measures baseline (raw all-pending segments, JSONL wire, full glossary & static rules per unit,
no skip/dedup) vs. tlate P3b efficiency strategies (skip_rules, dedup+TM, relevant_only_glossary,
structure_packing+context, compact_wire, stable_prefix) across 7 self-authored synthetic fixtures,
plus a 150 vs 200 vs 300 DPI OCR rasterization comparison on scanned PDF pages.

All fixtures are generated deterministically in a temporary directory (zero third-party content).
Token figures use tlate's deterministic Latin heuristic (~4 chars/token) unless noted otherwise.

Usage:
    python evals/run_benchmarks.py [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import sys
import tempfile
import time
import tracemalloc
import zipfile
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from ooxml_fixtures import write_docx  # noqa: E402

from tlate.formats import handler_for_path  # noqa: E402
from tlate.formats.base import ApplyOptions  # noqa: E402
from tlate.glossary import Glossary, parse_glossary  # noqa: E402
from tlate.images import inspect_embedded_images  # noqa: E402
from tlate.memory import (  # noqa: E402
    PER_SEGMENT_OVERHEAD,
    BatchPlan,
    TranslationMemory,
    estimate_tokens,
    plan_batches,
    render_stable_prefix,
)
from tlate.ocr import OcrBox, OcrEngine, ocr_to_segments  # noqa: E402
from tlate.ocr.render import render_page_image  # noqa: E402
from tlate.pipeline import apply_translations, stream_extract_to  # noqa: E402
from tlate.protect import check_tokens, strip_tokens  # noqa: E402
from tlate.qa import run_qa  # noqa: E402
from tlate.safety import make_result_dir, record_output, sha256_file, verify_result_dir  # noqa: E402
from tlate.segments import Segment, read_segments  # noqa: E402

MAX_BATCH_TOKENS = 1500
DPI_CANDIDATES = (150, 200, 300)


@dataclass
class TokenBreakdown:
    wire_tokens: int
    glossary_tokens: int
    context_tokens: int
    prefix_tokens: int

    @property
    def total(self) -> int:
        return self.wire_tokens + self.glossary_tokens + self.context_tokens + self.prefix_tokens


@dataclass
class BenchmarkFixtureResult:
    fixture_id: str
    fmt: str
    description: str
    segments_total: int
    segments_skipped: int
    segments_unique_pending: int
    segments_duplicate_pending: int
    baseline_tokens: int
    optimized_tokens: int
    token_savings_pct: float
    baseline_unit_count: int
    optimized_unit_count: int
    baseline_breakdown: dict[str, int]
    optimized_breakdown: dict[str, int]
    peak_memory_mb: float
    elapsed_ms: float
    qa_flags: dict[str, int]
    placeholder_integrity: bool
    glossary_consistency: bool
    source_unchanged: bool
    passed: bool
    note: str = ""


@dataclass
class DpiComparisonRow:
    dpi: int
    scanned_pages: int
    image_dimensions: str
    pixels_per_page: int
    render_only_ms: float
    ocr_pipeline_ms: float
    peak_memory_mb: float
    ocr_match_rate: float
    avg_bbox_pt_error: float


@dataclass
class StrategyStepResult:
    step: str
    description: str
    unit_count: int
    wire_tokens: int
    glossary_tokens: int
    context_tokens: int
    prefix_tokens: int
    estimated_tokens: int
    delta_vs_prev_tokens: int
    savings_vs_baseline_pct: float


def _build_benchmark_glossary(path: Path) -> tuple[Path, Glossary]:
    extra_rows = "\n".join(f"| Synthetic Term {i:02d} | Istilah Sintetis {i:02d} |" for i in range(1, 23))
    path.write_text(
        "# Benchmark Glossary\n\n"
        "## Glossary\n"
        "| EN | ID |\n"
        "|---|---|\n"
        "| Interest Curve | Kurva Minat |\n"
        "| Game Loop | Putaran Permainan |\n"
        "| Deployment Pipeline | Alur Penerapan |\n"
        f"{extra_rows}\n\n"
        "## Forbidden translations\n"
        "- Kurva Bunga → Kurva Minat\n"
        "- Lingkaran Game → Putaran Permainan\n"
        "- Pipa Deployment → Alur Penerapan\n\n"
        "## Do not translate\n"
        "- tlate\n"
        "- JSONL\n"
        "- SHA-256\n",
        encoding="utf-8",
    )
    return path, parse_glossary(path)


def _glossary_json_tokens(glossary: Glossary) -> int:
    payload = {
        "pairs": [[s, t] for s, t in glossary.pairs],
        "forbidden": [[b, g] for b, g in glossary.forbidden],
        "excluded": list(glossary.excluded),
    }
    return estimate_tokens(json.dumps(payload, ensure_ascii=False))


def _core_prefix_tokens() -> int:
    prefix = render_stable_prefix(
        source_lang="en",
        target_lang="id",
        style_guide_path="languages/id/style-guide.md",
        glossary=None,
        wire_format="jsonl",
    )
    return estimate_tokens(prefix)


def _pseudo_translate(masked_text: str, glossary: Glossary, *, compact_suffix: bool = False) -> str:
    """Deterministic pseudo-translation keeping protected tokens intact and applying glossary terms."""
    term_map = sorted(glossary.pairs, key=lambda kv: len(kv[0]), reverse=True)
    parts = re.split(r"(⟦/?[PS]\d+⟧)", masked_text)
    out_parts: list[str] = []
    for part in parts:
        if part.startswith("⟦"):
            out_parts.append(part)
            continue
        updated = part
        for src_term, tgt_term in term_map:
            alt = tgt_term.split("/")[0].strip()
            updated = re.sub(
                rf"(?<!\w){re.escape(src_term)}(?!\w)",
                alt,
                updated,
                flags=re.IGNORECASE,
            )
        out_parts.append(updated)
    translated = "".join(out_parts)
    if compact_suffix:
        return translated
    plain_len = len(strip_tokens(translated))
    pad = min(12, max(2, math.ceil(plain_len * 0.15)))
    suffix = (" ãéîôû" * 3)[:pad].strip()
    return f"{translated} {suffix}" if suffix else translated


def _pack_raw_baseline(raw_segments: list[Segment], max_tokens: int = MAX_BATCH_TOKENS) -> tuple[int, int]:
    """Pack raw non-empty segments sequentially without skip_rules, dedup, TM, or structure grouping."""
    pending = [s for s in raw_segments if s.text.strip()]
    if not pending:
        return 0, 0
    batches = 0
    cur_tokens = 0
    wire_tokens = 0
    for seg in pending:
        cost = estimate_tokens(seg.text) + PER_SEGMENT_OVERHEAD
        wire_tokens += cost
        if cur_tokens > 0 and cur_tokens + cost > max_tokens:
            batches += 1
            cur_tokens = 0
        cur_tokens += cost
    if cur_tokens > 0:
        batches += 1
    return batches, wire_tokens


def _png_bytes(w: int, h: int, color: tuple[int, int, int] = (40, 110, 180)) -> bytes:
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _scanned_page_png(lines: list[str], width: int = 1240, height: int = 1754) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), (250, 250, 250))
    draw = ImageDraw.Draw(img)
    draw.rectangle((60, 60, width - 60, height - 60), outline=(50, 50, 50), width=3)
    y = 220
    for ln in lines:
        draw.text((120, y), ln, fill=(15, 15, 15))
        y += 280
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------- synthetic fixture builders


def _build_large_md_1500(path: Path) -> Path:
    parts: list[str] = ["# Synthetic Large Markdown Benchmark\n\n"]
    for sec in range(1, 51):
        parts.append(f"## Section {sec}: Deployment Pipeline for {{service_name}}\n\n")
        for p in range(1, 31):
            parts.append(
                f"Paragraph {sec}.{p}: Configure {{service_name}} with Interest Curve monitoring "
                f"and verify https://example.com/docs/section-{sec} before release.\n\n"
            )
    path.write_text("".join(parts), encoding="utf-8")
    return path


def _build_large_docx_400(path: Path) -> Path:
    paragraphs = []
    tables = []
    for i in range(1, 401):
        if i % 40 == 1:
            paragraphs.append((f"Section {(i // 40) + 1}: Game Loop Guide", "Heading1"))
        else:
            paragraphs.append(
                f"Paragraph {i}: Verify {{env}} configuration and Interest Curve metrics in SHA-256 logs."
            )
        if i % 50 == 0:
            tables.append([[f"Row {r + 1} Col {c + 1} for stage {i}" for c in range(3)] for r in range(3)])
    return write_docx(
        path,
        paragraphs=paragraphs,
        tables=tables,
        images=[(_png_bytes(16, 16), ""), (_png_bytes(240, 140), "System deployment diagram for Game Loop")],
    )


def _build_large_epub_10ch(path: Path) -> Path:
    manifest_items = [
        '<item id="img1" href="images/diagram.png" media-type="image/png"/>',
        '<item id="icon1" href="images/icon.png" media-type="image/png"/>',
    ]
    spine_items: list[str] = []
    chapters: dict[str, str] = {}

    for ch in range(1, 11):
        cid = f"c{ch:02d}"
        href = f"ch{ch:02d}.xhtml"
        manifest_items.append(f'<item id="{cid}" href="{href}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="{cid}"/>')
        paras = "\n".join(
            f"<p>Chapter {ch} paragraph {p}: Follow the Deployment Pipeline for {{reader}} at "
            f"https://example.com/ch/{ch}.</p>"
            for p in range(1, 26)
        )
        chapters[f"OEBPS/{href}"] = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
            f"<head><title>Chapter {ch}</title></head>"
            f"<body><h1>Chapter {ch}: Overview</h1>"
            f'<img src="images/icon.png" width="16" height="16" alt=""/>'
            f'<img src="images/diagram.png" width="240" height="140" alt="Chapter {ch} architecture diagram"/>'
            f"{paras}<code>keep_code_ch{ch}()</code></body></html>"
        )

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Large Synthetic Book</dc:title><dc:language>en</dc:language></metadata>"
            f"<manifest>{''.join(manifest_items)}</manifest>"
            f"<spine>{''.join(spine_items)}</spine></package>",
        )
        z.writestr("OEBPS/images/diagram.png", _png_bytes(240, 140))
        z.writestr("OEBPS/images/icon.png", _png_bytes(16, 16))
        for k, v in chapters.items():
            z.writestr(k, v)
    return path


def _build_large_pdf_35p(path: Path) -> tuple[Path, list[list[tuple[tuple[float, float, float, float], str, float]]]]:
    """Build 35-page PDF: 30 text pages + 5 scanned raster pages with known ground-truth boxes (PDF pt)."""
    import pymupdf

    doc = pymupdf.open()
    for pno in range(1, 31):
        page = doc.new_page(width=595, height=842)
        page.insert_text((55, 72), f"Section {pno}: Deployment Pipeline Guide", fontsize=14)
        page.insert_textbox(
            pymupdf.Rect(55, 105, 540, 210),
            f"Page {pno} explains how Interest Curve checks protect {{service_name}} across production clusters.",
            fontsize=11,
        )
        page.insert_textbox(
            pymupdf.Rect(55, 225, 540, 320),
            f"Review configuration record {pno} and verify https://example.com/p/{pno} before release.",
            fontsize=11,
        )

    scanned_ground_truth: list[list[tuple[tuple[float, float, float, float], str, float]]] = []
    for idx in range(1, 6):
        page = doc.new_page(width=595, height=842)
        t1 = f"Scanned summary page {idx} for Game Loop release"
        t2 = f"Inspect {idx + 2} deployment artifacts carefully before signoff."
        png = _scanned_page_png([t1, t2], width=1240, height=1754)
        page.insert_image(pymupdf.Rect(0, 0, 595, 842), stream=png)
        # Ground-truth boxes in top-left PDF points (A4 595x842)
        conf2 = 0.66 if idx == 5 else 0.91
        scanned_ground_truth.append(
            [
                ((57.6, 100.0, 505.8, 130.0), t1, 0.94),
                ((57.6, 230.0, 505.8, 260.0), t2, conf2),
            ]
        )

    doc.save(path)
    doc.close()
    return path, scanned_ground_truth


class _BenchOcrEngine(OcrEngine):
    """Deterministic OCR engine mapping scanned pages sequentially to ground-truth pixel boxes."""

    name = "bench_ocr"

    def __init__(self, expected_pages: list[list[tuple[tuple[float, float, float, float], str, float]]]):
        self._expected_pages = expected_pages
        self._call_idx = 0

    def is_available(self) -> bool:
        return True

    def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
        page_spec = self._expected_pages[self._call_idx % len(self._expected_pages)]
        self._call_idx += 1
        w, h = image.size
        sx = w / 595.0
        sy = h / 842.0
        boxes: list[OcrBox] = []
        for (x0, y0, x1, y1), txt, conf in page_spec:
            boxes.append(OcrBox((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)), txt, conf))
        return boxes


def _build_large_srt_2500(path: Path) -> Path:
    blocks: list[str] = []
    for i in range(1, 2501):
        start_s = (i - 1) * 4
        end_s = start_s + 3
        sh, rem = divmod(start_s, 3600)
        sm, ss = divmod(rem, 60)
        eh, erem = divmod(end_s, 3600)
        em, es = divmod(erem, 60)
        if i % 10 == 0:
            line = "Please wait."
        elif i % 15 == 0:
            line = f"00:{sm:02d}:{ss:02d}"
        else:
            line = f"Cue {i}: Check item {i}."
        blocks.append(f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},500\n{line}\n")
    path.write_text("\n".join(blocks), encoding="utf-8")
    return path


def _build_large_json_3000(path: Path) -> Path:
    data: dict[str, dict[str, str]] = {"ui": {}, "errors": {}, "meta": {}}
    dup_pool = ["Save changes", "Cancel operation", "Loading data...", "Confirm action", "Close dialog"]
    for i in range(1, 3001):
        mod = i % 10
        if mod == 0:
            data["meta"][f"url_{i}"] = f"https://example.com/api/v1/{i}"
        elif mod == 1:
            data["meta"][f"code_{i}"] = f"service_handler_{i}"
        elif mod == 2:
            data["meta"][f"num_{i}"] = str(100 + i)
        elif mod in (3, 4):
            data["ui"][f"common_{i}"] = dup_pool[i % len(dup_pool)]
        elif i % 25 == 0:
            data["errors"][f"err_{i}"] = (
                f"Error {i}: Deployment Pipeline failed for {{{{user}}}} with {{count}} alerts."
            )
        else:
            data["ui"][f"label_{i}"] = f"Open panel {i} for {{count}} items."
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _build_repetitive_boilerplate_600(path: Path) -> Path:
    lines: list[str] = []
    boilerplate = [
        "Verify the Deployment Pipeline before releasing {app_name} to production.",
        "Review the Interest Curve metrics after running the staging verification suite.",
        "Ensure every Game Loop checkpoint is saved before applying updates.",
        "Confirm SHA-256 integrity checks pass for all generated output artifacts.",
        "Never overwrite source documents or existing translation output directories.",
        "Contact the platform engineering team if any automated QA error appears.",
    ]
    for i in range(1, 601):
        mod = i % 10
        if mod == 0:
            lines.append("2026-11-29\n\n")
        elif mod == 1:
            lines.append("https://example.com/status\n\n")
        elif mod == 2:
            lines.append(f"worker_node_{i}\n\n")
        elif mod == 3:
            lines.append(f"{1000 + i}\n\n")
        elif mod in (4, 5, 6, 7):
            lines.append(boilerplate[i % len(boilerplate)] + "\n\n")
        else:
            lines.append(
                f"Module {i}: Check Interest Curve and Deployment Pipeline for {{env}} ({i} items).\n\n"
            )
    path.write_text("".join(lines), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- runners


def _run_dpi_comparison(
    pdf_path: Path,
    ground_truth: list[list[tuple[tuple[float, float, float, float], str, float]]],
    td: Path,
) -> list[DpiComparisonRow]:
    rows: list[DpiComparisonRow] = []
    expected_texts = [txt for page_items in ground_truth for _, txt, _ in page_items]
    expected_boxes = [bbox for page_items in ground_truth for bbox, _, _ in page_items]

    # Warm up lazy imports (pypdfium2 / Pillow) before timing 150 vs 200 vs 300 DPI.
    warm_img, _ = render_page_image(pdf_path, 30, dpi=150)
    warm_img.close()

    for dpi in DPI_CANDIDATES:
        # 1. Measure isolated rasterization time & dimensions across the 5 scanned pages
        t_ren0 = time.perf_counter()
        dims = ""
        px_per_page = 0
        for page_idx in range(30, 35):
            img, _ = render_page_image(pdf_path, page_idx, dpi=dpi)
            dims = f"{img.width}x{img.height}"
            px_per_page = img.width * img.height
            img.close()
        render_only_ms = round((time.perf_counter() - t_ren0) * 1000.0, 2)

        # 2. Measure full OCR pipeline + peak memory via tracemalloc
        seg_out = td / f"dpi_{dpi}.segments.jsonl"
        eng = _BenchOcrEngine(ground_truth)
        tracemalloc.start()
        t_ocr0 = time.perf_counter()
        res = ocr_to_segments(
            pdf_path,
            seg_out,
            engine=eng,
            source_lang="en",
            target_lang="id",
            dpi=dpi,
            min_confidence=0.75,
        )
        ocr_pipeline_ms = round((time.perf_counter() - t_ocr0) * 1000.0, 2)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        ocr_segs = [s for s in res.segments if s.style.get("ocr_source") == "ocr"]
        matched = sum(1 for seg, exp in zip(ocr_segs, expected_texts) if seg.text == exp)
        match_rate = round((matched / max(len(expected_texts), 1)) * 100.0, 2)

        errors_pt: list[float] = []
        for seg, exp_box in zip(ocr_segs, expected_boxes):
            got = seg.loc.get("bbox") or [0.0, 0.0, 0.0, 0.0]
            errors_pt.append(sum(abs(float(g) - float(e)) for g, e in zip(got, exp_box)) / 4.0)
        avg_err = round(sum(errors_pt) / max(len(errors_pt), 1), 4)

        rows.append(
            DpiComparisonRow(
                dpi=dpi,
                scanned_pages=5,
                image_dimensions=dims,
                pixels_per_page=px_per_page,
                render_only_ms=render_only_ms,
                ocr_pipeline_ms=ocr_pipeline_ms,
                peak_memory_mb=round(peak_bytes / (1024 * 1024), 2),
                ocr_match_rate=match_rate,
                avg_bbox_pt_error=avg_err,
            )
        )
    return rows


def _run_fixture_benchmark(
    fixture_id: str,
    fmt: str,
    description: str,
    src: Path,
    glossary_path: Path,
    glossary: Glossary,
    td: Path,
    *,
    is_ocr_pdf: bool = False,
    ocr_ground_truth: list[list[tuple[tuple[float, float, float, float], str, float]]] | None = None,
) -> tuple[BenchmarkFixtureResult, list[Segment], list[Segment]]:
    """Run baseline estimation + optimized streaming/batch/apply/QA pipeline on one fixture."""
    full_gl_tokens = _glossary_json_tokens(glossary)
    core_prefix_toks = _core_prefix_tokens()
    before_hash = sha256_file(src)

    # Raw segments (without skip_rules) for baseline comparison
    if is_ocr_pdf:
        assert ocr_ground_truth is not None
        raw_ocr_res = ocr_to_segments(
            src,
            td / f"{fixture_id}_raw.jsonl",
            engine=_BenchOcrEngine(ocr_ground_truth),
            source_lang="en",
            target_lang="id",
            dpi=200,
        )
        raw_segs = [
            Segment(
                id=s.id,
                type=s.type,
                text=s.text,
                style=dict(s.style),
                loc=dict(s.loc),
                protect=dict(s.protect),
                status="pending" if s.text.strip() else "skip",
            )
            for s in raw_ocr_res.segments
        ]
    else:
        handler = handler_for_path(src)
        raw_segs = [
            Segment(
                id=s.id,
                type=s.type,
                text=s.text,
                style=dict(s.style),
                loc=dict(s.loc),
                protect=dict(s.protect),
                status="pending" if s.text.strip() else "skip",
            )
            for s in handler.iter_extract(src)
        ]

    base_units, base_wire = _pack_raw_baseline(raw_segs, max_tokens=MAX_BATCH_TOKENS)
    base_bd = TokenBreakdown(
        wire_tokens=base_wire,
        glossary_tokens=base_units * full_gl_tokens,
        context_tokens=0,
        prefix_tokens=base_units * core_prefix_toks,
    )

    # Optimized pipeline run with real tracemalloc measurement
    res_dir = make_result_dir(src, td / f"res_{fixture_id}", source_lang="en", target_lang="id")
    seg_path = res_dir / "work" / "segments.jsonl"
    tr_dir = res_dir / "work" / "translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    tag = "ID"
    out_path = res_dir / "output" / f"{src.stem}_{tag}{src.suffix}"

    t0 = time.perf_counter()
    tracemalloc.start()
    if is_ocr_pdf:
        assert ocr_ground_truth is not None
        ocr_res = ocr_to_segments(
            src,
            seg_path,
            engine=_BenchOcrEngine(ocr_ground_truth),
            source_lang="en",
            target_lang="id",
            dpi=200,
            min_confidence=0.75,
            checkpoint_path=res_dir / "work" / "ocr-checkpoint.jsonl",
            crop_dir=res_dir / "reports" / "ocr-crops",
        )
        segs = ocr_res.segments
    else:
        segs, _ = stream_extract_to(
            src,
            seg_path,
            source_lang="en",
            target_lang="id",
            checkpoint_path=res_dir / "work" / "extract-checkpoint.jsonl",
        )
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    tm = TranslationMemory(res_dir / "work" / "tm.jsonl")
    opt_plan: BatchPlan = plan_batches(
        segs,
        done={},
        tm=tm,
        max_tokens=MAX_BATCH_TOKENS,
        output_ratio=1.25,
        structure_aware=True,
        context_segments=1,
        glossary=glossary,
        wire_format="compact",
    )
    opt_bd = TokenBreakdown(
        wire_tokens=opt_plan.input_tokens,
        glossary_tokens=opt_plan.glossary_tokens,
        context_tokens=opt_plan.context_tokens,
        prefix_tokens=core_prefix_toks,
    )

    compact_suffix = fmt == "srt"
    tr_map: dict[str, str] = {}
    tr_lines: list[str] = []
    token_ok = True
    for batch in opt_plan.batches:
        for seg in batch:
            tr_text = _pseudo_translate(seg.text, glossary, compact_suffix=compact_suffix)
            if check_tokens(seg.text, tr_text):
                token_ok = False
            tr_map[seg.id] = tr_text
            tr_lines.append(json.dumps({"i": seg.id, "t": tr_text}, ensure_ascii=False))
    (tr_dir / "batch-all.jsonl").write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

    apply_res = apply_translations(
        src,
        seg_path,
        tr_map,
        out_path,
        options=ApplyOptions(set_lang=True, lang="id", source_lang="en"),
        tm=tm,
    )
    record_output(res_dir, out_path, {"kind": "apply"})
    verify_ok, _ = verify_result_dir(res_dir)
    qa = run_qa(
        src,
        out_path,
        glossary=glossary_path,
        source_lang="en",
        target_lang="id",
        segments_path=seg_path,
        translations_path=tr_dir,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    after_hash = sha256_file(src)

    gloss_errors = sum(1 for e in qa.errors if "Forbidden translation" in e)
    gloss_missing = sum(1 for w in qa.warnings if "not found in target" in w)
    dup_inconsistent = sum(1 for w in qa.warnings if "Inconsistent duplicate translations" in w)
    glossary_ok = gloss_errors == 0 and gloss_missing == 0 and dup_inconsistent == 0
    placeholder_ok = (
        token_ok
        and not apply_res.problems
        and not any("Placeholders/tags differ" in e or "URLs missing/changed" in e for e in qa.errors)
    )
    src_ok = (before_hash == after_hash) and verify_ok

    savings_pct = round((1.0 - (opt_bd.total / max(base_bd.total, 1))) * 100.0, 2)
    skipped_cnt = sum(1 for s in segs if s.status != "pending")
    unique_cnt = sum(len(b) for b in opt_plan.batches)
    passed = src_ok and len(qa.errors) == 0 and placeholder_ok and glossary_ok

    extra_note = ""
    if fmt == "docx":
        img_info = inspect_embedded_images(src, "docx")
        extra_note = f"images={img_info['count']} (decorative_skipped={img_info['decorative_skipped']})"
    elif fmt == "epub":
        img_info = inspect_embedded_images(src, "epub")
        extra_note = f"images={img_info['count']} (decorative_skipped={img_info['decorative_skipped']})"
    elif is_ocr_pdf:
        crops_cnt = len(ocr_res.meta.get("crop_files", []))
        ovf_cnt = len(apply_res.report.flags)
        extra_note = f"ocr_crops={crops_cnt}, overflow_flags={ovf_cnt}"

    result = BenchmarkFixtureResult(
        fixture_id=fixture_id,
        fmt=fmt,
        description=description,
        segments_total=len(segs),
        segments_skipped=skipped_cnt,
        segments_unique_pending=unique_cnt,
        segments_duplicate_pending=opt_plan.duplicates,
        baseline_tokens=base_bd.total,
        optimized_tokens=opt_bd.total,
        token_savings_pct=savings_pct,
        baseline_unit_count=base_units,
        optimized_unit_count=len(opt_plan.batches),
        baseline_breakdown={
            "wire": base_bd.wire_tokens,
            "glossary": base_bd.glossary_tokens,
            "context": base_bd.context_tokens,
            "prefix": base_bd.prefix_tokens,
        },
        optimized_breakdown={
            "wire": opt_bd.wire_tokens,
            "glossary": opt_bd.glossary_tokens,
            "context": opt_bd.context_tokens,
            "prefix": opt_bd.prefix_tokens,
        },
        peak_memory_mb=round(peak_bytes / (1024 * 1024), 2),
        elapsed_ms=elapsed_ms,
        qa_flags={
            "errors": len(qa.errors),
            "warnings": len(qa.warnings),
            "overflow_flags": len(apply_res.report.flags),
        },
        placeholder_integrity=placeholder_ok,
        glossary_consistency=glossary_ok,
        source_unchanged=src_ok,
        passed=passed,
        note=extra_note,
    )
    return result, raw_segs, read_segments(seg_path)


def _compute_strategy_ablation(
    per_fixture_segs: list[tuple[list[Segment], list[Segment]]],
    glossary: Glossary,
) -> list[StrategyStepResult]:
    """Compute exact cumulative token totals across the 7-fixture suite for each strategy."""
    full_gl_tokens = _glossary_json_tokens(glossary)
    core_prefix_toks = _core_prefix_tokens()
    doc_count = len(per_fixture_segs)

    def _agg_raw_no_dedup() -> tuple[int, int, int, int, int]:
        units = wire = 0
        for raw_segs, _ in per_fixture_segs:
            u, w = _pack_raw_baseline(raw_segs, max_tokens=MAX_BATCH_TOKENS)
            units += u
            wire += w
        return units, wire, units * full_gl_tokens, 0, units * core_prefix_toks

    def _agg_raw_with_skip_no_dedup() -> tuple[int, int, int, int, int]:
        units = wire = 0
        for _, opt_segs in per_fixture_segs:
            pending_only = [s for s in opt_segs if s.status == "pending"]
            u, w = _pack_raw_baseline(pending_only, max_tokens=MAX_BATCH_TOKENS)
            units += u
            wire += w
        return units, wire, units * full_gl_tokens, 0, units * core_prefix_toks

    def _agg_plan(
        *,
        relevant_glossary: bool,
        structure_aware: bool,
        context_segments: int,
        wire_format: str,
        stable_prefix_once: bool,
    ) -> tuple[int, int, int, int, int]:
        units = wire = gl_tok = ctx_tok = 0
        for _, opt_segs in per_fixture_segs:
            plan = plan_batches(
                opt_segs,
                done={},
                tm=None,
                max_tokens=MAX_BATCH_TOKENS,
                structure_aware=structure_aware,
                context_segments=context_segments,
                glossary=glossary if relevant_glossary else None,
                wire_format=wire_format,
            )
            b_cnt = len(plan.batches)
            units += b_cnt
            wire += plan.input_tokens
            gl_tok += plan.glossary_tokens if relevant_glossary else b_cnt * full_gl_tokens
            ctx_tok += plan.context_tokens
        pref_tok = (doc_count * core_prefix_toks) if stable_prefix_once else (units * core_prefix_toks)
        return units, wire, gl_tok, ctx_tok, pref_tok

    configs = [
        ("baseline", "Raw pending, jsonl wire, full glossary & rules per batch, no skip/dedup", _agg_raw_no_dedup()),
        ("+skip_rules", "Conservative skip rules (URLs, numbers, dates, code IDs)", _agg_raw_with_skip_no_dedup()),
        (
            "+dedup+TM",
            "Intra-doc exact deduplication (+ TM lookup)",
            _agg_plan(
                relevant_glossary=False,
                structure_aware=False,
                context_segments=0,
                wire_format="jsonl",
                stable_prefix_once=False,
            ),
        ),
        (
            "+relevant_only_glossary",
            "Per-batch matched glossary injection instead of full glossary",
            _agg_plan(
                relevant_glossary=True,
                structure_aware=False,
                context_segments=0,
                wire_format="jsonl",
                stable_prefix_once=False,
            ),
        ),
        (
            "+structure_packing+context",
            "Heading/table grouping + bounded context_segments=1",
            _agg_plan(
                relevant_glossary=True,
                structure_aware=True,
                context_segments=1,
                wire_format="jsonl",
                stable_prefix_once=False,
            ),
        ),
        (
            "+compact_wire",
            'Compact JSONL wire {"i","t"} (6 vs 12 overhead tokens/seg)',
            _agg_plan(
                relevant_glossary=True,
                structure_aware=True,
                context_segments=1,
                wire_format="compact",
                stable_prefix_once=False,
            ),
        ),
        (
            "+stable_prefix",
            "Static instructions loaded once per document via stable-prefix.md",
            _agg_plan(
                relevant_glossary=True,
                structure_aware=True,
                context_segments=1,
                wire_format="compact",
                stable_prefix_once=True,
            ),
        ),
    ]

    steps: list[StrategyStepResult] = []
    baseline_total = sum(configs[0][2][1:])
    prev_total = baseline_total
    for step_name, desc, (u, w, g, c, p) in configs:
        tot = w + g + c + p
        delta = tot - prev_total
        pct = round((1.0 - (tot / max(baseline_total, 1))) * 100.0, 2)
        steps.append(
            StrategyStepResult(
                step=step_name,
                description=desc,
                unit_count=u,
                wire_tokens=w,
                glossary_tokens=g,
                context_tokens=c,
                prefix_tokens=p,
                estimated_tokens=tot,
                delta_vs_prev_tokens=delta,
                savings_vs_baseline_pct=pct,
            )
        )
        prev_total = tot
    return steps


def run_all() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        gl_path, glossary = _build_benchmark_glossary(td / "glossary.md")

        md_path = _build_large_md_1500(td / "large_md_1500.md")
        docx_path = _build_large_docx_400(td / "large_docx_400.docx")
        epub_path = _build_large_epub_10ch(td / "large_epub_10ch.epub")
        pdf_path, pdf_gt = _build_large_pdf_35p(td / "large_pdf_35p.pdf")
        srt_path = _build_large_srt_2500(td / "large_srt_2500.srt")
        json_path = _build_large_json_3000(td / "large_json_3000.json")
        rep_path = _build_repetitive_boilerplate_600(td / "repetitive_boilerplate_600.md")

        dpi_rows = _run_dpi_comparison(pdf_path, pdf_gt, td)

        specs = [
            ("large_md_1500", "markdown", "1,500+ paragraphs + 50 headings + placeholders/URLs", md_path, False, None),
            ("large_docx_400", "docx", "~400 paragraphs + 8 tables + 2 PNGs + alt-text", docx_path, False, None),
            ("large_epub_10ch", "epub", "10 XHTML chapters + embedded images + alt-text", epub_path, False, None),
            (
                "large_pdf_35p",
                "pdf-ocr",
                "30 text pages + 5 scanned pages (200 DPI hybrid OCR)",
                pdf_path,
                True,
                pdf_gt,
            ),
            ("large_srt_2500", "srt", "2,500 subtitle cues", srt_path, False, None),
            (
                "large_json_3000",
                "json",
                "3,000 i18n keys (UI strings, duplicates, codes, URLs)",
                json_path,
                False,
                None,
            ),
            (
                "repetitive_boilerplate_600",
                "markdown",
                "600 segments (boilerplate + skips + glossary)",
                rep_path,
                False,
                None,
            ),
        ]

        fixture_results: list[BenchmarkFixtureResult] = []
        per_fixture_segs: list[tuple[list[Segment], list[Segment]]] = []
        for fid, fmt, desc, src, is_ocr, gt in specs:
            res, raw_s, opt_s = _run_fixture_benchmark(
                fid,
                fmt,
                desc,
                src,
                gl_path,
                glossary,
                td,
                is_ocr_pdf=is_ocr,
                ocr_ground_truth=gt,
            )
            fixture_results.append(res)
            per_fixture_segs.append((raw_s, opt_s))

        ablation = _compute_strategy_ablation(per_fixture_segs, glossary)

    total_ms = round(sum(r.elapsed_ms for r in fixture_results), 2)
    passed = sum(1 for r in fixture_results if r.passed)
    return {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "max_batch_tokens": MAX_BATCH_TOKENS,
        },
        "summary": {
            "total_fixtures": len(fixture_results),
            "passed_fixtures": passed,
            "total_elapsed_ms": total_ms,
            "all_placeholder_integrity": all(r.placeholder_integrity for r in fixture_results),
            "all_glossary_consistency": all(r.glossary_consistency for r in fixture_results),
            "all_sources_unchanged": all(r.source_unchanged for r in fixture_results),
        },
        "fixtures": [asdict(r) for r in fixture_results],
        "strategy_ablation": [asdict(s) for s in ablation],
        "dpi_comparison": [asdict(d) for d in dpi_rows],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", help="write full machine-readable benchmark results to this path")
    args = ap.parse_args(argv)
    report = run_all()
    s = report["summary"]
    print(
        f"Benchmarks: {s['passed_fixtures']}/{s['total_fixtures']} passed in {s['total_elapsed_ms']} ms "
        f"(Python {report['environment']['platform']}, {report['environment']['python']})"
    )
    print(
        f"{'Fixture':<28} {'Seg':>5} {'Skip':>5} {'Dup':>5} {'BaseTok':>8} {'OptTok':>7} "
        f"{'Save%':>6} {'Bat':>4} {'PeakMB':>7} {'ms':>8} {'QA(E/W/O)':<9} {'PH':<3} {'GL':<3} Status"
    )
    for f in report["fixtures"]:
        st = "PASS" if f["passed"] else "FAIL"
        qf = f["qa_flags"]
        qa_str = f"{qf['errors']}/{qf['warnings']}/{qf['overflow_flags']}"
        ph_str = "OK" if f["placeholder_integrity"] else "NO"
        gl_str = "OK" if f["glossary_consistency"] else "NO"
        print(
            f"{f['fixture_id']:<28} {f['segments_total']:>5} {f['segments_skipped']:>5} "
            f"{f['segments_duplicate_pending']:>5} {f['baseline_tokens']:>8} {f['optimized_tokens']:>7} "
            f"{f['token_savings_pct']:>5.1f}% {f['optimized_unit_count']:>4} {f['peak_memory_mb']:>7.2f} "
            f"{f['elapsed_ms']:>8.1f} {qa_str:<9} {ph_str:<3} {gl_str:<3} {st}"
        )

    print("\nStrategy Ablation (7-Fixture Cumulative Suite):")
    print(f"{'Step':<28} {'Units':>6} {'Wire':>8} {'Gloss':>8} {'Ctx':>7} {'Pref':>7} {'Total':>9} {'Save%':>7}")
    for st in report["strategy_ablation"]:
        print(
            f"{st['step']:<28} {st['unit_count']:>6} {st['wire_tokens']:>8} {st['glossary_tokens']:>8} "
            f"{st['context_tokens']:>7} {st['prefix_tokens']:>7} {st['estimated_tokens']:>9} "
            f"{st['savings_vs_baseline_pct']:>6.2f}%"
        )

    print("\nDPI Comparison (5 Scanned Pages in large_pdf_35p, Deterministic Test OcrEngine):")
    print(
        f"{'DPI':>5} {'Dims':<12} {'Pixels/Pg':>10} {'RenderMs':>9} "
        f"{'OcrPipeMs':>10} {'PeakMB':>7} {'Match%':>7} {'BboxErrPt':>9}"
    )
    for d in report["dpi_comparison"]:
        print(
            f"{d['dpi']:>5} {d['image_dimensions']:<12} {d['pixels_per_page']:>10} {d['render_only_ms']:>9.2f} "
            f"{d['ocr_pipeline_ms']:>10.2f} {d['peak_memory_mb']:>7.2f} {d['ocr_match_rate']:>6.1f}% "
            f"{d['avg_bbox_pt_error']:>9.4f}"
        )

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if s["passed_fixtures"] == s["total_fixtures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
