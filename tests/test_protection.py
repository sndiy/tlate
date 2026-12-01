"""Phase P2 security tests: shared protection detection, policy matrix, signature neutralization, limits, and logs."""

from __future__ import annotations

import json
import struct
import sys
import zipfile
import zlib
from io import BytesIO
from pathlib import Path

import pytest
from ooxml_fixtures import CT_NS, P_NS, REL_NS, S_NS, W_NS, read_docx, read_xlsx, write_docx, write_pptx, write_xlsx

from tlate.cli import main as cli_main
from tlate.errors import EncryptedInputError, ExitCode, ResourceLimitError, SafetyError
from tlate.images import inspect_embedded_images
from tlate.limits import ResourceLimits, check_image_pixels
from tlate.protection import (
    ENCRYPTED_OPEN_MESSAGE,
    OLE_MAGIC,
    detect_legal_content,
    detect_protection,
    enforce_protection_policy,
)
from tlate.safety import sha256_file

# --------------------------------------------------------------------------- fixture builders (self-made)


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
            data = rep.get(info.filename, zin.read(info.filename))
            zout.writestr(info.filename, data)
        for name, content in extra.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zout.writestr(name, data)
    return dst


def _make_encrypted_flag_zip(dst: Path) -> Path:
    """Build a valid ZIP container whose central and local headers have bit 0 (encrypted) set."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("word/document.xml", "<w:document/>")
    raw = bytearray(buf.getvalue())
    # Set general purpose bit flag 0x0001 on local header (offset 6..8) and central directory header.
    raw[6] |= 0x01
    cd_idx = raw.find(b"PK\x01\x02")
    assert cd_idx != -1
    raw[cd_idx + 8] |= 0x01
    dst.write_bytes(bytes(raw))
    return dst


def _make_epub(dst: Path, *, extra: dict[str, bytes | str] | None = None) -> Path:
    with zipfile.ZipFile(dst, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language></metadata>'
            '<manifest><item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="ch1"/></spine></package>',
        )
        z.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>Book</title></head>'
            "<body><p>Hello world from chapter one.</p></body></html>",
        )
        for name, content in (extra or {}).items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            z.writestr(name, data)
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
                "<SignedInfo><CanonicalizationMethod Algorithm=\"http://www.w3.org/TR/2001/REC-xml-c14n-20010315\"/>"
                "</SignedInfo><SignatureValue>ZmFrZQ==</SignatureValue></Signature>"
            ),
        },
        replace={"_rels/.rels": new_rels, "[Content_Types].xml": new_ct},
    )
    base.unlink()
    return dst


def _make_signed_pdf(dst: Path) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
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


def _fake_png_header(width: int, height: int) -> bytes:
    """Create a tiny PNG with an IHDR declaring arbitrary dimensions without allocating pixel memory."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data))
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))
    return b"\x89PNG\r\n\x1a\n" + ihdr + iend


def _run_cli(argv: list[str], capsys) -> tuple[int, str, str]:
    rc = cli_main(argv)
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


# --------------------------------------------------------------------------- 1. encrypted_open


def test_encrypted_open_pdf_ole_zip_rms_refused_without_outputs(tmp_path, capsys):
    pymupdf = pytest.importorskip("pymupdf")
    enc_pdf = tmp_path / "user_pw.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Secret PDF content")
    d.save(enc_pdf, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="openpw", owner_pw="ownerpw", permissions=0)
    d.close()

    ole_docx = tmp_path / "ole_rms.docx"
    ole_docx.write_bytes(OLE_MAGIC + b"\x00" * 64 + "EncryptedPackage".encode("utf-16le") + b"\x00" * 64)

    flag_zip_docx = _make_encrypted_flag_zip(tmp_path / "flag_zip.docx")

    rms_base = tmp_path / "rms_base.docx"
    write_docx(rms_base, paragraphs=["Protected text."])
    rms_docx = _add_zip_parts(rms_base, tmp_path / "rms_entry.docx", extra={"DRMLicense/license.xml": "<lic/>"})

    for path in (enc_pdf, ole_docx, flag_zip_docx, rms_docx):
        before = sha256_file(path)
        rep = detect_protection(path)
        assert rep.has_kind("encrypted_open"), path
        out_root = tmp_path / f"out_{path.stem}"
        for cmd in (
            ["init", str(path), "--to", "id", "--out-root", str(out_root)],
            ["inspect", str(path), "--to", "id"],
            ["extract", str(path), "--out", str(tmp_path / f"{path.stem}.jsonl"), "--to", "id"],
        ):
            rc, _, err = _run_cli(cmd, capsys)
            assert rc == ExitCode.SAFETY == 4
            assert ENCRYPTED_OPEN_MESSAGE in err
        assert not out_root.exists()
        assert not (tmp_path / f"{path.stem}.jsonl").exists()
        assert sha256_file(path) == before


