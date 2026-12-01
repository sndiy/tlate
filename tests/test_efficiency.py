"""Tests for Phase P3b Step 2: resume, batching, context, TM/dedup, glossary, wire format, budget, pilot, images, QA."""

from __future__ import annotations

import csv
import hashlib
import json
import tracemalloc
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from helpers import cli
from ooxml_fixtures import write_docx, write_pptx
from PIL import Image

from tlate.cli import main as cli_main
from tlate.errors import ExitCode
from tlate.glossary import Glossary
from tlate.memory import (
    TranslationMemory,
    build_cost_preview,
    plan_batches,
    render_stable_prefix,
    select_pilot_segments,
)
from tlate.ocr import OcrBox, OcrEngine
from tlate.ocr.engines import _OCR_ENGINES
from tlate.pipeline import extract_to
from tlate.qa import REVIEW_CSV_COLUMNS, check_duplicate_consistency, generate_review_csv, run_qa
from tlate.segments import Segment, read_segments
from tlate.skip_rules import classify_skip_reason


def _png_bytes(w: int, h: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), (60, 130, 200)).save(buf, format="PNG")
    return buf.getvalue()


def test_interrupted_extract_ocr_and_batch_resume(tmp_path, monkeypatch):
    # 1. Interrupted extract --resume on >500 segment Markdown (chunk:0 and chunk:1) without duplicating IDs
    src_md = tmp_path / "many.md"
    src_md.write_text(
        "".join(f"Paragraph {i}: Resume test sentence.\n\n" for i in range(620)),
        encoding="utf-8",
    )
    r_init = cli("init", src_md, "--to", "id", "--out-root", tmp_path / "out")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())

    # First extract into a temporary path to build a real checkpoint, then simulate partial checkpoint in res_dir
    tmp_segs = tmp_path / "full.jsonl"
    tmp_ckpt = tmp_path / "full.extract-checkpoint.jsonl"
    r_full = cli("extract", src_md, "--out", tmp_segs, "--to", "id")
    assert r_full.returncode == 0, r_full.stderr
    ckpt_lines = tmp_ckpt.read_text(encoding="utf-8").splitlines()
    assert len(ckpt_lines) >= 3  # header + chunk:0 + chunk:1

    # Write truncated checkpoint (header + chunk:0 only) into res_dir/work/extract-checkpoint.jsonl
    res_ckpt = res_dir / "work" / "extract-checkpoint.jsonl"
    res_ckpt.write_text("\n".join(ckpt_lines[:2]) + "\n", encoding="utf-8")

    r_res = cli("extract", src_md, "--result", res_dir, "--resume")
    assert r_res.returncode == 0, r_res.stderr
    res_summary = json.loads(r_res.stdout)
    assert res_summary["segments"] == 620
    loaded = read_segments(res_dir / "work" / "segments.jsonl")
    assert len(loaded) == 620
    assert len({s.id for s in loaded}) == 620

    # Existing segments.jsonl must never be overwritten even with --resume
    r_overwrite = cli("extract", src_md, "--result", res_dir, "--resume")
    assert r_overwrite.returncode == ExitCode.SAFETY

    # 2. Interrupted OCR --resume only runs OCR on uncheckpointed pages and preserves existing files
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "scan_resume.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=595, height=842)
        page.insert_image(pymupdf.Rect(50, 80, 545, 240), stream=_png_bytes(600, 200))
    doc.save(pdf_path)
    doc.close()

    class _CountingOcr(OcrEngine):
        name = "counting_eff"

        def __init__(self, tracker: list[int]):
            self._tracker = tracker

        def is_available(self) -> bool:
            return True

        def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
            self._tracker.append(1)
            w, h = image.size
            return [OcrBox((w * 0.1, h * 0.1, w * 0.8, h * 0.2), "Scanned text block", 0.90)]

    r_ocr_init = cli("init", pdf_path, "--to", "id", "--out-root", tmp_path / "ocr_out")
    ocr_res = Path(r_ocr_init.stdout.strip())
    calls1: list[int] = []
    monkeypatch.setitem(_OCR_ENGINES, "counting_eff", lambda: _CountingOcr(calls1))
    monkeypatch.setenv("TLATE_OCR_ENGINE", "counting_eff")

    # Seed partial OCR checkpoint with page 1 already completed
    seed_out = tmp_path / "seed_ocr.jsonl"
    assert cli_main(["ocr", str(pdf_path), "--out", str(seed_out), "--to", "id"]) == 0
    assert len(calls1) == 2
    seed_ckpt = tmp_path / "seed_ocr.ocr-checkpoint.jsonl"
    seed_lines = seed_ckpt.read_text(encoding="utf-8").splitlines()
    (ocr_res / "work" / "ocr-checkpoint.jsonl").write_text("\n".join(seed_lines[:2]) + "\n", encoding="utf-8")

    calls2: list[int] = []
    monkeypatch.setitem(_OCR_ENGINES, "counting_eff", lambda: _CountingOcr(calls2))
    assert cli_main(["ocr", str(pdf_path), "--result", str(ocr_res), "--resume"]) == 0
    assert len(calls2) == 1  # only page 2 ran OCR!
    ocr_segs = read_segments(ocr_res / "work" / "segments.jsonl")
    assert len(ocr_segs) == 2 and len({s.id for s in ocr_segs}) == 2

    # 3. Interrupted batch resume excludes already translated segments and creates new run-* dir
    small_md = tmp_path / "batch_res.md"
    small_md.write_text("First block here.\n\nSecond block here.\n\nThird block here.\n", encoding="utf-8")
    seg_file = tmp_path / "bsegs.jsonl"
    extract_to(small_md, seg_file, target_lang="id")
    r_b1 = cli("batch", seg_file, "--max-tokens", "25")
    assert r_b1.returncode == 0, r_b1.stderr
    p1 = json.loads(r_b1.stdout)
    idx1 = json.loads((Path(p1["batch_dir"]) / "index.json").read_text(encoding="utf-8"))
    first_batch = idx1["files"][0]
    tr_file = Path(first_batch["translations_file"])
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    b1_lines = (Path(p1["batch_dir"]) / first_batch["file"]).read_text(encoding="utf-8").splitlines()
    tr_file.write_text(
        "\n".join(json.dumps({"id": json.loads(x)["id"], "text": "Terjemahan blok"}) for x in b1_lines) + "\n",
        encoding="utf-8",
    )
    r_b2 = cli("batch", seg_file, "--max-tokens", "25")
    assert r_b2.returncode == 0, r_b2.stderr
    p2 = json.loads(r_b2.stdout)
    assert p2["already_translated"] == len(b1_lines)
    assert p2["segments_in_batches"] == p1["segments_in_batches"] - len(b1_lines)
    assert Path(p2["batch_dir"]) != Path(p1["batch_dir"])
    assert (Path(p1["batch_dir"]) / "index.json").is_file()


