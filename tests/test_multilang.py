"""Multi-language support tests: registry, CLI --from/--to, formats, QA, glossary, and backward compatibility."""

import json
import re
import zipfile
from pathlib import Path

import pytest
from helpers import FIXTURES, cli, pseudo, run_roundtrip
from ooxml_fixtures import write_docx, write_pptx

from tlate.errors import UsageError
from tlate.formats.base import ApplyOptions
from tlate.glossary import parse_glossary
from tlate.languages import (
    expansion_bounds,
    has_rtl_chars,
    lang_file_tag,
    normalize_lang,
    output_token_ratio,
    profile_for,
)
from tlate.memory import TranslationMemory, plan_batches
from tlate.pipeline import apply_translations, extract_to
from tlate.qa import run_qa
from tlate.segments import Segment, read_meta, read_segments


def _make_docx(path: Path) -> Path:
    return write_docx(path, paragraphs=["Welcome {user} to the project documentation."])


def _make_pptx(path: Path) -> Path:
    return write_pptx(
        path,
        slides=[{"title": "Quarterly Review", "body": ["Welcome {team} to the meeting."]}],
    )


def _make_epub(path: Path) -> Path:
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
            "<dc:title>Demo</dc:title><dc:language>en</dc:language>"
            "</metadata>"
            '<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
            "<head><title>Chapter One</title></head>"
            "<body><p>Hello world from the book.</p></body></html>",
        )
    return path


def test_language_registry_normalization_and_ratios():
    assert normalize_lang("id") == "id"
    assert normalize_lang("EN") == "en"
    assert normalize_lang("pt_br") == "pt-BR"
    assert normalize_lang("zh_hans") == "zh-Hans"
    assert normalize_lang("ZH-HANT") == "zh-Hant"
    assert normalize_lang("auto", allow_auto=True) == "auto"

    with pytest.raises(UsageError):
        normalize_lang("auto")
    with pytest.raises(UsageError):
        normalize_lang("")
    with pytest.raises(UsageError):
        normalize_lang("invalid-lang")

    assert lang_file_tag("id") == "ID"
    assert lang_file_tag("en") == "EN"
    assert lang_file_tag("ja") == "JA"
    assert lang_file_tag("ar") == "AR"
    assert lang_file_tag("pt-BR") == "PT-BR"
    assert lang_file_tag("zh-Hans") == "ZH-HANS"

    assert expansion_bounds("en", "id") == (0.75, 1.60)
    assert expansion_bounds("auto", "id") == (0.75, 1.60)
    assert output_token_ratio("en", "id") == 1.25
    assert output_token_ratio("auto", "id") == 1.25

    fallback = profile_for("sv-SE")
    assert fallback.code == "sv-SE" and fallback.script == "latin" and not fallback.rtl
    rtl_fallback = profile_for("ks-Arab")
    assert rtl_fallback.rtl is True and rtl_fallback.script == "arabic"

    assert has_rtl_chars("مرحبا بكم")
    assert has_rtl_chars("שלום")
    assert not has_rtl_chars("Hello world")