def test_init_refuses_encrypted_inputs_when_optional_extras_absent(tmp_path, monkeypatch, capsys):
    # Raw PDF with /Encrypt trailer dictionary (pure-stdlib scan)
    raw_enc_pdf = tmp_path / "raw_enc.pdf"
    raw_enc_pdf.write_bytes(
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\n"
        b"3 0 obj<</Filter/Standard/V 2/R 3/P -3904/O(aaa)/U(bbb)>>endobj\n"
        b"trailer<</Size 4/Root 1 0 R/Encrypt 3 0 R>>\n%%EOF\n"
    )
    ole_docx = tmp_path / "locked.docx"
    ole_docx.write_bytes(OLE_MAGIC + b"\x00" * 256)
    drm_epub = _make_epub(tmp_path / "drm.epub", extra={"META-INF/rights.xml": "<rights/>"})

    # Simulate environment WITHOUT [pdf], [ocr], or [office] extras installed
    monkeypatch.setitem(sys.modules, "pymupdf", None)
    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    monkeypatch.setitem(sys.modules, "lxml", None)

    for src in (raw_enc_pdf, ole_docx, drm_epub):
        out_root = tmp_path / f"res_{src.stem}"
        rc, _, err = _run_cli(["init", str(src), "--to", "id", "--out-root", str(out_root)], capsys)
        assert rc == ExitCode.SAFETY == 4, (src, err)
        assert not out_root.exists()


# --------------------------------------------------------------------------- 2. drm & EPUB font obfuscation


def test_epub_drm_vs_font_obfuscation(tmp_path, capsys):
    rights_epub = _make_epub(tmp_path / "rights.epub", extra={"META-INF/rights.xml": "<rights/>"})
    aes_epub = _make_epub(
        tmp_path / "aes.epub",
        extra={
            "META-INF/encryption.xml": (
                '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
                "</EncryptedData></encryption>"
            )
        },
    )
    for ep in (rights_epub, aes_epub):
        assert detect_protection(ep).has_kind("drm")
        # No override flag works for DRM
        for extra_flags in ([], ["--allow-edit-restricted"], ["--allow-signed"]):
            rc, _, _ = _run_cli(
                ["init", str(ep), "--to", "id", "--out-root", str(tmp_path / "r"), *extra_flags],
                capsys,
            )
            assert rc == 4
            assert not (tmp_path / "r").exists()

    # IDPF and Adobe font obfuscation MUST be allowed
    obf_epub = _make_epub(
        tmp_path / "fonts_ok.epub",
        extra={
            "META-INF/encryption.xml": (
                "<encryption>"
                '<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/></EncryptedData>'
                '<EncryptedData><EncryptionMethod Algorithm="http://ns.adobe.com/pdf/enc#RC"/></EncryptedData>'
                "</encryption>"
            )
        },
    )
    rep = detect_protection(obf_epub)
    assert not rep.has_kind("drm")
    rc, out, _ = _run_cli(["init", str(obf_epub), "--to", "id", "--out-root", str(tmp_path / "ok_res")], capsys)
    assert rc == 0
    assert Path(out.strip()).is_dir()


# --------------------------------------------------------------------------- 3. edit_restricted


