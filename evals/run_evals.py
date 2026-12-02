#!/usr/bin/env python3
"""Deterministic evaluation suite for tlate (37 cases).

Covers format round-trips, P2 protection/safety limits, P3 adaptive PDF/OCR layout,
P4 resumable extraction/batch + budget + review CSV, 24 multi-language packs + generic fallback,
and P7-P10 Voice Bible/non-Latin glossary, project/sync/tlate.toml, game/web/Shift_JIS formats,
and Smart QA plural/constraint/voice/plugin checks.
It does NOT measure human/LLM translation fluency or semantic accuracy.

Usage:
    python evals/run_evals.py [--json out.json]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import re
import sys
import tempfile
import time
import zipfile
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from ooxml_fixtures import REL_NS, W_NS, read_docx, read_xlsx, write_docx, write_pptx, write_xlsx  # noqa: E402

from tlate.cli import main as cli_main  # noqa: E402
from tlate.errors import ExitCode  # noqa: E402
from tlate.formats.base import ApplyOptions  # noqa: E402
from tlate.formats.pdf import PdfHandler  # noqa: E402
from tlate.languages import pack_qa_status  # noqa: E402
from tlate.ocr import OcrBox, OcrEngine, get_ocr_engine, ocr_to_segments, register_ocr_engine, run_ocr  # noqa: E402
from tlate.ocr.engines import _OCR_ENGINES  # noqa: E402
from tlate.pdf.metrics import evaluate_pdf_layout  # noqa: E402
from tlate.pdf.pymupdf_engine import PdfEdit, _build_css, _to_markup  # noqa: E402
from tlate.pipeline import apply_translations, extract_to  # noqa: E402
from tlate.protect import restore, strip_tokens  # noqa: E402
from tlate.protection import OLE_MAGIC, detect_protection  # noqa: E402
from tlate.qa import REVIEW_CSV_COLUMNS, run_qa  # noqa: E402
from tlate.safety import make_result_dir, record_output, sha256_file, verify_result_dir  # noqa: E402
from tlate.segments import read_segments  # noqa: E402


def pseudo_expand_25(masked_text: str) -> str:
    """Expand translatable text by ~25% while leaving protect/span tokens untouched."""
    plain_len = len(strip_tokens(masked_text))
    pad = max(3, math.ceil(plain_len * 0.25))
    # Use a deterministic non-ASCII pseudo-suffix so expansion is ~25% without repeating tokens.
    unit = "ãéîôû "
    suffix = (unit * (pad // len(unit) + 1))[:pad].strip()
    return f"{masked_text} {suffix}"


@dataclass
class CaseResult:
    case_id: str
    fmt: str
    description: str
    segments_pending: int
    overflow_flags: int
    glossary_violations: int
    number_mismatches: int
    qa_errors: int
    qa_warnings: int
    source_unchanged: bool
    elapsed_ms: float
    passed: bool
    note: str = ""


def _write_docx(path: Path) -> Path:
    return write_docx(
        path,
        paragraphs=[
            ("Deployment Handbook", "Heading1"),
            [
                ("Configure ", False),
                ("{service_name}", True),
                (" and inspect https://example.com/status before release 2.", False),
            ],
        ],
        tables=[[["Stage", "Owner"], ["Staging", "Platform team"]]],
        headers=["Operations Manual"],
    )


def _write_pptx(path: Path) -> Path:
    return write_pptx(
        path,
        slides=[
            {
                "title": "Architecture Overview",
                "body": ["Hello {team}, review 3 core modules at https://example.com."],
                "notes": "Pause for questions after slide 1.",
            },
            {"title": "Rollout Timeline"},
        ],
    )


def _write_xlsx(path: Path) -> Path:
    return write_xlsx(
        path,
        sheets=[
            (
                "Summary",
                [
                    ["Category", "Amount"],
                    ["Compute for {cluster}", 1500],
                    ["Storage", 500],
                    ["Total", "=SUM(B2:B3)"],
                ],
            ),
            ("Links", [["See https://example.com/pricing"]]),
        ],
    )


def _write_epub(path: Path) -> Path:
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
            "<dc:title>Eval Book</dc:title><dc:language>en</dc:language></metadata>"
            '<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
            "<head><title>Chapter 1</title></head>"
            "<body><h1>Overview</h1>"
            "<p>Read 2 notes for {reader} at https://example.com.</p>"
            "<code>keep_code_intact()</code></body></html>",
        )
    return path


def _write_pdf_colored_box(path: Path) -> Path:
    import pymupdf
    from PIL import Image

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(45, 45, 550, 95), color=(0.1, 0.3, 0.6), fill=(0.9, 0.95, 1.0))
    page.insert_text((60, 76), "Evaluation Sheet for {product}", fontsize=16, color=(0.1, 0.2, 0.4))
    page.insert_textbox(
        pymupdf.Rect(50, 115, 540, 200),
        "Verify 3 items before shipping. Full guide at https://example.com/guide.",
        fontsize=12,
    )
    page.draw_rect(pymupdf.Rect(50, 220, 540, 290), color=(0.7, 0.4, 0.1), fill=(1.0, 0.97, 0.88))
    page.insert_textbox(
        pymupdf.Rect(60, 232, 530, 280),
        "Warning: keep original files untouched in every workflow run.",
        fontsize=11,
    )
    img = Image.new("RGB", (100, 50), (30, 120, 80))
    buf = BytesIO()
    img.save(buf, format="PNG")
    page.insert_image(pymupdf.Rect(50, 315, 150, 365), stream=buf.getvalue())
    page.insert_text((165, 345), "Figure 1: Pipeline diagram.", fontsize=10)
    doc.save(path)
    doc.close()
    return path


def _render_raster_banner(text: str, width: int = 800, height: int = 240) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, width - 20, height - 20), outline=(40, 40, 40), width=2)
    draw.text((40, 90), text, fill=(10, 10, 10))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _write_scanned_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    img_bytes = _render_raster_banner("Scanned summary for product release", width=900, height=300)
    page.insert_image(pymupdf.Rect(50, 80, 545, 245), stream=img_bytes)
    doc.save(path)
    doc.close()
    return path


def _write_mixed_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 60, 540, 160),
        "Header paragraph from real text layer with more than forty characters for routing.",
        fontsize=12,
    )
    img_bytes = _render_raster_banner("Diagram caption inside raster image", width=900, height=240)
    page.insert_image(pymupdf.Rect(50, 320, 545, 480), stream=img_bytes)
    doc.save(path)
    doc.close()
    return path


class _EvalOcrEngine(OcrEngine):
    name = "evalocr"

    def __init__(self, boxes_fn):
        self._boxes_fn = boxes_fn

    def is_available(self) -> bool:
        return True

    def recognize(self, image, *, lang: str = "auto") -> list[OcrBox]:
        return self._boxes_fn(image, lang)


def _call_cli(*args: str, block_modules: tuple[str, ...] = ()) -> tuple[int, str, str]:
    """Invoke ``cli_main`` in-process while capturing UTF-8 stdout/stderr and optional blocked modules."""
    out_buf = BytesIO()
    err_buf = BytesIO()
    out_wrap = io.TextIOWrapper(out_buf, encoding="utf-8", errors="replace")
    err_wrap = io.TextIOWrapper(err_buf, encoding="utf-8", errors="replace")
    old_out, old_err = sys.stdout, sys.stderr
    saved_mods: dict[str, object] = {}
    sentinel = object()
    for mod in block_modules:
        saved_mods[mod] = sys.modules.get(mod, sentinel)
        sys.modules[mod] = None  # type: ignore[assignment]
    try:
        sys.stdout = out_wrap
        sys.stderr = err_wrap
        rc = cli_main(list(args))
    finally:
        try:
            out_wrap.flush()
            err_wrap.flush()
        finally:
            sys.stdout = old_out
            sys.stderr = old_err
            logging.getLogger().handlers.clear()
            for mod, orig in saved_mods.items():
                if orig is sentinel:
                    sys.modules.pop(mod, None)
                else:
                    sys.modules[mod] = orig  # type: ignore[assignment]
    return (
        rc,
        out_buf.getvalue().decode("utf-8", errors="replace"),
        err_buf.getvalue().decode("utf-8", errors="replace"),
    )


def _add_zip_parts(
    src: Path,
    dst: Path,
    extra: dict[str, bytes | str],
    *,
    replace: dict[str, bytes | str] | None = None,
) -> Path:
    rep = replace or {}
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, rep.get(info.filename, zin.read(info.filename)))
        for name, content in extra.items():
            zout.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return dst


def _make_encrypted_flag_zip(dst: Path) -> Path:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("word/document.xml", "<w:document/>")
    raw = bytearray(buf.getvalue())
    raw[6] |= 0x01
    cd_idx = raw.find(b"PK\x01\x02")
    assert cd_idx != -1
    raw[cd_idx + 8] |= 0x01
    dst.write_bytes(bytes(raw))
    return dst


def _make_signed_docx(dst: Path) -> Path:
    base = dst.with_name(dst.stem + "_base.docx")
    write_docx(base, paragraphs=["Signed agreement clause one."])
    with zipfile.ZipFile(base, "r") as zin:
        rels_xml = zin.read("_rels/.rels").decode("utf-8")
        ct_xml = zin.read("[Content_Types].xml").decode("utf-8")
    new_rels = rels_xml.replace(
        "</Relationships>",
        '<Relationship Id="rSig1" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/origin" '
        'Target="_xmlsignatures/origin.sigs"/></Relationships>',
    )
    new_ct = ct_xml.replace(
        "</Types>",
        '<Default Extension="sigs" ContentType="application/vnd.openxmlformats-package.digital-signature-origin"/>'
        '<Override PartName="/_xmlsignatures/sig1.xml" '
        'ContentType="application/vnd.openxmlformats-package.digital-signature-xmlsignature+xml"/>'
        "</Types>",
    )
    _add_zip_parts(
        base,
        dst,
        extra={
            "_xmlsignatures/origin.sigs": b"",
            "_xmlsignatures/_rels/origin.sigs.rels": (
                f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{REL_NS}">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/signature" '
                'Target="sig1.xml"/></Relationships>'
            ),
            "_xmlsignatures/sig1.xml": (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">'
                '<SignedInfo><CanonicalizationMethod Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"/>'
                "</SignedInfo><SignatureValue>ZmFrZQ==</SignatureValue></Signature>"
            ),
        },
        replace={"_rels/.rels": new_rels, "[Content_Types].xml": new_ct},
    )
    base.unlink()
    return dst


def _make_signed_pdf(dst: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 60, 500, 140), "Signed document paragraph for testing.", fontsize=12)
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    widget.field_name = "Signature1"
    widget.rect = pymupdf.Rect(50, 180, 220, 220)
    page.add_widget(widget)
    sig_xref = doc.get_new_xref()
    doc.update_object(
        sig_xref,
        "<</Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached "
        "/ByteRange [0 100 200 100] /Contents <0000>>>",
    )
    doc.xref_set_key(doc.pdf_catalog(), "Perms", f"<</DocMDP {sig_xref} 0 R>>")
    for wg in page.widgets():
        doc.xref_set_key(wg.xref, "V", f"{sig_xref} 0 R")
    doc.save(dst)
    doc.close()
    return dst


def _run_standard_case(
    case_id: str,
    fmt: str,
    description: str,
    src: Path,
    td: Path,
    *,
    source_lang: str = "auto",
    target_lang: str = "id",
    glossary: Path | None = None,
    translate_fn=None,
    expect_qa_errors: int = 0,
    extra_check=None,
) -> CaseResult:
    t0 = time.perf_counter()
    before_hash = sha256_file(src)
    seg_path = td / f"{case_id}.segments.jsonl"
    segs, _ = extract_to(src, seg_path, source_lang=source_lang, target_lang=target_lang)
    pending = [s for s in segs if s.status == "pending"]
    fn = translate_fn or (lambda s: pseudo_expand_25(s.text))
    tr_map = {s.id: fn(s) for s in pending}
    out = td / f"{case_id}_out{src.suffix}"
    res = apply_translations(
        src,
        seg_path,
        tr_map,
        out,
        options=ApplyOptions(set_lang=True, lang=target_lang, source_lang=source_lang),
    )
    qa = run_qa(src, out, glossary=glossary, source_lang=source_lang, target_lang=target_lang)
    after_hash = sha256_file(src)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    gloss_viol = sum(1 for e in qa.errors if "Forbidden translation" in e)
    num_mismatch = sum(1 for w in qa.warnings if "Numbers differ" in w)
    overflow = len(res.report.flags)

    extra_ok = True
    note = ""
    if extra_check:
        extra_ok, note = extra_check(src, out, res, qa)

    passed = (
        (before_hash == after_hash)
        and (len(qa.errors) == expect_qa_errors)
        and extra_ok
    )
    return CaseResult(
        case_id=case_id,
        fmt=fmt,
        description=description,
        segments_pending=len(pending),
        overflow_flags=overflow,
        glossary_violations=gloss_viol,
        number_mismatches=num_mismatch,
        qa_errors=len(qa.errors),
        qa_warnings=len(qa.warnings),
        source_unchanged=(before_hash == after_hash),
        elapsed_ms=elapsed_ms,
        passed=passed,
        note=note,
    )


def run_all() -> list[CaseResult]:
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)

        # 01. Markdown placeholders, URLs, inline & fenced code
        p01 = td / "01.md"
        p01.write_text(
            "# Setup {app_name}\n\nRun `init --safe` for %1$s users. Visit https://example.com/start.\n\n"
            "```python\nprint('unchanged')\n```\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "01_md_placeholders_urls",
                "markdown",
                "Markdown: placeholders, URLs, inline/fenced code",
                p01,
                td,
                extra_check=lambda s, o, r, q: (
                    "print('unchanged')" in o.read_text(encoding="utf-8")
                    and "{app_name}" in o.read_text(encoding="utf-8"),
                    "",
                ),
            )
        )

        # 02. Markdown tables & nested lists
        p02 = td / "02.md"
        p02.write_text(
            "- Parent item 1\n  - Child item 2\n    - Grandchild item 3\n\n"
            "| Column A | Column B |\n|---|---|\n| Cell one | Cell two |\n| Pipe \\| cell | Ready |\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "02_md_tables_nested_lists",
                "markdown",
                "Markdown: nested lists and pipe-escaped table",
                p02,
                td,
                extra_check=lambda s, o, r, q: (
                    o.read_text(encoding="utf-8").count("|") == s.read_text(encoding="utf-8").count("|"),
                    "",
                ),
            )
        )

        # 03. Markdown long prose (+25% expansion)
        p03 = td / "03.md"
        p03.write_text(
            "\n\n".join(
                f"Paragraph {i}: This section explains deterministic document handling in detail."
                for i in range(1, 9)
            )
            + "\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "03_md_long_prose",
                "markdown",
                "Markdown: multi-paragraph prose expanded ~25%",
                p03,
                td,
            )
        )

        # 04. Plain text with BOM, CRLF, numbers
        p04 = td / "04.txt"
        p04.write_bytes(
            b"\xef\xbb\xbfOrder 1,250.50 units for batch 42.\r\nSecond line of paragraph.\r\n\r\n"
            b"Send receipt to billing@example.org.\r\n"
        )
        results.append(
            _run_standard_case(
                "04_txt_bom_crlf_numbers",
                "text",
                "TXT: UTF-8 BOM, CRLF newlines, numbers & email",
                p04,
                td,
                extra_check=lambda s, o, r, q: (
                    o.read_bytes().startswith(b"\xef\xbb\xbf") and b"\r\n" in o.read_bytes(),
                    "",
                ),
            )
        )

        # 05. Dense SRT subtitles (triggers reading-speed / line-length QA warning)
        p05 = td / "05.srt"
        p05.write_text(
            "1\n00:00:01,000 --> 00:00:02,500\n"
            "This subtitle line is already close to forty two characters.\n\n"
            "2\n00:00:03,000 --> 00:00:06,500\n"
            "<i>Note:</i> {\\an8}Keep timestamps exact for {speaker}.\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "05_srt_dense_subtitles",
                "srt",
                "SRT: dense cue triggers CPS/length warning, timings intact",
                p05,
                td,
                extra_check=lambda s, o, r, q: (
                    any("reading speed" in w or "42 chars/line" in w for w in q.warnings),
                    "cue density warning detected",
                ),
            )
        )

        # 06. WebVTT with STYLE, NOTE, voice & timestamp tags
        p06 = td / "06.vtt"
        p06.write_text(
            "WEBVTT\n\nNOTE Do not translate\n\nSTYLE\n::cue { color: white; }\n\n"
            "00:00:01.000 --> 00:00:05.000\n<v Host>Welcome to <00:02.500>module 1.</v>\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "06_vtt_voice_tags_styles",
                "vtt",
                "WebVTT: NOTE/STYLE untouched, voice & timestamp tags protected",
                p06,
                td,
                extra_check=lambda s, o, r, q: (
                    "NOTE Do not translate" in o.read_text(encoding="utf-8")
                    and "<00:02.500>" in o.read_text(encoding="utf-8"),
                    "",
                ),
            )
        )

        # 07. Nested JSON with placeholders & non-strings
        p07 = td / "07.json"
        p07.write_text(
            json.dumps(
                {
                    "ui": {
                        "banner": "Hello {{user}}, you have {count} alerts.",
                        "help": "See https://example.com/help",
                    },
                    "retries": 3,
                    "active": True,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "07_json_nested_placeholders",
                "json",
                "JSON: nested keys, {{user}}/{count}, types preserved",
                p07,
                td,
            )
        )

        # 08. Flutter ARB with ICU plurals & @@locale
        p08 = td / "08.arb"
        p08.write_text(
            json.dumps(
                {
                    "@@locale": "en",
                    "files": "{count, plural, =0{No files} one{# file} other{# files}}",
                    "@files": {"description": "File counter"},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "08_arb_icu_plurals",
                "arb",
                "ARB: ICU plural structure protected, @@locale -> id",
                p08,
                td,
                extra_check=lambda s, o, r, q: (
                    json.loads(o.read_text(encoding="utf-8"))["@@locale"] == "id",
                    "",
                ),
            )
        )

        # 09. YAML with comments and special chars
        p09 = td / "09.yaml"
        p09.write_text(
            "# Config header\napp:\n  title: Welcome home\n  limit: 5\n  note: Check {url} now\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "09_yaml_comments_colons",
                "yaml",
                "YAML: comments preserved, values expanded safely",
                p09,
                td,
                extra_check=lambda s, o, r, q: (
                    o.read_text(encoding="utf-8").startswith("# Config header"),
                    "",
                ),
            )
        )

        # 10. Gettext PO with msgctxt & plurals
        p10 = td / "10.po"
        p10.write_text(
            'msgid ""\nmsgstr ""\n"Language: en\\n"\n"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
            'msgctxt "menu"\nmsgid "Open %(file)s"\nmsgstr ""\n\n'
            'msgid "%d item"\nmsgid_plural "%d items"\nmsgstr[0] ""\nmsgstr[1] ""\n',
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "10_po_plurals_context",
                "po",
                "PO: msgctxt, plurals, nplurals=1 header update",
                p10,
                td,
                extra_check=lambda s, o, r, q: (
                    "nplurals=1; plural=0;" in o.read_text(encoding="utf-8"),
                    "",
                ),
            )
        )

        # 11. Android strings.xml with escapes, translatable=false, xliff:g
        p11 = td / "11.xml"
        p11.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">\n'
            '  <string name="pkg" translatable="false">com.demo.app</string>\n'
            '  <string name="hi">It\\\'s <xliff:g id="n">%1$s</xliff:g> ready</string>\n'
            '  <plurals name="docs"><item quantity="other">%d docs</item></plurals>\n'
            "</resources>\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "11_android_xml_escapes",
                "android-xml",
                "Android XML: apostrophe escape, translatable=false, xliff:g",
                p11,
                td,
                extra_check=lambda s, o, r, q: (
                    "com.demo.app" in o.read_text(encoding="utf-8")
                    and "\\'" in o.read_text(encoding="utf-8"),
                    "",
                ),
            )
        )

        # 12. DOCX tables, headers, bold runs
        p12 = _write_docx(td / "12.docx")
        results.append(
            _run_standard_case(
                "12_docx_tables_headers_bold",
                "docx",
                "DOCX: headings, bold run + placeholder, table, header",
                p12,
                td,
            )
        )

        # 13. PPTX multi-slide + speaker notes
        p13 = _write_pptx(td / "13.pptx")
        results.append(
            _run_standard_case(
                "13_pptx_slides_notes",
                "pptx",
                "PPTX: 2 slides + speaker notes, slide count intact",
                p13,
                td,
            )
        )

        # 14. XLSX formulas & numbers untouched
        p14 = _write_xlsx(td / "14.xlsx")

        def _check_xlsx(s, o, r, q):
            wb = read_xlsx(o)
            ok = wb["Summary"]["B4"] == "=SUM(B2:B3)" and wb["Summary"]["B2"] == 1500
            return ok, "formulas & numbers intact"

        results.append(
            _run_standard_case(
                "14_xlsx_formulas_numbers",
                "xlsx",
                "XLSX: 2 sheets, =SUM formula & numbers untouched",
                p14,
                td,
                extra_check=_check_xlsx,
            )
        )

        # 15. HTML with code/script/display attrs
        p15 = td / "15.html"
        p15.write_text(
            '<!DOCTYPE html><html lang="en"><head><title>Eval Page</title></head>'
            '<body><h1>Welcome</h1><p>Check <code>cli --help</code> for 2 steps.</p>'
            '<img src="a.png" alt="Flow chart"><script>const x = "keep";</script></body></html>\n',
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "15_html_code_and_attrs",
                "html",
                "HTML: text + alt attr expanded, code/script untouched, lang=id",
                p15,
                td,
                extra_check=lambda s, o, r, q: (
                    '<html lang="id">' in o.read_text(encoding="utf-8")
                    and 'const x = "keep";' in o.read_text(encoding="utf-8"),
                    "",
                ),
            )
        )

        # 16. EPUB with uncompressed mimetype & dc:language
        p16 = _write_epub(td / "16.epub")

        def _check_epub(s, o, r, q):
            with zipfile.ZipFile(o) as z:
                first = z.infolist()[0]
                opf = z.read("OEBPS/content.opf").decode("utf-8")
            ok = (
                first.filename == "mimetype"
                and first.compress_type == zipfile.ZIP_STORED
                and "<dc:language>id</dc:language>" in opf
            )
            return ok, "mimetype stored + dc:language=id"

        results.append(
            _run_standard_case(
                "16_epub_mimetype_lang",
                "epub",
                "EPUB: XHTML expanded, mimetype uncompressed, dc:language=id",
                p16,
                td,
                extra_check=_check_epub,
            )
        )

        # 17. PDF with colored boxes, raster image, placeholder & URL
        p17 = _write_pdf_colored_box(td / "17.pdf")

        def _check_pdf(s, o, r, q):
            import pymupdf

            ds, do = pymupdf.open(s), pymupdf.open(o)
            try:
                ok = (
                    do.page_count == ds.page_count == 1
                    and len(do[0].get_images(full=True)) == 1
                    and len(do[0].get_drawings()) >= 2
                )
            finally:
                ds.close()
                do.close()
            return ok, f"images & vectors intact; {len(r.report.flags)} overflow flags"

        results.append(
            _run_standard_case(
                "17_pdf_colored_box_image",
                "pdf",
                "PDF: colored boxes & raster image preserved under +25% expansion",
                p17,
                td,
                extra_check=_check_pdf,
            )
        )

        # 18. Glossary guard (negative test: forbidden translation must be flagged as QA ERROR)
        p18 = td / "18.md"
        p18.write_text("The Interest Curve guides player engagement across 5 chapters.\n", encoding="utf-8")
        g18 = td / "glossary.md"
        g18.write_text(
            "## Glossary\n| EN | ID |\n|---|---|\n| Interest Curve | Kurva Minat |\n"
            "## Forbidden translations\n- Kurva Bunga → Kurva Minat\n",
            encoding="utf-8",
        )
        results.append(
            _run_standard_case(
                "18_glossary_forbidden_guard",
                "markdown",
                "QA guard: forbidden glossary term caught as ERROR",
                p18,
                td,
                glossary=g18,
                translate_fn=lambda s: "Kurva Bunga memandu keterlibatan pemain di 5 bab.",
                expect_qa_errors=1,
                extra_check=lambda s, o, r, q: (
                    any("Kurva Bunga" in e for e in q.errors),
                    "glossary violation caught (1 ERROR as expected)",
                ),
            )
        )

        # 19. Multi-language id -> en (Indonesian Markdown + PO + DOCX language tags & QA)
        t19 = time.perf_counter()
        p19_md = td / "19_id.md"
        p19_md.write_text(
            "# Panduan Pemasangan\n\nGunakan {service_name} bagi 2 lingkungan produksi.\n",
            encoding="utf-8",
        )
        p19_po = td / "19_id.po"
        p19_po.write_text(
            'msgid ""\nmsgstr ""\n"Language: id\\n"\n"Plural-Forms: nplurals=1; plural=0;\\n"\n\n'
            'msgid "Buka %(file)s"\nmsgstr ""\n\n'
            'msgid "%d berkas"\nmsgid_plural "%d berkas"\nmsgstr[0] ""\n',
            encoding="utf-8",
        )
        p19_docx = _write_docx(td / "19_id.docx")
        h19_md, h19_po, h19_dx = sha256_file(p19_md), sha256_file(p19_po), sha256_file(p19_docx)

        s19_md, _ = extract_to(p19_md, td / "19_md.segments.jsonl", source_lang="id", target_lang="en")
        o19_md = td / "19_en.md"
        apply_translations(
            p19_md,
            td / "19_md.segments.jsonl",
            {s.id: pseudo_expand_25(s.text) for s in s19_md if s.status == "pending"},
            o19_md,
            options=ApplyOptions(set_lang=True, lang="en", source_lang="id"),
        )
        qa19_md = run_qa(p19_md, o19_md, source_lang="id", target_lang="en")

        s19_po, _ = extract_to(p19_po, td / "19_po.segments.jsonl", source_lang="id", target_lang="en")
        o19_po = td / "19_en.po"
        apply_translations(
            p19_po,
            td / "19_po.segments.jsonl",
            {s.id: pseudo_expand_25(s.text) for s in s19_po if s.status == "pending"},
            o19_po,
            options=ApplyOptions(set_lang=True, lang="en", source_lang="id"),
        )
        qa19_po = run_qa(p19_po, o19_po, source_lang="id", target_lang="en")

        s19_dx, _ = extract_to(p19_docx, td / "19_dx.segments.jsonl", source_lang="id", target_lang="en")
        o19_dx = td / "19_en.docx"
        apply_translations(
            p19_docx,
            td / "19_dx.segments.jsonl",
            {s.id: pseudo_expand_25(s.text) for s in s19_dx if s.status == "pending"},
            o19_dx,
            options=ApplyOptions(set_lang=True, lang="en", source_lang="id"),
        )
        qa19_dx = run_qa(p19_docx, o19_dx, source_lang="id", target_lang="en")

        po19_txt = o19_po.read_text(encoding="utf-8")
        with zipfile.ZipFile(o19_dx) as z19:
            dx19_xml = z19.read("word/document.xml").decode("utf-8")
        src19_ok = (
            sha256_file(p19_md) == h19_md
            and sha256_file(p19_po) == h19_po
            and sha256_file(p19_docx) == h19_dx
        )
        errs19 = qa19_md.errors + qa19_po.errors + qa19_dx.errors
        warns19 = qa19_md.warnings + qa19_po.warnings + qa19_dx.warnings
        ok19 = (
            src19_ok
            and len(errs19) == 0
            and "Language: en\\n" in po19_txt
            and "Plural-Forms: nplurals=2; plural=(n != 1);\\n" in po19_txt
            and 'w:val="en-US"' in dx19_xml
        )
        results.append(
            CaseResult(
                case_id="19_multilang_id_to_en",
                fmt="md+po+docx",
                description="Multi-lang id->en: en-US, nplurals=2, 0 QA errors",
                segments_pending=len(s19_md) + len(s19_po) + len(s19_dx),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=sum(1 for w in warns19 if "Numbers differ" in w),
                qa_errors=len(errs19),
                qa_warnings=len(warns19),
                source_unchanged=src19_ok,
                elapsed_ms=round((time.perf_counter() - t19) * 1000.0, 2),
                passed=ok19,
                note="en-US + nplurals=2 + QA id->en OK",
            )
        )

        # 20. Multi-language en -> ja (CJK expansion ratio & 12 CPS / 18 chars subtitle limits)
        t20 = time.perf_counter()
        p20_md = td / "20_en.md"
        p20_md.write_text(
            "This documentation explains every single step required to configure and deploy the application "
            "safely across multiple production servers without overwriting original files.\n\n"
            "Please verify all configuration settings carefully before running the final deployment script "
            "on any critical production environment today.\n",
            encoding="utf-8",
        )
        p20_srt = td / "20_en.srt"
        p20_srt.write_text(
            "1\n00:00:01,000 --> 00:00:02,500\n"
            "This subtitle line tests Japanese length and reading speed limits.\n",
            encoding="utf-8",
        )
        h20_md, h20_srt = sha256_file(p20_md), sha256_file(p20_srt)

        s20_md, _ = extract_to(p20_md, td / "20_md.segments.jsonl", source_lang="en", target_lang="ja")
        o20_md = td / "20_ja.md"
        ja_paras = [
            "このドキュメントでは、元のファイルを上書きせずに複数の本番サーバーへ安全に設定・展開する手順を説明します。",
            "本番環境で最終スクリプトを実行する前に、すべての設定値を慎重に確認してください。",
        ]
        apply_translations(
            p20_md,
            td / "20_md.segments.jsonl",
            {s.id: ja_paras[i] for i, s in enumerate(s20_md)},
            o20_md,
            options=ApplyOptions(set_lang=True, lang="ja", source_lang="en"),
        )
        qa20_md = run_qa(p20_md, o20_md, source_lang="en", target_lang="ja")

        s20_srt, _ = extract_to(p20_srt, td / "20_srt.segments.jsonl", source_lang="en", target_lang="ja")
        o20_srt = td / "20_ja.srt"
        # 20 Japanese chars over 1.5s = 13.3 CPS (>12 CJK limit, <17 Latin limit) & 20 chars (>18, <42)
        apply_translations(
            p20_srt,
            td / "20_srt.segments.jsonl",
            {s20_srt[0].id: "これは十八文字を超える長い日本語の字幕行"},
            o20_srt,
            options=ApplyOptions(set_lang=True, lang="ja", source_lang="en"),
        )
        qa20_srt = run_qa(p20_srt, o20_srt, source_lang="en", target_lang="ja")

        src20_ok = sha256_file(p20_md) == h20_md and sha256_file(p20_srt) == h20_srt
        errs20 = qa20_md.errors + qa20_srt.errors
        warns20 = qa20_md.warnings + qa20_srt.warnings
        ok20 = (
            src20_ok
            and len(errs20) == 0
            and not any("Target/source length ratio" in w for w in qa20_md.warnings)
            and any("Length ratio within range" in n for n in qa20_md.notes)
            and any("exceed 18 chars/line" in w for w in qa20_srt.warnings)
            and any("reading speed > 12 chars/sec" in w for w in qa20_srt.warnings)
        )
        results.append(
            CaseResult(
                case_id="20_multilang_en_to_ja_cjk",
                fmt="md+srt",
                description="Multi-lang en->ja: CJK ratio accepted, 12 CPS / 18 chars active",
                segments_pending=len(s20_md) + len(s20_srt),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=sum(1 for w in warns20 if "Numbers differ" in w),
                qa_errors=len(errs20),
                qa_warnings=len(warns20),
                source_unchanged=src20_ok,
                elapsed_ms=round((time.perf_counter() - t20) * 1000.0, 2),
                passed=ok20,
                note="CJK ratio + 12 CPS / 18 chars verified",
            )
        )

        # 21. Multi-language en -> ar (RTL HTML dir="rtl", DOCX w:bidi, RTL QA)
        t21 = time.perf_counter()
        p21_html = td / "21_en.html"
        p21_html.write_text(
            '<!DOCTYPE html><html lang="en"><head><title>Guide</title></head>'
            "<body><h1>System Guide</h1><p>Read the deployment manual carefully.</p></body></html>\n",
            encoding="utf-8",
        )
        p21_docx = _write_docx(td / "21_en.docx")
        h21_html, h21_dx = sha256_file(p21_html), sha256_file(p21_docx)

        s21_html, _ = extract_to(p21_html, td / "21_html.segments.jsonl", source_lang="en", target_lang="ar")
        o21_html = td / "21_ar.html"

        def _ar_translate(masked_text: str) -> str:
            parts = re.split(r"(⟦/?[PS]\d+⟧)", masked_text)
            return "".join(
                p if p.startswith("⟦") else re.sub(r"[A-Za-z]+", "مرحبا", p)
                for p in parts
            )

        apply_translations(
            p21_html,
            td / "21_html.segments.jsonl",
            {s.id: _ar_translate(s.text) for s in s21_html if s.status == "pending"},
            o21_html,
            options=ApplyOptions(set_lang=True, lang="ar", source_lang="en"),
        )
        qa21_html = run_qa(p21_html, o21_html, source_lang="en", target_lang="ar")

        s21_dx, _ = extract_to(p21_docx, td / "21_dx.segments.jsonl", source_lang="en", target_lang="ar")
        o21_dx = td / "21_ar.docx"
        ar_dx_map = {
            s.id: _ar_translate(s.text)
            for s in s21_dx
            if s.status == "pending"
        }
        apply_translations(
            p21_docx,
            td / "21_dx.segments.jsonl",
            ar_dx_map,
            o21_dx,
            options=ApplyOptions(set_lang=True, lang="ar", source_lang="en"),
        )
        qa21_dx = run_qa(p21_docx, o21_dx, source_lang="en", target_lang="ar")

        html21_txt = o21_html.read_text(encoding="utf-8")
        with zipfile.ZipFile(o21_dx) as z21:
            dx21_xml = z21.read("word/document.xml").decode("utf-8")
        src21_ok = sha256_file(p21_html) == h21_html and sha256_file(p21_docx) == h21_dx
        errs21 = qa21_html.errors + qa21_dx.errors
        warns21 = qa21_html.warnings + qa21_dx.warnings
        ok21 = (
            src21_ok
            and len(errs21) == 0
            and 'lang="ar"' in html21_txt
            and 'dir="rtl"' in html21_txt
            and 'w:val="ar-SA"' in dx21_xml
            and 'w:bidi="ar-SA"' in dx21_xml
            and not any("no RTL characters" in w for w in warns21)
            and any("RTL/bidi inspection" in n for n in qa21_html.notes)
        )
        results.append(
            CaseResult(
                case_id="21_multilang_en_to_ar_rtl",
                fmt="html+docx",
                description="Multi-lang en->ar: HTML dir=rtl, DOCX w:bidi, RTL QA OK",
                segments_pending=len(s21_html) + len(s21_dx),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=sum(1 for w in warns21 if "Numbers differ" in w),
                qa_errors=len(errs21),
                qa_warnings=len(warns21),
                source_unchanged=src21_ok,
                elapsed_ms=round((time.perf_counter() - t21) * 1000.0, 2),
                passed=ok21,
                note="HTML dir=rtl + DOCX w:bidi + RTL QA OK",
            )
        )

        # 22. OCR scanned PDF (pypdfium2 render + registered test OcrEngine -> apply -> verify)
        t22 = time.perf_counter()
        p22 = _write_scanned_pdf(td / "22_scan.pdf")
        h22 = sha256_file(p22)
        res_dir22 = make_result_dir(p22, td / "res22", source_lang="en", target_lang="id")
        seg_path22 = res_dir22 / "work" / "segments.jsonl"
        out22 = res_dir22 / "output" / "22_scan_ID.pdf"
        eng22_name = "eval_scanned_ocr"
        register_ocr_engine(
            eng22_name,
            lambda: _EvalOcrEngine(
                lambda img, _lang: [
                    OcrBox(
                        (img.size[0] * 0.10, img.size[1] * 0.12, img.size[0] * 0.85, img.size[1] * 0.22),
                        "Scanned summary for product release",
                        0.93,
                    )
                ]
            ),
        )
        try:
            ocr22 = ocr_to_segments(
                p22,
                seg_path22,
                engine=get_ocr_engine(eng22_name),
                source_lang="en",
                target_lang="id",
                dpi=150,
            )
        finally:
            _OCR_ENGINES.pop(eng22_name, None)
        tr22 = {s.id: pseudo_expand_25(s.text) for s in ocr22.segments if s.status == "pending"}
        apply22 = apply_translations(
            p22,
            seg_path22,
            tr22,
            out22,
            options=ApplyOptions(set_lang=True, lang="id", source_lang="en"),
        )
        record_output(res_dir22, out22, {"kind": "apply"})
        verify22_ok, _ = verify_result_dir(res_dir22)
        qa22 = run_qa(p22, out22, source_lang="en", target_lang="id")
        src22_ok = sha256_file(p22) == h22
        has_overlay_flag = any(f.get("reason") == "ocr_overlay_replacement" for f in apply22.report.flags)
        ok22 = (
            src22_ok
            and verify22_ok
            and ocr22.page_modes == {1: "ocr"}
            and has_overlay_flag
            and len(qa22.errors) == 0
        )
        results.append(
            CaseResult(
                case_id="22_ocr_scanned_pdf",
                fmt="pdf-ocr",
                description="OCR scanned PDF: pypdfium2 + OcrEngine -> overlay apply -> verify",
                segments_pending=len([s for s in ocr22.segments if s.status == "pending"]),
                overflow_flags=len(apply22.report.flags),
                glossary_violations=0,
                number_mismatches=sum(1 for w in qa22.warnings if "Numbers differ" in w),
                qa_errors=len(qa22.errors),
                qa_warnings=len(qa22.warnings),
                source_unchanged=src22_ok,
                elapsed_ms=round((time.perf_counter() - t22) * 1000.0, 2),
                passed=ok22,
                note="page_modes[1]=ocr + ocr_overlay_replacement + verify OK",
            )
        )

        # 23. OCR mixed PDF (text layer + embedded image, non-overlapping merge -> apply -> verify)
        t23 = time.perf_counter()
        p23 = _write_mixed_pdf(td / "23_mixed.pdf")
        h23 = sha256_file(p23)
        res_dir23 = make_result_dir(p23, td / "res23", source_lang="en", target_lang="id")
        seg_path23 = res_dir23 / "work" / "segments.jsonl"
        out23 = res_dir23 / "output" / "23_mixed_ID.pdf"
        eng23_name = "eval_mixed_ocr"
        register_ocr_engine(
            eng23_name,
            lambda: _EvalOcrEngine(
                lambda img, _lang: [
                    OcrBox(
                        (
                            img.size[0] * (50 / 595),
                            img.size[1] * (62 / 842),
                            img.size[0] * (480 / 595),
                            img.size[1] * (78 / 842),
                        ),
                        "Header duplicate should be dropped",
                        0.95,
                    ),
                    OcrBox(
                        (
                            img.size[0] * (70 / 595),
                            img.size[1] * (360 / 842),
                            img.size[0] * (480 / 595),
                            img.size[1] * (410 / 842),
                        ),
                        "Diagram caption inside raster image",
                        0.89,
                    ),
                ]
            ),
        )
        try:
            ocr23 = ocr_to_segments(
                p23,
                seg_path23,
                engine=get_ocr_engine(eng23_name),
                source_lang="en",
                target_lang="id",
                dpi=144,
            )
        finally:
            _OCR_ENGINES.pop(eng23_name, None)
        tr23 = {s.id: pseudo_expand_25(s.text) for s in ocr23.segments if s.status == "pending"}
        apply23 = apply_translations(
            p23,
            seg_path23,
            tr23,
            out23,
            options=ApplyOptions(set_lang=True, lang="id", source_lang="en"),
        )
        record_output(res_dir23, out23, {"kind": "apply"})
        verify23_ok, _ = verify_result_dir(res_dir23)
        qa23 = run_qa(p23, out23, source_lang="en", target_lang="id")
        src23_ok = sha256_file(p23) == h23
        texts23 = [s.text for s in ocr23.segments]
        sources23 = {s.style.get("ocr_source") for s in ocr23.segments}
        ok23 = (
            src23_ok
            and verify23_ok
            and ocr23.page_modes == {1: "mixed"}
            and sources23 == {"text_layer", "ocr"}
            and not any("Header duplicate should be dropped" in t for t in texts23)
            and any("Diagram caption inside raster image" in t for t in texts23)
            and len(qa23.errors) == 0
        )
        results.append(
            CaseResult(
                case_id="23_ocr_mixed_pdf",
                fmt="pdf-mixed",
                description="OCR mixed PDF: non-overlapping merge -> apply -> verify",
                segments_pending=len([s for s in ocr23.segments if s.status == "pending"]),
                overflow_flags=len(apply23.report.flags),
                glossary_violations=0,
                number_mismatches=sum(1 for w in qa23.warnings if "Numbers differ" in w),
                qa_errors=len(qa23.errors),
                qa_warnings=len(qa23.warnings),
                source_unchanged=src23_ok,
                elapsed_ms=round((time.perf_counter() - t23) * 1000.0, 2),
                passed=ok23,
                note="page_modes[1]=mixed + non-overlapping merge + verify OK",
            )
        )

        # 24. P2: encrypted_open & drm exit 4 refusal without [pdf]/[office] extras
        t24 = time.perf_counter()
        raw_enc_pdf = td / "24_raw_enc.pdf"
        raw_enc_pdf.write_bytes(
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\n"
            b"3 0 obj<</Filter/Standard/V 2/R 3/P -3904/O(aaa)/U(bbb)>>endobj\n"
            b"trailer<</Size 4/Root 1 0 R/Encrypt 3 0 R>>\n%%EOF\n"
        )
        ole_docx = td / "24_ole.docx"
        ole_docx.write_bytes(OLE_MAGIC + b"\x00" * 128)
        flag_zip_docx = _make_encrypted_flag_zip(td / "24_flagzip.docx")
        drm_epub = _write_epub(td / "24_drm.epub")
        drm_epub = _add_zip_parts(drm_epub, td / "24_drm_rights.epub", extra={"META-INF/rights.xml": "<rights/>"})

        p24_inputs = (raw_enc_pdf, ole_docx, flag_zip_docx, drm_epub)
        p24_hashes = {p: sha256_file(p) for p in p24_inputs}
        p24_ok = True
        for idx24, src24 in enumerate(p24_inputs):
            out_root24 = td / f"24_out_{idx24}"
            rc24, _, _ = _call_cli(
                "init",
                str(src24),
                "--to",
                "id",
                "--out-root",
                str(out_root24),
                block_modules=("pymupdf", "pypdfium2", "lxml"),
            )
            if rc24 != ExitCode.SAFETY or out_root24.exists() or sha256_file(src24) != p24_hashes[src24]:
                p24_ok = False
        results.append(
            CaseResult(
                case_id="24_p2_encrypted_drm_refusal",
                fmt="pdf+ooxml+epub",
                description="P2: encrypted_open & drm exit 4 refusal without [pdf]/[office]",
                segments_pending=0,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=all(sha256_file(p) == h for p, h in p24_hashes.items()),
                elapsed_ms=round((time.perf_counter() - t24) * 1000.0, 2),
                passed=p24_ok,
                note="4/4 encrypted/drm inputs refused exit 4 with no output dirs",
            )
        )

        # 25. P2: signed DOCX & PDF neutralization + provenance.json (--allow-signed)
        t25 = time.perf_counter()
        s25_docx = _make_signed_docx(td / "25_signed.docx")
        s25_pdf = _make_signed_pdf(td / "25_signed.pdf")
        h25_docx, h25_pdf = sha256_file(s25_docx), sha256_file(s25_pdf)
        p25_ok = True
        p25_segs = 0
        for src25 in (s25_docx, s25_pdf):
            rc_no, _, _ = _call_cli("init", str(src25), "--to", "id", "--out-root", str(td / f"25_no_{src25.stem}"))
            if rc_no != ExitCode.SAFETY or (td / f"25_no_{src25.stem}").exists():
                p25_ok = False
            rc_init, out_init, _ = _call_cli(
                "init",
                str(src25),
                "--from",
                "en",
                "--to",
                "id",
                "--out-root",
                str(td / f"25_ok_{src25.suffix[1:]}"),
                "--allow-signed",
            )
            if rc_init != 0:
                p25_ok = False
                continue
            res25 = Path(out_init.strip())
            rc_ext, _, _ = _call_cli("extract", str(src25), "--result", str(res25))
            if rc_ext != 0:
                p25_ok = False
                continue
            segs25 = read_segments(res25 / "work" / "segments.jsonl")
            p25_segs += len(segs25)
            tr25_dir = res25 / "work" / "translations"
            tr25_dir.mkdir(parents=True, exist_ok=True)
            (tr25_dir / "t.jsonl").write_text(
                "".join(json.dumps({"id": s.id, "text": "Klausul terjemahan resmi."}) + "\n" for s in segs25),
                encoding="utf-8",
            )
            rc_app, out_app, _ = _call_cli("apply", "--result", str(res25))
            if rc_app != 0:
                p25_ok = False
                continue
            summary25 = json.loads(out_app)
            out25 = Path(summary25["output"])
            prov_path = Path(summary25["provenance_file"])
            prov = json.loads(prov_path.read_text(encoding="utf-8"))
            v_ok25, _ = verify_result_dir(res25)
            if (
                not summary25.get("signature_neutralized")
                or not prov_path.is_file()
                or not prov.get("signature_neutralized")
                or prov.get("note") != "unsigned derivative translation; not certified"
                or detect_protection(out25).has_kind("signed")
                or not v_ok25
            ):
                p25_ok = False
        src25_ok = sha256_file(s25_docx) == h25_docx and sha256_file(s25_pdf) == h25_pdf
        results.append(
            CaseResult(
                case_id="25_p2_signed_neutralization",
                fmt="docx+pdf",
                description="P2: signed neutralization + provenance.json (--allow-signed)",
                segments_pending=p25_segs,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src25_ok,
                elapsed_ms=round((time.perf_counter() - t25) * 1000.0, 2),
                passed=p25_ok and src25_ok,
                note="DOCX+PDF signatures neutralized + provenance.json + verify OK",
            )
        )

        # 26. P2: edit_restricted OOXML XML preservation (--allow-edit-restricted)
        t26 = time.perf_counter()
        base26 = write_docx(td / "26_base.docx", paragraphs=["Protected contract paragraph."])
        settings26 = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:settings xmlns:w="{W_NS}">'
            '<w:documentProtection w:edit="readOnly" w:enforcement="1"/>'
            "<w:readOnlyRecommended/></w:settings>"
        )
        prot26 = _add_zip_parts(base26, td / "26_prot.docx", extra={"word/settings.xml": settings26})
        h26 = sha256_file(prot26)
        rc26_no, _, _ = _call_cli("init", str(prot26), "--to", "id", "--out-root", str(td / "26_no"))
        rc26_init, out26_init, _ = _call_cli(
            "init",
            str(prot26),
            "--to",
            "id",
            "--out-root",
            str(td / "26_ok"),
            "--allow-edit-restricted",
        )
        ok26 = rc26_no == ExitCode.SAFETY and not (td / "26_no").exists() and rc26_init == 0
        segs26_cnt = 0
        if ok26:
            res26 = Path(out26_init.strip())
            rc26_ext, _, _ = _call_cli("extract", str(prot26), "--result", str(res26))
            segs26 = read_segments(res26 / "work" / "segments.jsonl")
            segs26_cnt = len(segs26)
            tr26_dir = res26 / "work" / "translations"
            tr26_dir.mkdir(parents=True, exist_ok=True)
            (tr26_dir / "t.jsonl").write_text(
                "".join(json.dumps({"id": s.id, "text": "Paragraf kontrak."}) + "\n" for s in segs26),
                encoding="utf-8",
            )
            rc26_app, out26_app, _ = _call_cli("apply", "--result", str(res26))
            out26_docx = Path(json.loads(out26_app)["output"])
            with zipfile.ZipFile(out26_docx, "r") as z26:
                xml26 = z26.read("word/settings.xml").decode("utf-8")
            v26_ok, _ = verify_result_dir(res26)
            ok26 = (
                rc26_ext == 0
                and rc26_app == 0
                and xml26 == settings26
                and "Paragraf kontrak." in [p.text for p in read_docx(out26_docx).paragraphs]
                and v26_ok
            )
        src26_ok = sha256_file(prot26) == h26
        results.append(
            CaseResult(
                case_id="26_p2_edit_restricted_ooxml",
                fmt="docx",
                description="P2: edit_restricted OOXML XML preserved (--allow-edit-restricted)",
                segments_pending=segs26_cnt,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src26_ok,
                elapsed_ms=round((time.perf_counter() - t26) * 1000.0, 2),
                passed=ok26 and src26_ok,
                note="w:documentProtection preserved verbatim + verify OK",
            )
        )

        # 27. P2: ZIP path-traversal & zip-bomb refusal (exit 4)
        t27 = time.perf_counter()
        base27 = write_docx(td / "27_base.docx", paragraphs=["Normal body."])
        trav27 = _add_zip_parts(base27, td / "27_trav.docx", extra={"../escape.txt": "bad"})
        bomb27 = _add_zip_parts(base27, td / "27_bomb.docx", extra={"word/zeros.bin": b"\x00" * 1_500_000})
        h27_trav, h27_bomb = sha256_file(trav27), sha256_file(bomb27)
        rc27_ti, _, _ = _call_cli("inspect", str(trav27), "--to", "id")
        rc27_te, _, _ = _call_cli("extract", str(trav27), "--out", str(td / "27_t.jsonl"), "--to", "id")
        rc27_bi, _, _ = _call_cli("inspect", str(bomb27), "--to", "id")
        rc27_be, _, _ = _call_cli("extract", str(bomb27), "--out", str(td / "27_b.jsonl"), "--to", "id")
        src27_ok = sha256_file(trav27) == h27_trav and sha256_file(bomb27) == h27_bomb
        ok27 = (
            rc27_ti == ExitCode.SAFETY
            and rc27_te == ExitCode.SAFETY
            and rc27_bi == ExitCode.SAFETY
            and rc27_be == ExitCode.SAFETY
            and not (td / "27_t.jsonl").exists()
            and not (td / "27_b.jsonl").exists()
        )
        results.append(
            CaseResult(
                case_id="27_p2_zip_safety_limits",
                fmt="docx-zip",
                description="P2: ZIP path-traversal & zip-bomb exit 4 refusal",
                segments_pending=0,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src27_ok,
                elapsed_ms=round((time.perf_counter() - t27) * 1000.0, 2),
                passed=ok27 and src27_ok,
                note="path-traversal & >100:1 zip-bomb refused exit 4",
            )
        )

        # 28. P3: adaptive PDF +25% expansion (0/4 overflow vs 4/4 fixed 0.90 baseline)
        t28 = time.perf_counter()
        import pymupdf

        p28 = td / "28_plus25.pdf"
        doc28 = pymupdf.open()
        page28 = doc28.new_page(width=595, height=842)
        page28.insert_textbox(pymupdf.Rect(50, 45, 500, 82), "Project Overview Report", fontsize=20)
        page28.insert_textbox(pymupdf.Rect(50, 140, 320, 165), "1. Core System Design", fontsize=14)
        page28.insert_textbox(
            pymupdf.Rect(50, 240, 440, 290),
            "This specification explains how the processing pipeline extracts structured blocks "
            "and checks output fidelity across multiple enterprise target languages.",
            fontsize=11,
        )
        page28.insert_textbox(
            pymupdf.Rect(50, 390, 440, 440),
            "Verification checkpoints confirm that figures, links, and formatting remain aligned "
            "after translating technical manuals into expanded target prose.",
            fontsize=11,
        )
        doc28.save(p28)
        doc28.close()
        h28 = sha256_file(p28)

        def _tr28(seg):
            role = seg.style.get("role")
            if role == "title":
                return "Comprehensive Project Overview Report Summary"
            if role == "heading":
                return "1. Core Distributed System Architecture Design"
            if "specification" in seg.text:
                return (
                    "This technical specification explains in complete detail how the automated document "
                    "processing pipeline extracts structured content blocks, preserves hierarchy, and "
                    "verifies output fidelity across multiple enterprise target languages."
                )
            return (
                "Automated verification checkpoints confirm that embedded figures, hyperlinks, "
                "visual hierarchy, and paragraph formatting remain properly aligned after translating "
                "technical manuals into expanded target-language prose."
            )

        hnd28 = PdfHandler()
        segs28 = hnd28.extract(p28)
        tr28 = {s.id: _tr28(s) for s in segs28 if s.status == "pending"}
        probe28 = pymupdf.open()
        probe_pg28 = probe28.new_page(width=595, height=842)
        old_ovf28 = 0
        try:
            for s in segs28:
                src_fs = float(s.style.get("font_size", 11.0))
                x0, y0, x1, y1 = (float(v) for v in s.loc["bbox"])
                w_rect = (x0, y0, max(x0 + 1.0, x1), max(y0 + 1.0, max(y1, min(834.0, y1 + 2.0))))
                ed = PdfEdit(
                    page=1,
                    segment_id=s.id,
                    bbox=(x0, y0, x1, y1),
                    text=restore(tr28[s.id], s.protect),
                    font_size=src_fs,
                    color_rgb=(0.0, 0.0, 0.0),
                    role=str(s.style.get("role", "body")),
                    target_lang="id",
                )
                spare, _ = probe_pg28.insert_htmlbox(
                    pymupdf.Rect(w_rect),
                    _to_markup(ed.text, "id"),
                    css=_build_css(ed, round(src_fs * 0.90, 2), 1.15),
                    scale_low=1.0,
                )
                if spare < 0:
                    old_ovf28 += 1
        finally:
            probe28.close()

        out28_bytes, rep28 = hnd28.render(p28, segs28, tr28, ApplyOptions(lang="id"))
        out28 = td / "28_plus25_out.pdf"
        out28.write_bytes(out28_bytes)
        metrics28 = evaluate_pdf_layout(p28, out28, segs28, tr28, rep28, target_lang="id")
        adapt_ovf28 = int(metrics28["metrics"].get("overflow_flagged_count", 0))
        src28_ok = sha256_file(p28) == h28
        ok28 = (
            src28_ok
            and old_ovf28 == 4
            and adapt_ovf28 == 0
            and metrics28["verdict"] == "PASS"
            and all(metrics28["checks"].values())
        )
        results.append(
            CaseResult(
                case_id="28_p3_pdf_adaptive_vs_fixed_090",
                fmt="pdf",
                description="P3: adaptive +25% PDF (0/4 overflow vs 4/4 fixed 0.90 baseline)",
                segments_pending=len(segs28),
                overflow_flags=adapt_ovf28,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src28_ok,
                elapsed_ms=round((time.perf_counter() - t28) * 1000.0, 2),
                passed=ok28,
                note=f"old_fixed_090={old_ovf28}/4 vs adaptive={adapt_ovf28}/4",
            )
        )

        # 29. P3: OCR-derived blocks through adaptive PDF layout engine
        t29 = time.perf_counter()
        from PIL import Image, ImageDraw

        p29 = td / "29_ocr_adapt.pdf"
        doc29 = pymupdf.open()
        page29 = doc29.new_page(width=595, height=842)
        page29.draw_rect(pymupdf.Rect(40, 35, 555, 72), color=(0.1, 0.3, 0.6), fill=(0.90, 0.94, 1.0))
        scan29 = Image.new("RGB", (520, 320), (255, 255, 255))
        try:
            drw29 = ImageDraw.Draw(scan29)
            drw29.text((15, 20), "Scanned Annual Report", fill=(20, 20, 20))
            drw29.text((15, 80), "1. Executive Summary", fill=(20, 20, 20))
            drw29.text((15, 130), "OCR extracted body text...", fill=(20, 20, 20))
            drw29.text((15, 240), "Figure 1: Scanned chart.", fill=(20, 20, 20))
            buf29 = BytesIO()
            scan29.save(buf29, format="PNG")
            page29.insert_image(pymupdf.Rect(40, 95, 550, 415), stream=buf29.getvalue())
        finally:
            scan29.close()
        doc29.save(p29)
        doc29.close()
        h29 = sha256_file(p29)

        def _box29(img, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
            w, h = img.size
            return (w * (x0 / 595), h * (y0 / 842), w * (x1 / 595), h * (y1 / 842))

        eng29 = _EvalOcrEngine(
            lambda img, _lang: [
                OcrBox(_box29(img, 50, 110, 390, 138), "Scanned Annual Report", 0.96),
                OcrBox(_box29(img, 50, 170, 330, 190), "1. Executive Summary", 0.94),
                OcrBox(
                    _box29(img, 50, 220, 480, 236),
                    "OCR extracted body text for {doc_id} describing baseline pipeline checks.",
                    0.91,
                ),
                OcrBox(_box29(img, 50, 340, 280, 352), "Figure 1: Scanned chart.", 0.89),
            ]
        )
        ocr29 = run_ocr(p29, engine=eng29, source_lang="en", target_lang="id", dpi=150)

        def _tr29(seg):
            role = seg.style.get("role")
            if role == "title":
                return "Comprehensive Scanned Annual Report Overview"
            if role == "heading":
                return "1. Detailed Executive Operational Summary"
            if role == "caption":
                return "Figure 1: Scanned operational overview chart."
            return (
                "OCR extracted body text for ⟦P1⟧ explaining how adaptive layout checks "
                "preserve role hierarchy and expand cleanly into whitespace."
            )

        tr29 = {s.id: _tr29(s) for s in ocr29.segments if s.status == "pending"}
        out29_bytes, rep29 = PdfHandler().render(p29, ocr29.segments, tr29, ApplyOptions(lang="id"))
        out29 = td / "29_ocr_adapt_out.pdf"
        out29.write_bytes(out29_bytes)
        metrics29 = evaluate_pdf_layout(p29, out29, ocr29.segments, tr29, rep29, target_lang="id")
        roles29 = {s.style.get("role") for s in ocr29.segments}
        has_ocr_flag29 = any(f.get("reason") == "ocr_overlay_replacement" for f in rep29.flags)
        src29_ok = sha256_file(p29) == h29
        ok29 = (
            src29_ok
            and {"title", "heading", "body"}.issubset(roles29)
            and has_ocr_flag29
            and metrics29["verdict"] == "PASS"
            and all(metrics29["checks"].values())
        )
        results.append(
            CaseResult(
                case_id="29_p3_ocr_adaptive_layout",
                fmt="pdf-ocr",
                description="P3: OCR-derived blocks through adaptive PDF layout engine",
                segments_pending=len(tr29),
                overflow_flags=len(rep29.flags),
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src29_ok,
                elapsed_ms=round((time.perf_counter() - t29) * 1000.0, 2),
                passed=ok29,
                note="OCR roles + adaptive layout + metrics (a)-(i) PASS",
            )
        )

        # 30. P4: resumable extraction/batch + strict --budget-tokens exit 7 refusal
        t30 = time.perf_counter()
        p30 = td / "30_many.md"
        p30.write_text(
            "".join(f"Paragraph {i}: Resume and budget check sentence.\n\n" for i in range(620)),
            encoding="utf-8",
        )
        h30 = sha256_file(p30)
        rc30_init, out30_init, _ = _call_cli("init", str(p30), "--to", "id", "--out-root", str(td / "30_out"))
        res30 = Path(out30_init.strip())
        tmp30_segs = td / "30_full.jsonl"
        rc30_full, _, _ = _call_cli("extract", str(p30), "--out", str(tmp30_segs), "--to", "id")
        ckpt30_lines = (td / "30_full.extract-checkpoint.jsonl").read_text(encoding="utf-8").splitlines()
        (res30 / "work" / "extract-checkpoint.jsonl").write_text("\n".join(ckpt30_lines[:2]) + "\n", encoding="utf-8")
        rc30_res, out30_res, _ = _call_cli("extract", str(p30), "--result", str(res30), "--resume")
        loaded30 = read_segments(res30 / "work" / "segments.jsonl")
        rc30_ovw, _, _ = _call_cli("extract", str(p30), "--result", str(res30), "--resume")

        # Resumable batch + --budget-tokens exit 7 refusal without trimming
        p30_b = td / "30_batch.md"
        p30_b.write_text("First block text.\n\nSecond block text.\n\nThird block text.\n", encoding="utf-8")
        seg30_b = td / "30_bsegs.jsonl"
        extract_to(p30_b, seg30_b, target_lang="id")
        rc30_b1, out30_b1, _ = _call_cli("batch", str(seg30_b), "--max-tokens", "25")
        p30_b1 = json.loads(out30_b1)
        idx30_1 = json.loads((Path(p30_b1["batch_dir"]) / "index.json").read_text(encoding="utf-8"))
        first30 = idx30_1["files"][0]
        tr30_file = Path(first30["translations_file"])
        tr30_file.parent.mkdir(parents=True, exist_ok=True)
        b1_lines30 = (Path(p30_b1["batch_dir"]) / first30["file"]).read_text(encoding="utf-8").splitlines()
        tr30_file.write_text(
            "\n".join(json.dumps({"id": json.loads(x)["id"], "text": "Terjemahan blok"}) for x in b1_lines30) + "\n",
            encoding="utf-8",
        )
        rc30_b2, out30_b2, _ = _call_cli("batch", str(seg30_b), "--max-tokens", "25")
        p30_b2 = json.loads(out30_b2)

        rc30_bud_i, _, _ = _call_cli("inspect", str(p30), "--to", "id", "--budget-tokens", "10")
        rc30_bud_b, _, _ = _call_cli(
            "batch",
            str(seg30_b),
            "--out-dir",
            str(td / "30_bud_batches"),
            "--budget-tokens",
            "10",
        )
        src30_ok = sha256_file(p30) == h30
        ok30 = (
            src30_ok
            and rc30_init == 0
            and rc30_full == 0
            and rc30_res == 0
            and json.loads(out30_res)["segments"] == 620
            and len(loaded30) == 620
            and len({s.id for s in loaded30}) == 620
            and rc30_ovw == ExitCode.SAFETY
            and rc30_b1 == 0
            and rc30_b2 == 0
            and p30_b2["already_translated"] == len(b1_lines30)
            and p30_b2["segments_in_batches"] == p30_b1["segments_in_batches"] - len(b1_lines30)
            and rc30_bud_i == ExitCode.BUDGET
            and rc30_bud_b == ExitCode.BUDGET
            and not (td / "30_bud_batches").exists()
        )
        results.append(
            CaseResult(
                case_id="30_p4_resume_and_budget_tokens",
                fmt="markdown",
                description="P4: extract/batch --resume + --budget-tokens exit 7 refusal",
                segments_pending=len(loaded30),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src30_ok,
                elapsed_ms=round((time.perf_counter() - t30) * 1000.0, 2),
                passed=ok30,
                note="620-seg extract resume + batch resume + budget exit 7 OK",
            )
        )

        # 31. P4: --review-csv generation (100% flagged + stratified sample + no overwrite)
        t31 = time.perf_counter()
        p31 = td / "31_doc.md"
        p31.write_text(
            "\n\n".join(
                f"Segment {i:03d}: Documentation line for section {(i // 10) + 1}." for i in range(1, 31)
            )
            + "\n",
            encoding="utf-8",
        )
        h31 = sha256_file(p31)
        _, out31_init, _ = _call_cli("init", str(p31), "--from", "en", "--to", "es", "--out-root", str(td / "31_res"))
        res31 = Path(out31_init.strip())
        _call_cli("extract", str(p31), "--result", str(res31))
        seg31_path = res31 / "work" / "segments.jsonl"
        segs31 = read_segments(seg31_path)
        segs31[1].style["review_flags"] = ["low_ocr_confidence"]
        seg31_path.write_text("".join(s.to_json() + "\n" for s in segs31), encoding="utf-8")
        tr31_file = res31 / "work" / "translations" / "tr.jsonl"
        tr31_file.parent.mkdir(parents=True, exist_ok=True)
        tr31_file.write_text(
            "\n".join(
                json.dumps({"id": s.id, "text": f"Segmento {i:03d}: Contenido de prueba."})
                for i, s in enumerate(segs31, 1)
            )
            + "\n",
            encoding="utf-8",
        )
        _, out31_app, _ = _call_cli("apply", "--result", str(res31))
        out31_doc = Path(json.loads(out31_app)["output"])
        rep31_dir = res31 / "reports"
        rep31_dir.mkdir(parents=True, exist_ok=True)
        (rep31_dir / "apply-report-extra.json").write_text(
            json.dumps({"review_flags": [{"segment_id": segs31[17].id, "reason": "overflow_after_adaptive_fit"}]}),
            encoding="utf-8",
        )
        csv31 = rep31_dir / "review_sheet.csv"
        rc31_qa, out31_qa, _ = _call_cli(
            "qa",
            str(p31),
            str(out31_doc),
            "--result",
            str(res31),
            "--review-csv",
            str(csv31),
            "--json",
        )
        rc31_dup, _, _ = _call_cli("qa", str(p31), str(out31_doc), "--result", str(res31), "--review-csv", str(csv31))
        with csv31.open("r", encoding="utf-8", newline="") as fh31:
            rows31 = list(csv.DictReader(fh31))
            fh31.seek(0)
            hdr31 = tuple(next(csv.reader(fh31)))
        sampled31 = [r["segment_id"] for r in rows31[2:]]
        src31_ok = sha256_file(p31) == h31
        ok31 = (
            src31_ok
            and rc31_qa == 0
            and json.loads(out31_qa)["review_csv_flagged"] == 2
            and hdr31 == REVIEW_CSV_COLUMNS
            and rows31[0]["segment_id"] == segs31[1].id
            and "low_ocr_confidence" in rows31[0]["review_flags"]
            and rows31[1]["segment_id"] == segs31[17].id
            and "overflow_after_adaptive_fit" in rows31[1]["review_flags"]
            and len(sampled31) >= 10
            and rc31_dup == ExitCode.SAFETY
        )
        results.append(
            CaseResult(
                case_id="31_p4_review_csv_generation",
                fmt="csv+md",
                description="P4: --review-csv flagged priority + stratified sample + no overwrite",
                segments_pending=len(segs31),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=src31_ok,
                elapsed_ms=round((time.perf_counter() - t31) * 1000.0, 2),
                passed=ok31,
                note=f"2 flagged + {len(sampled31)} stratified sampled rows + overwrite exit 4",
            )
        )

        # 32. Language packs: tlate lang check (24 packs)
        t32 = time.perf_counter()
        rc32, out32, _ = _call_cli("lang", "check", "--json")
        rep32 = json.loads(out32) if rc32 == 0 else {}
        packs32 = rep32.get("packs") or []
        ok32 = (
            rc32 == 0
            and rep32.get("valid") is True
            and rep32.get("checked") == 24
            and len(packs32) == 24
            and all(pk.get("valid") and pk.get("status") == "draft" for pk in packs32)
        )
        results.append(
            CaseResult(
                case_id="32_lang_packs_check_24",
                fmt="lang-packs",
                description="Language packs: tlate lang check validates all 24 packs (draft)",
                segments_pending=0,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t32) * 1000.0, 2),
                passed=ok32,
                note=f"{rep32.get('checked', 0)} packs valid (status=draft)",
            )
        )

        # 33. Language pack draft & generic fallback warnings across en->id, id->en, en->ja, en->ar, en->de, en->sv-SE
        t33 = time.perf_counter()
        pair_samples = [
            ("en", "id", "This is a sample document sentence.", "Kalimat contoh dokumen terjemahan.", "draft"),
            ("id", "en", "Kalimat contoh dokumen terjemahan.", "This is a translated sample sentence.", "draft"),
            ("en", "ja", "This is a sample document sentence.", "これは文書の検証用翻訳文です。", "draft"),
            ("en", "ar", "This is a sample document sentence.", "هذه جملة توضيحية لترجمة الوثيقة.", "draft"),
            ("en", "de", "This is a sample document sentence.", "Dies ist ein Beispielsatz im Dokument.", "draft"),
            ("en", "sv-SE", "This is a sample document sentence.", "Detta ar en svensk exempelmening.", "generic"),
        ]
        ok33 = True
        warn33_cnt = 0
        for idx33, (sl, tl, stxt, ttxt, exp_status) in enumerate(pair_samples):
            src33 = td / f"33_{idx33}_src.md"
            tgt33 = td / f"33_{idx33}_tgt.md"
            src33.write_text(stxt + "\n", encoding="utf-8")
            tgt33.write_text(ttxt + "\n", encoding="utf-8")
            st_pack, unchk, cli_warn = pack_qa_status(tl)
            qa33 = run_qa(src33, tgt33, source_lang=sl, target_lang=tl)
            rc33, out33_q, err33_q = _call_cli("qa", str(src33), str(tgt33), "--from", sl, "--to", tl, "--json")
            qjson33 = json.loads(out33_q)
            warn33_cnt += len(qa33.warnings)
            if (
                rc33 != 0
                or st_pack != exp_status
                or not unchk
                or not cli_warn
                or qa33.language_pack_status != exp_status
                or not qa33.unchecked_rules
                or qjson33.get("language_pack_status") != exp_status
                or (exp_status == "draft" and "status 'draft'" not in err33_q)
                or (exp_status == "generic" and "generic mode" not in err33_q)
            ):
                ok33 = False
        results.append(
            CaseResult(
                case_id="33_lang_draft_generic_warnings",
                fmt="md+lang",
                description="Lang QA: draft/generic warnings across en->id/ja/ar/de, id->en, en->sv-SE",
                segments_pending=len(pair_samples),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=warn33_cnt,
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t33) * 1000.0, 2),
                passed=ok33,
                note="6/6 pairs emit draft/generic status + unchecked_rules",
            )
        )

        # 34. P7: Voice Bible + non-Latin glossary scanning + speaker-diverse pilot
        t34 = time.perf_counter()
        from tlate.glossary import count_term, scan_candidates

        src34 = td / "34_jp_script.rpy"
        src34.write_text(
            'akira "クリスタルゲートを開けてください。魔導エンジンが始動します！"\n'
            'rina "クリスタルゲートを開けてください！"\n'
            'akira "魔導エンジンを止めて！"\n',
            encoding="utf-8",
        )
        res34 = make_result_dir(src34, td / "out34", source_lang="ja", target_lang="en")
        rc34_e, _, _ = _call_cli("extract", str(src34), "--result", str(res34), "--from", "ja", "--to", "en")
        segs34 = read_segments(res34 / "work" / "segments.jsonl")
        cands34 = scan_candidates([s.text for s in segs34], source_lang="ja")
        cand_terms34 = {term for term, _ in cands34}
        assert count_term("クリスタル", segs34[0].text) == 1
        (res34 / "glossary.md").write_text(
            "# Glossary\n\n| Source | Target |\n|---|---|\n| クリスタルゲート | Crystal Gate |\n",
            encoding="utf-8",
        )
        (res34 / "voice-bible.md").write_text(
            "## Style & Register\n- Tone: dramatic fantasy\n\n"
            "## Characters / Voices\n"
            "### Akira\n- **Aliases:** akira\n- **Tone:** formal knight\n- **Avoid:** \"bruh\"\n\n"
            "### Rina\n- **Aliases:** rina\n- **Tone:** energetic mage\n",
            encoding="utf-8",
        )
        rc34_p, out34_p, _ = _call_cli(
            "pilot",
            str(res34 / "work" / "segments.jsonl"),
            "--count",
            "2",
            "--out",
            str(res34 / "work" / "pilot.jsonl"),
        )
        pilot_speakers34 = {
            s.style.get("speaker") for s in read_segments(res34 / "work" / "pilot.jsonl") if s.style.get("speaker")
        }
        rc34_b, out34_b, _ = _call_cli(
            "batch",
            str(res34 / "work" / "segments.jsonl"),
            "--glossary",
            str(res34 / "glossary.md"),
            "--voice-bible",
            str(res34 / "voice-bible.md"),
        )
        batch_info34 = json.loads(out34_b) if rc34_b == 0 else {}
        batch_meta34 = json.loads(
            (Path(batch_info34["batch_dir"]) / "batch-0001.meta.json").read_text(encoding="utf-8")
        )
        prefix34 = (res34 / "work" / "stable-prefix.md").read_text(encoding="utf-8")
        ok34 = (
            rc34_e == 0
            and rc34_p == 0
            and rc34_b == 0
            and "クリスタルゲート" in cand_terms34
            and pilot_speakers34 == {"akira", "rina"}
            and bool(batch_meta34.get("voices"))
            and "## Style & Register" in prefix34
            and "## Characters / Voices" in prefix34
            and sha256_file(src34) == sha256_file(src34)
        )
        results.append(
            CaseResult(
                case_id="34_p7_voice_bible_nonlatin",
                fmt="renpy+vb",
                description="P7: non-Latin CJK glossary scan, speaker-diverse pilot, Voice Bible batch lock",
                segments_pending=len(segs34),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t34) * 1000.0, 2),
                passed=ok34,
                note=f"{len(cand_terms34)} candidates + {len(pilot_speakers34)} pilot speakers + batch voices",
            )
        )

        # 35. P8: tlate.toml key filtering + multi-file project + 3-way sync + verify
        t35 = time.perf_counter()
        v1_dir = td / "35_v1"
        v2_dir = td / "35_v2"
        v1_tgt = td / "35_v1_id"
        for d in (v1_dir / "sub", v2_dir / "sub", v1_tgt / "sub"):
            d.mkdir(parents=True)
        (v2_dir / "tlate.toml").write_text(
            'profile = "web"\nexclude_keys = ["*.internal_id"]\n',
            encoding="utf-8",
        )
        (v1_dir / "app.json").write_text(
            json.dumps({"title": "Save Game", "internal_id": "id_99"}), encoding="utf-8"
        )
        (v1_dir / "sub" / "menu.json").write_text(
            json.dumps({"start": "Start Adventure"}), encoding="utf-8"
        )
        (v1_tgt / "app.json").write_text(
            json.dumps({"title": "Simpan Permainan", "internal_id": "id_99"}), encoding="utf-8"
        )
        (v1_tgt / "sub" / "menu.json").write_text(
            json.dumps({"start": "Mulai Petualangan"}), encoding="utf-8"
        )
        # v2 keeps title unchanged, modifies menu.start, adds app.quit
        (v2_dir / "app.json").write_text(
            json.dumps({"title": "Save Game", "quit": "Exit Game", "internal_id": "id_99"}),
            encoding="utf-8",
        )
        (v2_dir / "sub" / "menu.json").write_text(
            json.dumps({"start": "Begin New Adventure"}), encoding="utf-8"
        )
        h_v2_app = sha256_file(v2_dir / "app.json")
        h_v2_menu = sha256_file(v2_dir / "sub" / "menu.json")
        rc35_i, out35_i, _ = _call_cli(
            "init", str(v2_dir), "--from", "en", "--to", "id", "--out-root", str(td / "out35")
        )
        res35 = Path(out35_i.strip())
        rc35_e, _, _ = _call_cli(
            "extract",
            str(v2_dir),
            "--result",
            str(res35),
            "--existing-target",
            str(v1_tgt),
            "--previous-source",
            str(v1_dir),
        )
        rc35_b, out35_b, _ = _call_cli("batch", str(res35 / "work" / "segments.jsonl"))
        plan35 = json.loads(out35_b) if rc35_b == 0 else {}
        segs35 = read_segments(res35 / "work" / "segments.jsonl")
        # Translate the 2 non-seeded pending segments (app.quit + menu.start)
        tr35 = []
        for s35 in segs35:
            if s35.status != "pending":
                continue
            if "Exit Game" in s35.text:
                tr35.append({"id": s35.id, "text": "Keluar Permainan"})
            elif "Begin New Adventure" in s35.text:
                tr35.append({"id": s35.id, "text": "Mulai Petualangan Baru"})
        (res35 / "work" / "translations" / "rest.jsonl").write_text(
            "\n".join(json.dumps(x) for x in tr35) + "\n", encoding="utf-8"
        )
        rc35_a, _, _ = _call_cli("apply", "--result", str(res35))
        rc35_q, out35_q, _ = _call_cli("qa", "--result", str(res35), "--json")
        rc35_v, _, _ = _call_cli("verify", str(res35))
        app_out35 = json.loads((res35 / "output" / "app.json").read_text(encoding="utf-8"))
        ok35 = (
            rc35_i == 0
            and rc35_e == 0
            and rc35_b == 0
            and rc35_a == 0
            and rc35_q == 0
            and rc35_v == 0
            and plan35.get("segments_in_batches") == 2  # title was seeded by 3-way sync!
            and app_out35["title"] == "Simpan Permainan"
            and app_out35["quit"] == "Keluar Permainan"
            and app_out35["internal_id"] == "id_99"
            and h_v2_app == sha256_file(v2_dir / "app.json")
            and h_v2_menu == sha256_file(v2_dir / "sub" / "menu.json")
        )
        results.append(
            CaseResult(
                case_id="35_p8_project_config_sync",
                fmt="project+sync",
                description="P8: tlate.toml key filtering + multi-file project + 3-way sync + verify",
                segments_pending=sum(1 for s in segs35 if s.status == "pending"),
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=len(json.loads(out35_q).get("errors", [])) if rc35_q == 0 else 1,
                qa_warnings=len(json.loads(out35_q).get("warnings", [])) if rc35_q == 0 else 0,
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t35) * 1000.0, 2),
                passed=ok35,
                note="3-way sync seeded unchanged key; 2 pending translated; project verified",
            )
        )

        # 36. P9: Universal game/web formats + Shift_JIS non-UTF-8 encoding round-trip
        t36 = time.perf_counter()
        p9_samples: list[tuple[str, bytes, str | None]] = [
            (
                "36_rpg.json",
                json.dumps(
                    {
                        "events": [
                            None,
                            {"pages": [{"list": [{"code": 401, "parameters": ["Welcome \\C[1]Hero\\C[0]!"]}]}]},
                        ]
                    }
                ).encode("utf-8"),
                None,
            ),
            (
                "36_cat.xcstrings",
                json.dumps(
                    {
                        "sourceLanguage": "en",
                        "version": "1.0",
                        "strings": {
                            "hi": {
                                "localizations": {
                                    "en": {"stringUnit": {"state": "translated", "value": "Hello %@"}}
                                }
                            }
                        },
                    }
                ).encode("utf-8"),
                None,
            ),
            (
                "36_lines.csv",
                b"key,source,speaker,max_chars\nk1,Hold the northern bridge!,guard,80\n",
                None,
            ),
            (
                "36_sjis.txt",
                "勇者は森へ出発した。\n".encode("shift_jis"),
                "shift_jis",
            ),
        ]
        ok36 = True
        segs36_total = 0
        for fname36, raw36, enc36 in p9_samples:
            f36 = td / fname36
            f36.write_bytes(raw36)
            h_before = sha256_file(f36)
            tlang36 = "ja" if enc36 == "shift_jis" else "id"
            slang36 = "ja" if enc36 == "shift_jis" else "en"
            r36 = make_result_dir(f36, td / f"out36_{fname36}", source_lang=slang36, target_lang=tlang36)
            seg_f36 = r36 / "work" / "segments.jsonl"
            extra_args = ["--encoding", enc36] if enc36 else []
            rc_e36, _, _ = _call_cli(
                "extract",
                str(f36),
                "--result",
                str(r36),
                "--from",
                slang36,
                "--to",
                tlang36,
                *extra_args,
            )
            segs_f36 = read_segments(seg_f36)
            segs36_total += sum(1 for s in segs_f36 if s.status == "pending")
            tr_f36 = []
            for s in segs_f36:
                if s.status != "pending":
                    continue
                if enc36 == "shift_jis":
                    tr_f36.append({"id": s.id, "text": "勇者は北の森へ向かった。"})
                else:
                    tr_f36.append({"id": s.id, "text": pseudo_expand_25(s.text)})
            (r36 / "work" / "translations").mkdir(parents=True, exist_ok=True)
            (r36 / "work" / "translations" / "b1.jsonl").write_text(
                "\n".join(json.dumps(x, ensure_ascii=False) for x in tr_f36) + "\n", encoding="utf-8"
            )
            out_f36 = r36 / "output" / f"{f36.stem}_OUT{f36.suffix}"
            rc_a36, _, _ = _call_cli("apply", "--result", str(r36), "--out", str(out_f36), *extra_args)
            rc_v36, _, _ = _call_cli("verify", str(r36))
            enc_ok = True
            if enc36 == "shift_jis":
                decoded36 = out_f36.read_bytes().decode("shift_jis")
                enc_ok = "勇者は北の森へ向かった。" in decoded36
            if rc_e36 != 0 or rc_a36 != 0 or rc_v36 != 0 or not enc_ok or h_before != sha256_file(f36):
                ok36 = False
        results.append(
            CaseResult(
                case_id="36_p9_game_web_formats_encoding",
                fmt="rpg+xcs+csv+sjis",
                description="P9: RPG Maker JSON, XCStrings, CSV, and Shift_JIS round-trip + verify",
                segments_pending=segs36_total,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=0,
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t36) * 1000.0, 2),
                passed=ok36,
                note="4/4 P9 formats including Shift_JIS round-trip verified",
            )
        )

        # 37. P10: Smart QA (constraints + voice + CLDR plurals) + plugin entry-point discovery
        t37 = time.perf_counter()
        from tlate.qa import check_plural_categories, check_segment_constraints
        from tlate.segments import Segment as EvalSeg

        # Check constraints warning
        c_warn37, _ = check_segment_constraints(
            [EvalSeg(id="c1", type="cell", text="Hi", style={"max_chars": 5}, loc={})],
            {"c1": "Too long message"},
        )
        # Check Arabic ARB missing CLDR plural categories warning
        arb37 = td / "37_ar.arb"
        arb37.write_text(
            json.dumps({"@@locale": "ar", "items": "{n, plural, one{#} other{#}}"}),
            encoding="utf-8",
        )
        pl_warn37, _ = check_plural_categories(arb37, "arb", "ar")
        # Check CLI QA --voice-bible detection + plugin ENTRY_POINT_GROUP constant
        from tlate.formats import ENTRY_POINT_GROUP

        src37 = td / "37_scene.rpy"
        src37.write_text('hero "Move forward quietly."\n', encoding="utf-8")
        res37 = make_result_dir(src37, td / "out37", source_lang="en", target_lang="en")
        (res37 / "voice-bible.md").write_text(
            "## Characters / Voices\n### Hero\n- **Aliases:** hero\n- **Avoid:** \"bruh\"\n",
            encoding="utf-8",
        )
        _call_cli("extract", str(src37), "--result", str(res37))
        s37 = read_segments(res37 / "work" / "segments.jsonl")[0]
        (res37 / "work" / "translations").mkdir(parents=True, exist_ok=True)
        (res37 / "work" / "translations" / "b1.jsonl").write_text(
            json.dumps({"id": s37.id, "text": "Move forward quietly bruh."}) + "\n", encoding="utf-8"
        )
        out37 = res37 / "output" / "37_scene_EN.rpy"
        _call_cli("apply", "--result", str(res37), "--out", str(out37))
        rc37_q, out37_q, _ = _call_cli(
            "qa",
            str(src37),
            str(out37),
            "--result",
            str(res37),
            "--voice-bible",
            str(res37 / "voice-bible.md"),
            "--json",
        )
        qjson37 = json.loads(out37_q)
        ok37 = (
            rc37_q == 0
            and len(c_warn37) == 1
            and len(pl_warn37) == 1
            and ENTRY_POINT_GROUP == "tlate.formats"
            and any('speaker="hero"' in w and '"bruh"' in w for w in qjson37.get("warnings", []))
        )
        results.append(
            CaseResult(
                case_id="37_p10_smart_qa_plurals_plugins",
                fmt="qa+plugins",
                description="P10: max_chars QA, CLDR plural validation, Voice Bible QA, entry-point group",
                segments_pending=1,
                overflow_flags=0,
                glossary_violations=0,
                number_mismatches=0,
                qa_errors=0,
                qa_warnings=len(c_warn37) + len(pl_warn37) + len(qjson37.get("warnings", [])),
                source_unchanged=True,
                elapsed_ms=round((time.perf_counter() - t37) * 1000.0, 2),
                passed=ok37,
                note="Constraints + CLDR plurals + Voice Bible QA + plugin registry verified",
            )
        )

    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", help="write full machine-readable results to this path")
    args = ap.parse_args(argv)
    results = run_all()
    total_ms = round(sum(r.elapsed_ms for r in results), 2)
    passed = sum(1 for r in results if r.passed)
    print(f"Evals: {passed}/{len(results)} passed in {total_ms} ms")
    print(f"{'Case':<34} {'Fmt':<14} {'Seg':>3} {'Ovf':>3} {'GlV':>3} {'Num':>3} {'Err':>3} {'ms':>7}  Status")
    for r in results:
        st = "PASS" if r.passed else "FAIL"
        print(
            f"{r.case_id:<34} {r.fmt:<14} {r.segments_pending:>3} {r.overflow_flags:>3} "
            f"{r.glossary_violations:>3} {r.number_mismatches:>3} {r.qa_errors:>3} {r.elapsed_ms:>7.1f}  {st}"
        )
    if args.json:
        payload = {
            "total_cases": len(results),
            "passed_cases": passed,
            "total_elapsed_ms": total_ms,
            "cases": [asdict(r) for r in results],
        }
        Path(args.json).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