def test_en_to_id_explicit_to_flow(tmp_path):
    src = tmp_path / "doc.md"
    src.write_text("# Title\n\nThis is a sample English paragraph for translation.\n", encoding="utf-8")

    r = cli("init", src, "--to", "id", "--out-root", tmp_path / "out")
    assert r.returncode == 0, r.stderr
    res_dir = Path(r.stdout.strip())
    assert "_ID_" in res_dir.name
    manifest = json.loads((res_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["source_language"] == "auto"
    assert manifest["target_language"] == "id"

    assert cli("extract", src, "--result", res_dir).returncode == 0
    segs = read_segments(res_dir / "work/segments.jsonl")
    meta = read_meta(res_dir / "work/segments.jsonl")
    assert meta["source_language"] == "auto" and meta["target_language"] == "id"
    assert all(s.source_lang == "auto" and s.target_lang == "id" for s in segs)

    tr_dir = res_dir / "work/translations"
    tr_dir.mkdir(parents=True)
    tr_lines = [
        json.dumps({"id": s.id, "text": "Judul" if i == 0 else "Contoh paragraf berbahasa Indonesia."})
        for i, s in enumerate(segs)
    ]
    (tr_dir / "t.jsonl").write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

    r = cli("apply", "--result", res_dir)
    assert r.returncode == 0, r.stderr
    out_file = Path(json.loads(r.stdout)["output"])
    assert out_file.name == "doc_ID.md"

    # Legacy segment JSON without source_lang / target_lang remains readable
    legacy_seg = Segment.from_dict({"id": "s1", "type": "p", "text": "Hello"})
    assert legacy_seg.source_lang is None and legacy_seg.target_lang is None
    assert "source_lang" not in json.loads(legacy_seg.to_json())


def test_id_to_en_end_to_end_formats_and_qa(tmp_path):
    src = tmp_path / "panduan.md"
    fixture_lines = (FIXTURES / "sample_id.md").read_text(encoding="utf-8").strip().splitlines()
    leftover_id = fixture_lines[-1]
    src.write_text((FIXTURES / "sample_id.md").read_text(encoding="utf-8"), encoding="utf-8")

    r = cli("init", src, "--from", "id", "--to", "en", "--out-root", tmp_path / "res")
    assert r.returncode == 0, r.stderr
    res_dir = Path(r.stdout.strip())
    assert "_EN_" in res_dir.name
    manifest = json.loads((res_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["source_language"] == "id" and manifest["target_language"] == "en"

    assert cli("extract", src, "--result", res_dir).returncode == 0
    segs = read_segments(res_dir / "work/segments.jsonl")
    meta = read_meta(res_dir / "work/segments.jsonl")
    assert meta["source_language"] == "id" and meta["target_language"] == "en"
    assert all(s.source_lang == "id" and s.target_lang == "en" for s in segs)

    r_batch = cli("batch", res_dir / "work/segments.jsonl", "--max-tokens", "500")
    assert r_batch.returncode == 0, r_batch.stderr
    batch_info = json.loads(r_batch.stdout)
    idx = json.loads((Path(batch_info["batch_dir"]) / "index.json").read_text(encoding="utf-8"))
    assert "Translate each line's text into English." in idx["instructions"]

    # Shorter English translation (~0.70 length ratio) + one leftover Indonesian paragraph
    tr_dir = res_dir / "work/translations"
    tr_dir.mkdir(parents=True)
    tr_map = {
        segs[0].id: "User Guide",
        segs[1].id: (
            "This guide explains how our engineering team uses the translation system safely "
            "and consistently every day."
        ),
        segs[2].id: leftover_id,
    }
    (tr_dir / "t.jsonl").write_text(
        "\n".join(json.dumps({"id": k, "text": v}) for k, v in tr_map.items()) + "\n",
        encoding="utf-8",
    )

    r_apply = cli("apply", "--result", res_dir)
    assert r_apply.returncode == 0, r_apply.stderr
    out_file = Path(json.loads(r_apply.stdout)["output"])
    assert out_file.name == "panduan_EN.md"

    qa = run_qa(src, out_file, source_lang="id", target_lang="en")
    assert qa.errors == []
    # Indonesian leftover paragraph should be detected
    assert any(leftover_id[:20] in line for line in qa.leftovers)
    # English translated text must NOT be flagged as English leftover
    assert not any("This guide explains" in line for line in qa.leftovers)
    # Ratio ~0.76 is within id->en expansion bounds (0.60..1.35)
    assert not any("Target/source length ratio" in w for w in qa.warnings)
    md = qa.to_markdown(src, out_file)
    assert "`id` -> `en`" in md

    # OOXML + PO language tags for EN
    docx_src = _make_docx(tmp_path / "doc.docx")
    docx_seg = tmp_path / "dx.jsonl"
    d_segs, _ = extract_to(docx_src, docx_seg, source_lang="id", target_lang="en")
    docx_out = tmp_path / "doc_EN.docx"
    apply_translations(
        docx_src,
        docx_seg,
        {d_segs[0].id: "Welcome ⟦P1⟧ to docs."},
        docx_out,
        options=ApplyOptions(set_lang=True, lang="en", source_lang="id"),
    )
    with zipfile.ZipFile(docx_out) as z:
        assert 'w:val="en-US"' in z.read("word/document.xml").decode("utf-8")

    po_src = FIXTURES / "sample.po"
    po_seg = tmp_path / "po.jsonl"
    p_segs, _ = extract_to(po_src, po_seg, source_lang="id", target_lang="en")
    po_out = tmp_path / "sample_EN.po"
    apply_translations(
        po_src,
        po_seg,
        {s.id: pseudo(s.text) for s in p_segs if s.status == "pending"},
        po_out,
        options=ApplyOptions(set_lang=True, lang="en", source_lang="id"),
    )
    po_txt = po_out.read_text(encoding="utf-8")
    assert "Language: en\\n" in po_txt
    assert "Plural-Forms: nplurals=2; plural=(n != 1);\\n" in po_txt


def test_en_to_ja_cjk_expansion_subtitles_and_tags(tmp_path):
    src = tmp_path / "guide.md"
    src.write_text(
        "This documentation explains every single step required to configure and deploy the application "
        "safely across multiple production servers in your organization without overwriting source files.\n\n"
        "Please verify all configuration settings carefully before running the final deployment script "
        "on any critical production environment today.\n",
        encoding="utf-8",
    )
    tgt = tmp_path / "guide_JA.md"
    tgt.write_text(
        "このドキュメントでは、元のファイルを上書きせずに複数の本番サーバーへ安全に設定・展開する手順を説明します。\n\n"
        "本番環境で最終スクリプトを実行する前に、すべての設定値を慎重に確認してください。\n",
        encoding="utf-8",
    )
    qa = run_qa(src, tgt, source_lang="en", target_lang="ja")
    assert qa.errors == []
    # Compact CJK character ratio (~0.34) must be accepted for en->ja
    assert not any("Target/source length ratio" in w for w in qa.warnings)
    assert any("Length ratio within range" in n for n in qa.notes)
    assert any("no hunspell dictionary" in n for n in qa.notes)

    # Long untranslated ASCII English line in JA output is flagged
    tgt_with_leftover = tmp_path / "guide_JA_leftover.md"
    tgt_with_leftover.write_text(
        "このドキュメントでは手順を説明します。\n\n"
        "This entire English paragraph was accidentally left untranslated in the output file.\n",
        encoding="utf-8",
    )
    qa_left = run_qa(src, tgt_with_leftover, source_lang="en", target_lang="ja")
    assert qa_left.leftovers

    # CJK subtitle limits: 18 chars/line and 12 CPS
    srt_src = FIXTURES / "sample.srt"
    srt_tgt = tmp_path / "ja.srt"
    srt_tgt.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n"
        "これは十八文字を明らかに超えているとても長い日本語の字幕行です。\n\n"
        "2\n00:00:05,000 --> 00:00:08,200\n<i>注:</i> {\\an8}https://example.com。\n\n"
        "3\n00:00:09,000 --> 00:00:11,000\n100%\n",
        encoding="utf-8",
    )
    qa_sub = run_qa(srt_src, srt_tgt, source_lang="en", target_lang="ja")
    assert any("exceed 18 chars/line" in w for w in qa_sub.warnings)
    assert any("reading speed > 12 chars/sec" in w for w in qa_sub.warnings)

    # PPTX + PO + result folder for JA
    r = cli("init", src, "--from", "en", "--to", "ja", "--out-root", tmp_path / "res")
    assert r.returncode == 0, r.stderr
    assert "_JA_" in Path(r.stdout.strip()).name

    pptx_src = _make_pptx(tmp_path / "deck.pptx")
    pptx_seg = tmp_path / "px.jsonl"
    p_segs, _ = extract_to(pptx_src, pptx_seg, source_lang="en", target_lang="ja")
    pptx_out = tmp_path / "deck_JA.pptx"
    apply_translations(
        pptx_src,
        pptx_seg,
        {p_segs[0].id: "四半期レビュー", p_segs[1].id: "会議へようこそ ⟦P1⟧。"},
        pptx_out,
        options=ApplyOptions(set_lang=True, lang="ja", source_lang="en"),
    )
    with zipfile.ZipFile(pptx_out) as z:
        assert 'lang="ja-JP"' in z.read("ppt/slides/slide1.xml").decode("utf-8")


def test_en_to_ar_rtl_tags_and_qa(tmp_path):
    # DOCX: w:val="ar-SA" and w:bidi="ar-SA"
    docx_src = _make_docx(tmp_path / "doc.docx")
    docx_seg = tmp_path / "dx.jsonl"
    d_segs, _ = extract_to(docx_src, docx_seg, source_lang="en", target_lang="ar")
    docx_out = tmp_path / "doc_AR.docx"
    apply_translations(
        docx_src,
        docx_seg,
        {d_segs[0].id: "مرحبا ⟦P1⟧ في وثائق المشروع."},
        docx_out,
        options=ApplyOptions(set_lang=True, lang="ar", source_lang="en"),
    )
    with zipfile.ZipFile(docx_out) as z:
        doc_xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:val="ar-SA"' in doc_xml
        assert 'w:bidi="ar-SA"' in doc_xml

    # HTML: lang="ar" and dir="rtl"
    html_src = FIXTURES / "sample.html"
    _, _, html_out, _ = run_roundtrip(
        html_src,
        tmp_path,
        translate=lambda s: "مرحبا بالعالم " + s.text,
        set_lang=True,
        name="ar_page",
    )
    # Re-run with explicit ar ApplyOptions
    html_seg = tmp_path / "html.jsonl"
    h_segs, _ = extract_to(html_src, html_seg, source_lang="en", target_lang="ar")
    html_ar = tmp_path / "sample_AR.html"
    apply_translations(
        html_src,
        html_seg,
        {s.id: "مرحبا " + s.text for s in h_segs if s.status == "pending"},
        html_ar,
        options=ApplyOptions(set_lang=True, lang="ar", source_lang="en"),
    )
    html_text = html_ar.read_text(encoding="utf-8")
    assert 'lang="ar"' in html_text
    assert 'dir="rtl"' in html_text
    assert html_out.is_file()

    # EPUB: lang="ar" dir="rtl" and <dc:language>ar</dc:language>
    epub_src = _make_epub(tmp_path / "book.epub")
    epub_seg = tmp_path / "ep.jsonl"
    e_segs, _ = extract_to(epub_src, epub_seg, source_lang="en", target_lang="ar")
    epub_ar = tmp_path / "book_AR.epub"
    apply_translations(
        epub_src,
        epub_seg,
        {s.id: "مرحبا بكم في الكتاب." for s in e_segs if s.status == "pending"},
        epub_ar,
        options=ApplyOptions(set_lang=True, lang="ar", source_lang="en"),
    )
    with zipfile.ZipFile(epub_ar) as z:
        opf = z.read("OEBPS/content.opf").decode("utf-8")
        ch1 = z.read("OEBPS/ch1.xhtml").decode("utf-8")
        assert "<dc:language>ar</dc:language>" in opf
        assert 'lang="ar"' in ch1 and 'dir="rtl"' in ch1

    # QA RTL checks
    md_src = tmp_path / "src.md"
    md_src.write_text("Welcome to the system documentation and user manual.\n", encoding="utf-8")
    md_ar = tmp_path / "tgt_ar.md"
    md_ar.write_text("مرحبا بكم في وثائق النظام ودليل المستخدم.\n", encoding="utf-8")
    qa_ar = run_qa(md_src, md_ar, source_lang="en", target_lang="ar")
    assert not any("no RTL characters" in w for w in qa_ar.warnings)
    assert any("RTL/bidi inspection" in n for n in qa_ar.notes)

    md_missing_rtl = tmp_path / "tgt_no_rtl.md"
    md_missing_rtl.write_text("No Arabic characters at all in this output.\n", encoding="utf-8")
    qa_no_rtl = run_qa(md_src, md_missing_rtl, source_lang="en", target_lang="ar")
    assert any("no RTL characters" in w for w in qa_no_rtl.warnings)

    # Unexpected RTL in non-RTL target
    qa_unexpected = run_qa(md_src, md_ar, source_lang="en", target_lang="id")
    assert any("Unexpected RTL characters" in n for n in qa_unexpected.notes)


def test_invalid_language_codes_return_exit_2(tmp_path):
    src = tmp_path / "a.md"
    src.write_text("Hello world.\n", encoding="utf-8")
    tgt = tmp_path / "b.md"
    tgt.write_text("Halo dunia.\n", encoding="utf-8")

    assert cli("init", src, "--to", "invalid-code").returncode == 2
    assert cli("init", src, "--to", "auto").returncode == 2
    assert cli("init", src, "--from", "not_a_lang", "--to", "en").returncode == 2
    assert cli("extract", src, "--out", tmp_path / "s.jsonl", "--to", "bad!").returncode == 2
    assert cli("qa", src, tgt, "--to", "auto").returncode == 2


def test_omitting_to_without_manifest_fails_exit_2(tmp_path):
    src = tmp_path / "a.md"
    src.write_text("Hello world.\n", encoding="utf-8")
    tgt = tmp_path / "b.md"
    tgt.write_text("Hallo Welt.\n", encoding="utf-8")

    assert cli("init", src).returncode == 2
    assert cli("inspect", src).returncode == 2
    assert cli("extract", src, "--out", tmp_path / "s.jsonl").returncode == 2
    assert cli("ocr", src, "--out", tmp_path / "o.jsonl").returncode == 2
    assert cli("qa", src, tgt).returncode == 2
    assert cli("glossary-scan", src).returncode == 2

    with pytest.raises(TypeError):
        from tlate.safety import make_result_dir
        make_result_dir(src, tmp_path / "res")


def test_glossary_multilang_headers_and_plan_batches_ratio(tmp_path):
    gl = tmp_path / "glossary.md"
    gl.write_text(
        "# Glossary\n\n"
        "## Glossary\n"
        "| Source | Target | Notes |\n"
        "|---|---|---|\n"
        "| Interest Curve | 興味曲線 | |\n\n"
        "## Forbidden translations\n"
        "- 利子曲線 → 興味曲線\n\n"
        "## Do not translate\n"
        "- Acme Studio\n\n"
        "## Excluded\n"
        "- Legacy Engine\n",
        encoding="utf-8",
    )
    g = parse_glossary(gl)
    assert g.pairs == [("Interest Curve", "興味曲線")]
    assert g.forbidden == [("利子曲線", "興味曲線")]
    assert g.excluded == ["Acme Studio", "Legacy Engine"]

    src = tmp_path / "g.md"
    src.write_text("Interest Curve appears in Acme Studio docs. Interest Curve again.\n", encoding="utf-8")
    seg_path = tmp_path / "s.jsonl"
    extract_to(src, seg_path, source_lang="en", target_lang="ja")

    r = cli("glossary-scan", seg_path, "--glossary", gl)
    assert r.returncode == 0, r.stderr
    assert "| EN | JA | occurrences |" in r.stdout

    segs = [Segment(id="s1", type="p", text="word " * 40)]
    p_default = plan_batches(segs, {}, TranslationMemory(None), max_tokens=500)
    p_custom = plan_batches(segs, {}, TranslationMemory(None), max_tokens=500, output_ratio=2.0)
    assert p_custom.output_tokens > p_default.output_tokens


def test_tlate_package_metadata_schema_and_pdf_engine_env(tmp_path, monkeypatch):
    from tlate import __version__
    from tlate.errors import DependencyMissingError, ValidationError
    from tlate.pdf import get_engine
    from tlate.safety import make_result_dir
    from tlate.segments import SCHEMA, SUPPORTED_SCHEMAS, write_segments

    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    assert SCHEMA == "tlate/segments@1"
    assert SUPPORTED_SCHEMAS == (SCHEMA,)

    # write_segments writes tlate/segments@1 and read_meta rejects unknown schemas
    seg_path = tmp_path / "segs.jsonl"
    write_segments(seg_path, [Segment(id="s1", type="p", text="Hi")], {"format": "text"})
    assert read_meta(seg_path)["schema"] == "tlate/segments@1"

    bad_seg = tmp_path / "unknown.jsonl"
    bad_seg.write_text('{"id": "s1", "type": "p", "text": "Hi"}\n', encoding="utf-8")
    (tmp_path / "unknown.meta.json").write_text(
        json.dumps({"schema": "unknown/segments@1", "format": "text"}),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="unsupported segments schema"):
        read_meta(bad_seg)

    # MANIFEST.json tool is "tlate"
    src = tmp_path / "doc.txt"
    src.write_text("Hello\n", encoding="utf-8")
    res_dir = make_result_dir(src, tmp_path / "res", target_lang="id")
    manifest = json.loads((res_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["tool"] == "tlate"
    assert manifest["tool_version"] == __version__

    # Env var TLATE_PDF_ENGINE selects/validates the configured engine
    monkeypatch.setenv("TLATE_PDF_ENGINE", "custom_engine")
    with pytest.raises(DependencyMissingError, match="custom_engine"):
        get_engine()


def test_lang_check_cli_and_draft_generic_qa_warnings(tmp_path):
    r = cli("lang", "check", "--json")
    assert r.returncode == 0, r.stderr
    report = json.loads(r.stdout)
    assert report["valid"] is True and report["checked"] >= 24

    # Invalid pack: status="reviewed" without reviewer/review_date must fail exit 1
    bad_langs = tmp_path / "langs"
    bad_pack = bad_langs / "xx"
    bad_pack.mkdir(parents=True)
    (bad_pack / "style-guide.md").write_text("# XX\n", encoding="utf-8")
    (bad_pack / "glossary-template.md").write_text("# XX Glossary\n", encoding="utf-8")
    good_pack = json.loads((Path(__file__).resolve().parents[1] / "languages/de/pack.json").read_text(encoding="utf-8"))
    good_pack["code"] = "xx"
    good_pack["status"] = "reviewed"
    good_pack["reviewer"] = None
    good_pack["review_date"] = None
    (bad_pack / "pack.json").write_text(json.dumps(good_pack), encoding="utf-8")
    r_bad = cli("lang", "check", "--dir", bad_langs, "--json")
    assert r_bad.returncode == 1
    bad_rep = json.loads(r_bad.stdout)
    assert bad_rep["valid"] is False
    assert any("reviewer" in e for e in bad_rep["errors"])

    # Draft pack & generic mode emit stderr warning and populate qa JSON/markdown status
    src = tmp_path / "src.md"
    src.write_text("Hello world.\n", encoding="utf-8")
    tgt = tmp_path / "tgt.md"
    tgt.write_text("Hej världen.\n", encoding="utf-8")

    r_draft = cli("qa", src, tgt, "--from", "en", "--to", "de", "--json")
    assert r_draft.returncode == 0
    assert "status 'draft'" in r_draft.stderr
    draft_json = json.loads(r_draft.stdout)
    assert draft_json["language_pack_status"] == "draft"
    assert draft_json["unchecked_rules"]

    r_gen = cli("qa", src, tgt, "--from", "en", "--to", "sv-SE", "--json")
    assert r_gen.returncode == 0
    assert "generic mode" in r_gen.stderr
    gen_json = json.loads(r_gen.stdout)
    assert gen_json["language_pack_status"] == "generic"
    assert any("No language pack found" in u for u in gen_json["unchecked_rules"])

    # Deterministic pack typography QA checks (Japanese unbalanced brackets & half-width katakana)
    ja_bad = tmp_path / "ja_bad.md"
    ja_bad.write_text("「日本語のテストｱｲｳです。\n", encoding="utf-8")
    qa_ja = run_qa(src, ja_bad, source_lang="en", target_lang="ja")
    assert any("unbalanced quotation marks" in w for w in qa_ja.warnings)
    assert any("half-width katakana" in w for w in qa_ja.warnings)