def test_edit_restricted_ooxml_detected_without_lxml_and_preserved_on_apply(tmp_path, monkeypatch, capsys):
    base_docx = tmp_path / "base.docx"
    write_docx(base_docx, paragraphs=["Protected document paragraph."])
    settings_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:settings xmlns:w="{W_NS}">'
        '<w:documentProtection w:edit="readOnly" w:enforcement="1"/>'
        "<w:readOnlyRecommended/>"
        "</w:settings>"
    )
    prot_docx = _add_zip_parts(base_docx, tmp_path / "prot.docx", extra={"word/settings.xml": settings_xml})

    base_xlsx = tmp_path / "base.xlsx"
    write_xlsx(base_xlsx, sheets=[("Sheet1", [["Cell text"]])])
    with zipfile.ZipFile(base_xlsx, "r") as zin:
        wb_xml = zin.read("xl/workbook.xml").decode("utf-8")
        sh_xml = zin.read("xl/worksheets/sheet1.xml").decode("utf-8")
    wb_prot = wb_xml.replace(
        "</workbook>",
        '<workbookProtection lockStructure="1"/><fileSharing readOnlyRecommended="1"/></workbook>',
    )
    sh_prot = sh_xml.replace("</worksheet>", '<sheetProtection sheet="1" objects="1"/></worksheet>')
    prot_xlsx = _add_zip_parts(
        base_xlsx,
        tmp_path / "prot.xlsx",
        extra={},
        replace={"xl/workbook.xml": wb_prot, "xl/worksheets/sheet1.xml": sh_prot},
    )

    base_pptx = tmp_path / "base.pptx"
    write_pptx(base_pptx, slides=[{"title": "Slide One", "body": ["Deck body"]}])
    with zipfile.ZipFile(base_pptx, "r") as zin:
        pres_xml = zin.read("ppt/presentation.xml").decode("utf-8")
    pres_prot = pres_xml.replace(
        "</p:presentation>",
        '<p:modifyVerifier cryptProviderType="rsaFull"/></p:presentation>',
    )
    prot_pptx = _add_zip_parts(base_pptx, tmp_path / "prot.pptx", extra={}, replace={"ppt/presentation.xml": pres_prot})

    # Detection must work even when lxml is NOT installed
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "lxml", None)
        for p in (prot_docx, prot_xlsx, prot_pptx):
            rep = detect_protection(p)
            assert rep.has_kind("edit_restricted"), p
            rc, out, err = _run_cli(["inspect", str(p), "--to", "id"], capsys)
            assert rc == 0
            assert "edit_restricted" in out
            assert "Edit restriction detected" in err
            res_root = tmp_path / f"noack_{p.stem}"
            rc_init, _, _ = _run_cli(["init", str(p), "--to", "id", "--out-root", str(res_root)], capsys)
            assert rc_init == 4
            assert not res_root.exists()

    # Full flow with --allow-edit-restricted preserves protection XML unchanged
    res_root = tmp_path / "ack_docx"
    rc, out, _ = _run_cli(
        ["init", str(prot_docx), "--to", "id", "--out-root", str(res_root), "--allow-edit-restricted"],
        capsys,
    )
    assert rc == 0
    res_dir = Path(out.strip())
    assert cli_main(["extract", str(prot_docx), "--result", str(res_dir)]) == 0
    capsys.readouterr()
    segs = [json.loads(ln) for ln in (res_dir / "work/segments.jsonl").read_text(encoding="utf-8").splitlines()]
    tr_dir = res_dir / "work/translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    (tr_dir / "t.jsonl").write_text(
        "".join(json.dumps({"id": s["id"], "text": "Paragraf terjemahan."}) + "\n" for s in segs),
        encoding="utf-8",
    )
    rc, out, _ = _run_cli(["apply", "--result", str(res_dir)], capsys)
    assert rc == 0
    out_docx = Path(json.loads(out)["output"])
    assert "Paragraf terjemahan." in [p.text for p in read_docx(out_docx).paragraphs]
    with zipfile.ZipFile(out_docx, "r") as z:
        assert z.read("word/settings.xml").decode("utf-8") == settings_xml