def test_structure_aware_batch_heading_table_and_oversized_single_segment():
    segs = [
        Segment(id="s1", type="paragraph", text="Intro text " * 6),  # ~17 + 12 = 29 tok
        Segment(id="h1", type="heading", text="Section One"),  # 3 + 12 = 15 tok
        Segment(id="p1", type="paragraph", text="Following body text."),  # 5 + 12 = 17 tok (h1+p1 = 32 tok)
        Segment(id="tc1", type="table_cell", text="Col A", loc={"table": 1}),  # 2 + 12 = 14
        Segment(id="tc2", type="table_cell", text="Col B", loc={"table": 1}),  # 2 + 12 = 14
        Segment(id="tc3", type="table_cell", text="Val 1", loc={"table": 1}),  # 2 + 12 = 14 (table = 42 tok)
        Segment(id="huge", type="paragraph", text="x" * 400),  # 100 + 12 = 112 tok (> max_tokens=50)
    ]

    plan = plan_batches(segs, done={}, tm=None, max_tokens=50, structure_aware=True)
    batch_ids = [[s.id for s in b] for b in plan.batches]
    # s1 alone (29), h1+p1 stay together (32), table cells stay together (42), huge stays unsplit (112)
    assert batch_ids == [["s1"], ["h1", "p1"], ["tc1", "tc2", "tc3"], ["huge"]]
    assert plan.batches[-1][0].text == "x" * 400

    # Huge table exceeding max_tokens falls back to sequential cells without splitting any cell
    huge_table = [
        Segment(id=f"c{i}", type="table_cell", text=f"Cell value {i} text", loc={"table": 9})
        for i in range(6)
    ]
    tplan = plan_batches(huge_table, done={}, tm=None, max_tokens=36, structure_aware=True)
    assert all(len(b) == 2 for b in tplan.batches)
    assert [s.id for b in tplan.batches for s in b] == [f"c{i}" for i in range(6)]

    # --no-structure-grouping disables heading+paragraph atomic unit
    flat = plan_batches(segs[:3], done={}, tm=None, max_tokens=45, structure_aware=False)
    assert [[s.id for s in b] for b in flat.batches] == [["s1", "h1"], ["p1"]]