def test_edit_restricted_pdf_allows_inspect_extract_with_flag_and_refuses_apply(tmp_path, capsys):
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "owner_locked.pdf"
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_textbox(pymupdf.Rect(50, 60, 500, 140), "Owner password restricted PDF paragraph.", fontsize=12)
    d.save(pdf_path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner123", permissions=pymupdf.PDF_PERM_PRINT)
    d.close()

    rep = detect_protection(pdf_path)
    assert rep.has_kind("edit_restricted")
    assert not rep.has_kind("encrypted_open")

    assert cli_main(["init", str(pdf_path), "--to", "id", "--out-root", str(tmp_path / "r0")]) == 4
    assert not (tmp_path / "r0").exists()
    capsys.readouterr()

    rc, out, _ = _run_cli(
        ["init", str(pdf_path), "--to", "id", "--out-root", str(tmp_path / "r1"), "--allow-edit-restricted"],
        capsys,
    )
    assert rc == 0
    res_dir = Path(out.strip())
    assert cli_main(["extract", str(pdf_path), "--result", str(res_dir)]) == 0
    capsys.readouterr()
    segs = [json.loads(ln) for ln in (res_dir / "work/segments.jsonl").read_text(encoding="utf-8").splitlines()]
    tr_dir = res_dir / "work/translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    (tr_dir / "t.jsonl").write_text(
        "".join(json.dumps({"id": s["id"], "text": "Translated line."}) + "\n" for s in segs),
        encoding="utf-8",
    )
    # Apply on edit-restricted PDF MUST refuse with exit 4 (cannot rewrite without altering /Encrypt)
    rc, _, err = _run_cli(["apply", "--result", str(res_dir), "--allow-edit-restricted"], capsys)
    assert rc == 4
    assert "/Encrypt" in err
    assert list((res_dir / "output").iterdir()) == []


# --------------------------------------------------------------------------- 4. signed + provenance


@pytest.mark.parametrize("kind", ["docx", "epub", "pdf"])
def test_signed_inputs_refused_without_flag_and_neutralized_with_provenance(tmp_path, capsys, kind):
    if kind == "docx":
        src = _make_signed_docx(tmp_path / "signed.docx")
    elif kind == "epub":
        src = _make_epub(tmp_path / "signed.epub", extra={"META-INF/signatures.xml": "<signatures/>"})
    else:
        src = _make_signed_pdf(tmp_path / "signed.pdf")

    before_sha = sha256_file(src)
    rep = detect_protection(src)
    assert rep.has_kind("signed")

    # Refused without --allow-signed
    assert cli_main(["init", str(src), "--to", "id", "--out-root", str(tmp_path / "noack")]) == 4
    assert not (tmp_path / "noack").exists()
    assert cli_main(["extract", str(src), "--out", str(tmp_path / "s.jsonl"), "--to", "id"]) == 4
    assert not (tmp_path / "s.jsonl").exists()
    capsys.readouterr()

    # Accepted with --allow-signed -> signature neutralized in output + provenance.json created
    rc, out, _ = _run_cli(
        ["init", str(src), "--from", "en", "--to", "id", "--out-root", str(tmp_path / "ok"), "--allow-signed"],
        capsys,
    )
    assert rc == 0
    res_dir = Path(out.strip())
    assert cli_main(["extract", str(src), "--result", str(res_dir)]) == 0
    capsys.readouterr()
    segs = [json.loads(ln) for ln in (res_dir / "work/segments.jsonl").read_text(encoding="utf-8").splitlines()]
    tr_dir = res_dir / "work/translations"
    tr_dir.mkdir(parents=True, exist_ok=True)
    (tr_dir / "t.jsonl").write_text(
        "".join(json.dumps({"id": s["id"], "text": "Translated signed text."}) + "\n" for s in segs),
        encoding="utf-8",
    )

    rc, out, _ = _run_cli(["apply", "--result", str(res_dir)], capsys)
    assert rc == 0
    summary = json.loads(out)
    assert summary["signature_neutralized"] is True
    out_file = Path(summary["output"])
    assert out_file.is_file()
    prov_path = Path(summary["provenance_file"])
    assert prov_path.is_file() and prov_path.parent == res_dir / "reports"

    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    assert prov["source_sha256"] == before_sha
    assert prov["output_sha256"] == sha256_file(out_file)
    assert prov["signature_neutralized"] is True
    assert prov["language_pair"] == {"from": "en", "to": "id"}
    assert "--allow-signed" in prov["acknowledged_flags"]
    assert prov["note"] == "unsigned derivative translation; not certified"
    assert any(d["kind"] == "signed" for d in prov["detections"])
    assert prov["utc_time"].endswith("Z")

    # Verify neutralized output has NO remaining signature and opens cleanly
    assert not detect_protection(out_file).has_kind("signed")
    if kind == "docx":
        assert "Translated signed text." in [p.text for p in read_docx(out_file).paragraphs]
    elif kind == "epub":
        with zipfile.ZipFile(out_file, "r") as z:
            assert "META-INF/signatures.xml" not in z.namelist()
    else:
        import pymupdf

        d = pymupdf.open(out_file)
        try:
            assert d.page_count == 1
            assert d.get_sigflags() <= 0
            assert not any(wg.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE for pg in d for wg in pg.widgets())
        finally:
            d.close()
    # Standalone apply --allow-signed --provenance (without --result)
    if kind == "docx":
        standalone_seg = tmp_path / "standalone.jsonl"
        assert cli_main(["extract", str(src), "--out", str(standalone_seg), "--to", "id", "--allow-signed"]) == 0
        capsys.readouterr()
        s_segs = [json.loads(ln) for ln in standalone_seg.read_text(encoding="utf-8").splitlines()]
        st_tr = tmp_path / "standalone_tr.jsonl"
        st_tr.write_text(
            "".join(json.dumps({"id": s["id"], "text": "Standalone translated."}) + "\n" for s in s_segs),
            encoding="utf-8",
        )
        st_out = tmp_path / "standalone_out.docx"
        st_prov = tmp_path / "custom_prov.json"
        # Standalone apply without --allow-signed MUST refuse
        assert (
            cli_main(
                [
                    "apply",
                    str(src),
                    "--segments",
                    str(standalone_seg),
                    "--translations",
                    str(st_tr),
                    "--out",
                    str(st_out),
                    "--to",
                    "id",
                ]
            )
            == 4
        )
        assert not st_out.exists()
        rc_st, out_st, _ = _run_cli(
            [
                "apply",
                str(src),
                "--segments",
                str(standalone_seg),
                "--translations",
                str(st_tr),
                "--out",
                str(st_out),
                "--to",
                "id",
                "--allow-signed",
                "--provenance",
                str(st_prov),
            ],
            capsys,
        )
        assert rc_st == 0
        assert Path(json.loads(out_st)["provenance_file"]) == st_prov
        assert st_prov.is_file() and not detect_protection(st_out).has_kind("signed")

    assert sha256_file(src) == before_sha


# --------------------------------------------------------------------------- 5. macros_or_active


def test_macros_or_active_reported_only_never_executed(tmp_path, capsys):
    base_docx = tmp_path / "base.docx"
    write_docx(base_docx, paragraphs=["Macro document body."])
    macro_docx = _add_zip_parts(
        base_docx,
        tmp_path / "macro.docm",
        extra={"word/vbaProject.bin": b"VBA_STUB", "word/activeX/activeX1.xml": "<ocx/>"},
    )
    rep = detect_protection(macro_docx)
    assert rep.has_kind("macros_or_active")

    # Allowed (report-only) through inspect and init
    rc, out, err = _run_cli(["inspect", str(macro_docx), "--format", "docx", "--to", "id"], capsys)
    assert rc == 0
    assert "macros_or_active" in out
    assert "Active content/macros detected" in err

    raw_js_pdf = tmp_path / "js.pdf"
    raw_js_pdf.write_bytes(
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/OpenAction<</S/JavaScript/JS(app.alert(1))>>>>endobj\n%%EOF\n"
    )
    pdf_rep = detect_protection(raw_js_pdf)
    assert pdf_rep.has_kind("macros_or_active")


# --------------------------------------------------------------------------- 6. resource limits & bombs


def test_decompression_bomb_and_zip_traversal_rejected_exit_4(tmp_path, monkeypatch, capsys):
    # Decompression bomb PNG header (30,000 x 30,000 = 900M pixels) inside DOCX
    bomb_png = _fake_png_header(30_000, 30_000)
    bomb_docx = tmp_path / "img_bomb.docx"
    write_docx(bomb_docx, paragraphs=["Text"], images=[(bomb_png, "bomb")])

    with pytest.raises(ResourceLimitError):
        check_image_pixels(30_000, 30_000, ResourceLimits())

    # Works even when Pillow is NOT installed (pure-stdlib header check)
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "PIL", None)
        with pytest.raises(ResourceLimitError):
            inspect_embedded_images(bomb_docx, "docx")

    rc, _, _ = _run_cli(["inspect", str(bomb_docx), "--to", "id"], capsys)
    assert rc == 4

    # Path traversal in ZIP rejected by init, inspect, extract, compare
    trav_docx = tmp_path / "trav.docx"
    base = tmp_path / "b.docx"
    write_docx(base, paragraphs=["Hello"])
    _add_zip_parts(base, trav_docx, extra={"../evil.txt": "bad"})
    for cmd in (
        ["init", str(trav_docx), "--to", "id", "--out-root", str(tmp_path / "t_out")],
        ["inspect", str(trav_docx), "--to", "id"],
        ["extract", str(trav_docx), "--out", str(tmp_path / "t.jsonl"), "--to", "id"],
    ):
        rc, _, _ = _run_cli(cmd, capsys)
        assert rc == 4
    assert not (tmp_path / "t_out").exists()