def test_bounded_context_and_context_tokens_separate(tmp_path):
    long_heading = "Heading " + ("alpha " * 60)
    segs = [
        Segment(id="h1", type="heading", text=long_heading),
        Segment(id="p1", type="paragraph", text="First short paragraph."),
        Segment(id="p2", type="paragraph", text="Second paragraph in batch two."),
        Segment(id="p3", type="paragraph", text="Third paragraph in batch three."),
    ]
    plan = plan_batches(segs, done={}, tm=None, max_tokens=22, context_segments=1)
    assert len(plan.batches) >= 3
    assert plan.context_tokens > 0
    # Batch 2 (p2) should receive preceding context (p1 and nearest heading h1) marked do_not_translate
    ctx_b2 = plan.batch_contexts[1]
    assert ctx_b2
    assert all(item["do_not_translate"] is True for item in ctx_b2)
    assert any(item["id"] == "h1" and len(item["text"]) <= 240 and item["text"].endswith("...") for item in ctx_b2)
    assert plan.input_tokens < plan.input_tokens + plan.context_tokens

    # Verify CLI writes context to index.json and batch sidecar while keeping batch-*.jsonl clean
    seg_path = tmp_path / "segs.jsonl"
    seg_path.write_text("".join(s.to_json() + "\n" for s in segs), encoding="utf-8")
    r = cli("batch", seg_path, "--to", "id", "--max-tokens", "22", "--context-segments", "1")
    assert r.returncode == 0, r.stderr
    summary = json.loads(r.stdout)
    assert summary["context_tokens"] > 0
    bdir = Path(summary["batch_dir"])
    assert (tmp_path / "stable-prefix.md").is_file()
    batch_lines = [json.loads(x) for x in (bdir / "batch-0002.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all("do_not_translate" not in line for line in batch_lines)
    sidecar = json.loads((bdir / "batch-0002.meta.json").read_text(encoding="utf-8"))
    assert sidecar["context"] and all(c["do_not_translate"] is True for c in sidecar["context"])


def test_dedup_tm_fuzzy_tm_and_qa_duplicate_consistency(tmp_path):
    src = tmp_path / "dups.txt"
    src.write_text(
        "Exact TM sentence.\n\n"
        "Near match TM sentence today.\n\n"
        "Repeated sentence here.\n\n"
        "Repeated sentence here.\n",
        encoding="utf-8",
    )
    seg_path = tmp_path / "segs.jsonl"
    segs, _ = extract_to(src, seg_path, target_lang="id")
    tm_path = tmp_path / "tm.jsonl"
    tm = TranslationMemory(tm_path)
    tm.add_many(
        [
            ("Exact TM sentence.", "Kalimat TM persis."),
            ("Near match TM sentence yesterday.", "Kalimat TM hampir cocok kemarin."),
        ]
    )

    plan = plan_batches(segs, done={}, tm=tm, max_tokens=500, fuzzy_tm=True, fuzzy_threshold=0.75)
    assert plan.tm_hits == {segs[0].id: "Kalimat TM persis."}
    assert plan.duplicates == 1
    batch_seg_ids = [s.id for b in plan.batches for s in b]
    # Fuzzy match segment MUST remain in batches and NEVER be auto-applied into tm_hits
    assert segs[1].id in batch_seg_ids
    assert segs[1].id not in plan.tm_hits
    assert len(plan.fuzzy_suggestions) == 1
    sug = plan.fuzzy_suggestions[0]
    assert sug["id"] == segs[1].id and sug["review_required"] is True and sug["similarity"] >= 0.75

    # CLI --fuzzy-tm reports fuzzy_suggestions
    r_batch = cli("batch", seg_path, "--tm", tm_path, "--fuzzy-tm")
    assert r_batch.returncode == 0, r_batch.stderr
    b_summary = json.loads(r_batch.stdout)
    assert b_summary["tm_hits"] == 1 and b_summary["duplicates_skipped"] == 1

    # Duplicate consistency check in qa.py and CLI qa
    inconsistent_tr = {
        segs[0].id: "Kalimat TM persis.",
        segs[1].id: "Kalimat hampir cocok sekarang.",
        segs[2].id: "Kalimat berulang pertama.",
        segs[3].id: "Kalimat berulang berbeda.",
    }
    warnings = check_duplicate_consistency(segs, inconsistent_tr)
    assert len(warnings) == 1 and "Inconsistent duplicate translations" in warnings[0]

    tr_file = tmp_path / "tr.jsonl"
    tr_file.write_text(
        "\n".join(json.dumps({"id": k, "text": v}) for k, v in inconsistent_tr.items()) + "\n",
        encoding="utf-8",
    )
    out_txt = tmp_path / "out.txt"
    out_txt.write_text("\n\n".join(inconsistent_tr.values()) + "\n", encoding="utf-8")
    qa_res = run_qa(src, out_txt, target_lang="id", segments_path=seg_path, translations_path=tr_file)
    assert any("Inconsistent duplicate translations" in w for w in qa_res.warnings)

    r_qa = cli("qa", src, out_txt, "--to", "id", "--segments", seg_path, "--translations", tr_file)
    assert r_qa.returncode == 0
    assert "Inconsistent duplicate translations" in r_qa.stdout


def test_skip_rules_reasons_and_conservative_non_skips(tmp_path):
    doc = tmp_path / "mixed_skips.txt"
    doc.write_text(
        "12345\n\n"
        "2026-11-29\n\n"
        "https://example.com/docs\n\n"
        "snake_case_identifier\n\n"
        "Dies ist ein sehr wichtiges Dokument für unser Team und alle Mitarbeiter.\n\n"
        "Open\n\n"
        "Save file\n",
        encoding="utf-8",
    )
    out_seg = tmp_path / "segs.jsonl"
    r = cli("extract", doc, "--out", out_seg, "--from", "en", "--to", "de")
    assert r.returncode == 0, r.stderr
    summary = json.loads(r.stdout)
    by_reason = summary["skipped_by_reason"]
    assert by_reason["numbers_or_symbols_only"] == 1
    assert by_reason["date_or_timestamp"] == 1
    assert by_reason["url_or_email_or_path"] == 1
    assert by_reason["code_or_identifier"] == 1
    assert by_reason["already_target_language"] == 1
    assert summary["pending"] == 2  # "Open" and "Save file" are never skipped
    assert classify_skip_reason("OK") is None
    assert classify_skip_reason("Zu kurz", source_lang="en", target_lang="de") is None


def test_relevant_only_glossary_injection_and_qa_check(tmp_path):
    gl_path = tmp_path / "glossary.md"
    extra_rows = "\n".join(f"| Dummy Term {i} | Istilah Dummy {i} |" for i in range(1, 30))
    gl_path.write_text(
        "## Glossary\n| EN | ID |\n|---|---|\n"
        "| Interest Curve | Kurva Minat |\n"
        "| Game Loop | Putaran Permainan |\n"
        f"{extra_rows}\n\n"
        "## Forbidden translations\n"
        "- Kurva Bunga → Kurva Minat\n"
        "- Lingkaran Game → Putaran Permainan\n",
        encoding="utf-8",
    )
    src = tmp_path / "gl.md"
    src.write_text(
        "The Interest Curve rises sharply.\n\nThe Game Loop repeats smoothly.\n",
        encoding="utf-8",
    )
    seg_path = tmp_path / "segs.jsonl"
    extract_to(src, seg_path, target_lang="id")
    r_b = cli("batch", seg_path, "--max-tokens", "22", "--glossary", gl_path)
    assert r_b.returncode == 0, r_b.stderr
    b_sum = json.loads(r_b.stdout)
    bdir = Path(b_sum["batch_dir"])
    idx = json.loads((bdir / "index.json").read_text(encoding="utf-8"))
    assert len(idx["files"]) == 2
    g0 = idx["files"][0]["glossary"]
    g1 = idx["files"][1]["glossary"]
    assert g0["pairs"] == [["Interest Curve", "Kurva Minat"]]
    assert g0["forbidden"] == [["Kurva Bunga", "Kurva Minat"]]
    assert g1["pairs"] == [["Game Loop", "Putaran Permainan"]]
    assert g1["forbidden"] == [["Lingkaran Game", "Putaran Permainan"]]
    # Relevant-only injection is much smaller than injecting all 31 glossary rows into every batch
    full_gl = Glossary(
        pairs=[("Interest Curve", "Kurva Minat"), ("Game Loop", "Putaran Permainan")]
        + [(f"Dummy Term {i}", f"Istilah Dummy {i}") for i in range(1, 30)]
    )
    assert b_sum["glossary_tokens"] < len(full_gl.pairs) * 8

    # QA still catches forbidden / missing glossary terms
    bad_out = tmp_path / "bad_gl.md"
    bad_out.write_text("Kurva Bunga naik tajam.\n\nPutaran Permainan berulang.\n", encoding="utf-8")
    r_qa = cli("qa", src, bad_out, "--to", "id", "--glossary", gl_path)
    assert r_qa.returncode == ExitCode.FAILED
    assert 'Forbidden translation "Kurva Bunga"' in r_qa.stdout


def test_compact_wire_format_roundtrips_with_placeholders(tmp_path):
    src = tmp_path / "wire.md"
    src.write_text(
        "Visit `https://example.com` and check **items** for {user_name}.\n\nSecond line here.\n",
        encoding="utf-8",
    )
    r_init = cli("init", src, "--to", "id", "--out-root", tmp_path / "out")
    res_dir = Path(r_init.stdout.strip())
    assert cli("extract", src, "--result", res_dir).returncode == 0

    r_jsonl = cli("batch", res_dir / "work" / "segments.jsonl", "--wire-format", "jsonl", "--dry-run")
    r_compact = cli("batch", res_dir / "work" / "segments.jsonl", "--wire-format", "compact")
    assert r_jsonl.returncode == 0 and r_compact.returncode == 0
    s_jsonl = json.loads(r_jsonl.stdout)
    s_compact = json.loads(r_compact.stdout)
    assert s_compact["wire_overhead_tokens"] == s_jsonl["wire_overhead_tokens"] // 2
    assert s_compact["estimated_input_tokens"] < s_jsonl["estimated_input_tokens"]

    bdir = Path(s_compact["batch_dir"])
    index = json.loads((bdir / "index.json").read_text(encoding="utf-8"))
    first = index["files"][0]
    batch_items = [json.loads(line) for line in (bdir / first["file"]).read_text(encoding="utf-8").splitlines()]
    assert all(set(item.keys()) == {"i", "t"} for item in batch_items)

    tr_file = Path(first["translations_file"])
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    tr_lines = []
    for item in batch_items:
        tr_text = item["t"].replace("Visit", "Kunjungi").replace("Second line here.", "Baris kedua di sini.")
        tr_lines.append(json.dumps({"i": item["i"], "t": tr_text}, ensure_ascii=False))
    tr_file.write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

    r_apply = cli("apply", "--result", res_dir)
    assert r_apply.returncode == 0, r_apply.stderr
    out_path = Path(json.loads(r_apply.stdout)["output"])
    rendered = out_path.read_text(encoding="utf-8")
    assert "`https://example.com`" in rendered and "{user_name}" in rendered and "Kunjungi" in rendered
    assert (res_dir / "work" / "state.jsonl").is_file()


def test_budget_tokens_refuses_exit_7_without_trimming(tmp_path):
    src = tmp_path / "budget.md"
    src.write_text(
        "\n\n".join(f"Sentence {i}: Testing strict token budget enforcement without trimming." for i in range(12))
        + "\n",
        encoding="utf-8",
    )
    r_insp = cli("inspect", src, "--to", "id", "--budget-tokens", "10")
    assert r_insp.returncode == ExitCode.BUDGET == 7

    seg_path = tmp_path / "segs.jsonl"
    r_ext_dry = cli("extract", src, "--out", seg_path, "--to", "id", "--budget-tokens", "10", "--dry-run")
    assert r_ext_dry.returncode == ExitCode.BUDGET == 7
    assert not seg_path.exists()

    assert cli("extract", src, "--out", seg_path, "--to", "id").returncode == 0
    out_dir = tmp_path / "batches"
    r_batch = cli("batch", seg_path, "--out-dir", out_dir, "--budget-tokens", "10")
    assert r_batch.returncode == ExitCode.BUDGET == 7
    assert not out_dir.exists()  # nothing written, nothing trimmed

    # Verify cost preview & stable prefix APIs
    segs = read_segments(seg_path)
    preview = build_cost_preview(segs, source_lang="en", target_lang="id")
    assert preview["segments_total"] == 12
    assert preview["estimated_input_tokens"] > 10
    assert "Approximate token estimate" in preview["estimate_note"]
    prefix = render_stable_prefix(
        source_lang="en",
        target_lang="id",
        style_guide_path="languages/id/style-guide.md",
        wire_format="compact",
    )
    assert "⟦P1⟧" in prefix and "do_not_translate" in prefix


def test_pilot_samples_across_positions_heading_and_table(tmp_path):
    segs = [
        Segment(id=f"p{i:02d}", type="paragraph", text=f"Paragraph body {i} with medium content.")
        for i in range(25)
    ]
    segs[3] = Segment(id="h01", type="heading", text="Key Heading")
    segs[8] = Segment(id="t01", type="table_cell", text="Table cell value")
    segs[15] = Segment(id="short", type="paragraph", text="Hi.")
    segs[20] = Segment(id="long", type="paragraph", text="Very long paragraph " * 15)

    seg_path = tmp_path / "pilot_segs.jsonl"
    seg_path.write_text("".join(s.to_json() + "\n" for s in segs), encoding="utf-8")

    sampled = select_pilot_segments(segs, count=10)
    sampled_ids = {s.id for s in sampled}
    assert len(sampled) == 10
    assert {"p00", "p24", "h01", "t01", "short", "long"} <= sampled_ids

    out_pilot = tmp_path / "pilot.jsonl"
    r = cli("pilot", seg_path, "--count", "8", "--out", out_pilot)
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload["count_selected"] == 8
    assert len(read_segments(out_pilot)) == 8


def test_image_handling_inspect_alt_text_crops_and_roundtrip(tmp_path, monkeypatch):
    # 1. DOCX with decorative 16x16 + content 240x160 + alt_text; verify inspect, extract, round-trip media intact
    docx_path = tmp_path / "imgs.docx"
    write_docx(
        docx_path,
        paragraphs=["Body paragraph."],
        images=[(_png_bytes(16, 16), ""), (_png_bytes(240, 160), "Architecture diagram")],
    )
    with zipfile.ZipFile(docx_path, "r") as zin:
        files = {n: zin.read(n) for n in zin.namelist()}
    media_hashes_before = {
        k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k.startswith("word/media/")
    }

    r_insp = cli("inspect", docx_path, "--to", "id")
    assert r_insp.returncode == 0, r_insp.stderr
    info = json.loads(r_insp.stdout)
    assert info["images"]["count"] == 2
    assert info["images"]["decorative_skipped"] == 1
    assert all("format" in im for im in info["images"]["images"])
    assert any(im.get("decorative_reason") == "decorative_small_image" for im in info["images"]["images"])

    r_init = cli("init", docx_path, "--to", "id", "--out-root", tmp_path / "res")
    res_dir = Path(r_init.stdout.strip())
    assert cli("extract", docx_path, "--result", res_dir).returncode == 0
    segs = read_segments(res_dir / "work" / "segments.jsonl")
    alt_segs = [s for s in segs if s.type == "alt_text"]
    assert len(alt_segs) == 1
    tr_path = res_dir / "work" / "translations" / "tr.jsonl"
    tr_path.parent.mkdir(parents=True, exist_ok=True)
    tr_path.write_text(
        "\n".join(
            [
                json.dumps({"id": segs[0].id, "text": "Paragraf isi."}),
                json.dumps({"id": alt_segs[0].id, "text": "Diagram arsitektur"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    r_apply = cli("apply", "--result", res_dir)
    assert r_apply.returncode == 0, r_apply.stderr
    out_docx = Path(json.loads(r_apply.stdout)["output"])
    with zipfile.ZipFile(out_docx, "r") as zout:
        media_hashes_after = {
            n: hashlib.sha256(zout.read(n)).hexdigest()
            for n in zout.namelist()
            if n.startswith("word/media/")
        }
    assert media_hashes_after == media_hashes_before

    # PPTX alt_text extraction check
    pptx_path = tmp_path / "imgs.pptx"
    write_pptx(pptx_path, slides=[{"images": [(_png_bytes(100, 100), "Slide chart")]}])
    pptx_seg = tmp_path / "pptx_segs.jsonl"
    psegs, _ = extract_to(pptx_path, pptx_seg)
    assert any(s.type == "alt_text" and s.text == "Slide chart" for s in psegs)

    # 2. PDF inspect images & OCR --export-crops exports downscaled <= 512px crops ONLY for flagged segments
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "ocr_img.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(50, 80, 545, 380), stream=_png_bytes(800, 480))
    pdf.save(pdf_path)
    pdf.close()

    r_pdf_insp = cli("inspect", pdf_path, "--to", "id")
    assert r_pdf_insp.returncode == 0, r_pdf_insp.stderr
    assert json.loads(r_pdf_insp.stdout)["images"]["count"] == 1

    class _MixedConfOcr(OcrEngine):
        name = "mixed_conf"

        def is_available(self) -> bool:
            return True

        def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
            w, h = image.size
            return [
                OcrBox((w * 0.1, h * 0.1, w * 0.8, h * 0.2), "Clear header text", 0.95),
                OcrBox((w * 0.1, h * 0.3, w * 0.8, h * 0.4), "Blurry low confidence line", 0.42),
            ]

    monkeypatch.setitem(_OCR_ENGINES, "mixed_conf", _MixedConfOcr)
    monkeypatch.setenv("TLATE_OCR_ENGINE", "mixed_conf")
    crop_dir = tmp_path / "crops"
    rc = cli_main(
        [
            "ocr",
            str(pdf_path),
            "--out",
            str(tmp_path / "ocr.jsonl"),
            "--to",
            "id",
            "--export-crops",
            "--crop-dir",
            str(crop_dir),
            "--crop-max-side",
            "512",
            "--min-confidence",
            "0.75",
        ]
    )
    assert rc == 0
    crop_pngs = list(crop_dir.glob("*.png"))
    assert len(crop_pngs) == 1
    with Image.open(crop_pngs[0]) as im:
        assert max(im.size) <= 512


def test_streaming_qa_bounded_memory_and_plaintext_iter_extract(tmp_path):
    from tlate.formats.plaintext import PlainTextHandler

    # Verify PlainTextHandler.iter_extract matches extract() identically on CRLF + BOM
    txt_crlf = tmp_path / "crlf.txt"
    txt_crlf.write_bytes(b"\xef\xbb\xbfFirst paragraph line.\r\n  Indented cont.\r\n\r\nSecond block 42.\r\n")
    ph = PlainTextHandler()
    assert list(ph.iter_extract(txt_crlf)) == ph.extract(txt_crlf)

    # Large streaming QA test (3,000 subtitle cues + segments/translations duplicate check under tracemalloc)
    src_srt = tmp_path / "large.srt"
    tgt_srt = tmp_path / "large_es.srt"
    src_blocks = []
    tgt_blocks = []
    tr_lines = []
    for i in range(1, 3001):
        ts = f"00:{i // 60:02d}:{i % 60:02d},000 --> 00:{i // 60:02d}:{i % 60:02d},900"
        src_blocks.append(f"{i}\n{ts}\nCue line number {i} with https://example.com/v/{i}\n")
        tgt_blocks.append(f"{i}\n{ts}\nSubtitulo linea {i} con https://example.com/v/{i}\n")
        tr_lines.append(
            json.dumps({"i": f"srt{i:04d}", "t": f"Subtitulo linea {i} con ⟦P1⟧"}, ensure_ascii=False)
        )
    src_srt.write_text("\n".join(src_blocks), encoding="utf-8")
    tgt_srt.write_text("\n".join(tgt_blocks), encoding="utf-8")
    seg_path = tmp_path / "srt_segs.jsonl"
    extract_to(src_srt, seg_path, target_lang="es")
    tr_path = tmp_path / "srt_tr.jsonl"
    tr_path.write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

    tracemalloc.start()
    qa_res = run_qa(
        src_srt,
        tgt_srt,
        target_lang="es",
        source_lang="en",
        segments_path=seg_path,
        translations_path=tr_path,
    )
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert qa_res.errors == []
    assert any("Unit count matches" in n for n in qa_res.notes)
    assert any("consistent translations" in n for n in qa_res.notes)
    assert peak_bytes < 24 * 1024 * 1024


def test_review_csv_generation_prioritizes_flags_stratifies_and_refuses_overwrite(tmp_path):
    src = tmp_path / "doc.md"
    paras = [f"Segment {i:03d}: Documentation content for section {(i // 10) + 1}." for i in range(1, 31)]
    src.write_text("\n\n".join(paras) + "\n", encoding="utf-8")

    r_init = cli("init", src, "--from", "en", "--to", "es", "--out-root", tmp_path / "res")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())
    assert cli("extract", src, "--result", res_dir).returncode == 0

    seg_path = res_dir / "work" / "segments.jsonl"
    segs = read_segments(seg_path)
    # Mark segment 2 as low_ocr_confidence directly in style.review_flags
    segs[1].style["review_flags"] = ["low_ocr_confidence"]
    seg_path.write_text("".join(s.to_json() + "\n" for s in segs), encoding="utf-8")

    tr_file = res_dir / "work" / "translations" / "tr.jsonl"
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    tr_file.write_text(
        "\n".join(
            json.dumps({"id": s.id, "text": f"Segmento {idx:03d}: Contenido de prueba."})
            for idx, s in enumerate(segs, 1)
        )
        + "\n",
        encoding="utf-8",
    )
    apply_res = json.loads(cli("apply", "--result", res_dir).stdout)
    out_doc = Path(apply_res["output"])

    # Also write an apply report carrying an overflow_after_adaptive_fit flag for segment 18
    rep_dir = res_dir / "reports"
    rep_dir.mkdir(parents=True, exist_ok=True)
    (rep_dir / "apply-report-extra.json").write_text(
        json.dumps(
            {
                "review_flags": [
                    {"segment_id": segs[17].id, "reason": "overflow_after_adaptive_fit"},
                ]
            }
        ),
        encoding="utf-8",
    )

    csv_path = rep_dir / "review_sheet.csv"
    r_qa = cli("qa", src, out_doc, "--result", res_dir, "--review-csv", csv_path, "--json")
    assert r_qa.returncode == 0, r_qa.stderr
    qa_json = json.loads(r_qa.stdout)
    assert qa_json["review_csv"] == str(csv_path)
    assert csv_path.is_file()

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
        fh.seek(0)
        header = next(csv.reader(fh))
    assert tuple(header) == REVIEW_CSV_COLUMNS
    # Flagged items must come first (100% coverage)
    assert rows[0]["segment_id"] == segs[1].id
    assert "low_ocr_confidence" in rows[0]["review_flags"]
    assert rows[1]["segment_id"] == segs[17].id
    assert "overflow_after_adaptive_fit" in rows[1]["review_flags"]
    # Stratified sample across beginning/middle/end thirds adds unflagged segments
    sampled_ids = [r["segment_id"] for r in rows[2:]]
    assert len(sampled_ids) >= 10
    assert any(int(sid.removeprefix("md")) <= 10 for sid in sampled_ids)
    assert any(11 <= int(sid.removeprefix("md")) <= 20 for sid in sampled_ids)
    assert any(int(sid.removeprefix("md")) >= 21 for sid in sampled_ids)

    # Exclusive write: calling qa --review-csv or review-sheet on existing CSV MUST fail with exit 4
    r_dup = cli("qa", src, out_doc, "--result", res_dir, "--review-csv", csv_path)
    assert r_dup.returncode == ExitCode.SAFETY

    # Direct generate_review_csv with fuzzy suggestions also tags fuzzy_tm_suggestion
    csv2 = tmp_path / "fuzzy_review.csv"
    _, total_rows, flagged_rows = generate_review_csv(
        csv2,
        segments_path=seg_path,
        translations_path=tr_file,
        fuzzy_suggestions=[{"id": segs[4].id, "similarity": 0.91}],
    )
    assert flagged_rows == 2  # low_ocr_confidence + fuzzy_tm_suggestion
    assert total_rows >= 12