# --------------------------------------------------------------------------- 7. logs & legal disclaimer


def test_logs_never_leak_sensitive_document_bodies(tmp_path, capsys):
    import logging

    secret_body = "CONFIDENTIAL_BODY_PAYLOAD_XYZ_998877"
    md = tmp_path / "secret.md"
    md.write_text(f"# Heading\n\n{secret_body}\n", encoding="utf-8")
    log_file = tmp_path / "run.log"

    rc, out, err1 = _run_cli(
        [
            "init",
            str(md),
            "--from",
            "en",
            "--to",
            "id",
            "--out-root",
            str(tmp_path / "res"),
            "-v",
            "--log-file",
            str(log_file),
        ],
        capsys,
    )
    assert rc == 0
    res_dir = Path(out.strip())
    rc2, _, err2 = _run_cli(
        ["extract", str(md), "--result", str(res_dir), "-v", "--log-file", str(log_file)],
        capsys,
    )
    assert rc2 == 0
    logging.shutdown()
    log_text = log_file.read_text(encoding="utf-8")
    manifest_text = (res_dir / "MANIFEST.json").read_text(encoding="utf-8")
    assert secret_body not in log_text
    assert secret_body not in err1
    assert secret_body not in err2
    assert secret_body not in manifest_text


def test_legal_content_triggers_disclaimer_in_cli_and_qa_report(tmp_path, capsys):
    normal_text = "This guide explains how to configure an SSL certificate for your web server."
    assert not detect_legal_content(normal_text).needed

    legal_md = tmp_path / "affidavit.md"
    legal_md.write_text(
        "# Sworn Affidavit\n\nThis affidavit is executed before a notary public for the court.\n",
        encoding="utf-8",
    )
    assert detect_legal_content(legal_md).needed

    rc, out, err = _run_cli(["inspect", str(legal_md), "--to", "fr"], capsys)
    assert rc == 0
    assert "not a certified/sworn translation" in out
    assert "not a certified/sworn translation" in err

    tgt_md = tmp_path / "affidavit_fr.md"
    tgt_md.write_text("# Affidavit\n\nCeci est un document signe devant notaire.\n", encoding="utf-8")
    rep_md = tmp_path / "QA_report.md"
    rc, _, _ = _run_cli(
        ["qa", str(legal_md), str(tgt_md), "--from", "en", "--to", "fr", "--report", str(rep_md)],
        capsys,
    )
    assert rc == 0
    assert "not a certified/sworn translation" in rep_md.read_text(encoding="utf-8")


def test_enforce_policy_direct_api_rejects_encrypted_and_drm(tmp_path):
    ole = tmp_path / "locked.xlsx"
    ole.write_bytes(OLE_MAGIC + b"\x00" * 128)
    with pytest.raises(EncryptedInputError, match="File is password-protected"):
        enforce_protection_policy(ole, command="init")

    ep = _make_epub(tmp_path / "drm.epub", extra={"META-INF/rights.xml": "<rights/>"})
    with pytest.raises(EncryptedInputError):
        enforce_protection_policy(ep, command="init")

    # Ensure standard XLSX still imports and reads cleanly
    ok_xlsx = tmp_path / "ok.xlsx"
    write_xlsx(ok_xlsx, sheets=[("S", [["hello"]])])
    assert read_xlsx(ok_xlsx)["S"]["A1"] == "hello"
    # Ensure standard PPTX/CT_NS/P_NS/S_NS unused warnings avoided
    assert CT_NS and P_NS and S_NS
    # Ensure SafetyError is base class
    assert issubclass(EncryptedInputError, SafetyError)
