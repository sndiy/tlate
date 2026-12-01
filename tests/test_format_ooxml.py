"""Round-trip and safety tests for DOCX, PPTX, and XLSX (using self-generated fixtures)."""

import zipfile

import pytest
from helpers import assert_reextract_matches, cli, expected_pseudo, pseudo, run_roundtrip
from ooxml_fixtures import read_docx, read_pptx, read_xlsx, write_docx, write_pptx, write_xlsx

from tlate.qa import run_qa
from tlate.safety import OLE_MAGIC


def _make_docx(path):
    return write_docx(
        path,
        paragraphs=[
            ("Project Guide", "Heading1"),
            [("Hello ", False), ("{user}", True), (", visit https://example.com today.", False)],
        ],
        tables=[[["Feature", "Notes"], ["Export", "Ready"]]],
        headers=["Internal Draft"],
    )


def _make_pptx(path):
    return write_pptx(
        path,
        slides=[
            {
                "title": "Quarterly Review",
                "body": ["Welcome {team} to the meeting.", "See https://example.com for slides."],
                "notes": "Remind audience about Q4 goals.",
            },
            {"title": "Next Steps"},
        ],
    )


def _make_xlsx(path):
    return write_xlsx(
        path,
        sheets=[
            (
                "Budget",
                [
                    ["Item", "Cost"],
                    ["Hosting for {app}", 1200],
                    ["Support", 300],
                    ["Total", "=SUM(B2:B3)"],
                ],
            ),
            ("Notes", [["Visit https://example.com"]]),
        ],
    )


def test_docx_roundtrip_identity_and_longer(tmp_path):
    src = _make_docx(tmp_path / "sample.docx")
    h, segs, out, _ = run_roundtrip(src, tmp_path)
    assert out.read_bytes() == src.read_bytes()
    assert any("Internal Draft" in s.text for s in segs)

    h, segs, out2, _ = run_roundtrip(
        src, tmp_path, translate=lambda s: pseudo(s.text), set_lang=True, name="long"
    )
    d = read_docx(out2)
    assert d.paragraphs[0].text.startswith("Ïd Project Guide")
    assert "{user}" in d.paragraphs[1].text and "https://example.com" in d.paragraphs[1].text
    assert any(r.bold for r in d.paragraphs[1].runs)  # bold run preserved
    assert d.tables[0][1][0].startswith("Ïd Export")
    assert d.headers[0][0].startswith("Ïd Internal Draft")
    with zipfile.ZipFile(out2) as z:
        assert 'w:val="id-ID"' in z.read("word/document.xml").decode("utf-8")
    assert run_qa(src, out2, target_lang="id").errors == []


def test_pptx_roundtrip_identity_and_longer(tmp_path):
    src = _make_pptx(tmp_path / "sample.pptx")
    h, segs, out, _ = run_roundtrip(src, tmp_path)
    assert out.read_bytes() == src.read_bytes()
    assert h.unit_count(src) == (2, "slide")

    h, segs, out2, _ = run_roundtrip(
        src, tmp_path, translate=lambda s: pseudo(s.text), set_lang=True, name="long"
    )
    slides = read_pptx(out2)
    assert len(slides) == 2
    assert slides[0].paragraphs[0].startswith("Ïd Quarterly Review")
    assert "{team}" in "\n".join(slides[0].paragraphs[1:])
    assert "Q4 goals" in slides[0].notes
    assert slides[0].notes.startswith("Ïd ")
    with zipfile.ZipFile(out2) as z:
        assert 'lang="id-ID"' in z.read("ppt/slides/slide1.xml").decode("utf-8")
    assert_reextract_matches(h, segs, out2, expected_pseudo)
    assert run_qa(src, out2, target_lang="id").errors == []


def test_xlsx_roundtrip_preserves_formulas_and_numbers(tmp_path):
    src = _make_xlsx(tmp_path / "sample.xlsx")
    h, segs, out, _ = run_roundtrip(src, tmp_path)
    assert out.read_bytes() == src.read_bytes()
    assert h.unit_count(src) == (2, "sheet")
    assert all("=SUM" not in s.text for s in segs)

    h, segs, out2, _ = run_roundtrip(src, tmp_path, translate=lambda s: pseudo(s.text), name="long")
    wb = read_xlsx(out2)
    assert list(wb.keys()) == ["Budget", "Notes"]
    ws = wb["Budget"]
    assert ws["A2"].startswith("Ïd Hosting for {app}")
    assert ws["B2"] == 1200
    assert ws["B4"] == "=SUM(B2:B3)"  # formula untouched!
    assert "https://example.com" in wb["Notes"]["A1"]
    assert_reextract_matches(h, segs, out2, expected_pseudo)
    assert run_qa(src, out2, target_lang="id").errors == []


@pytest.mark.parametrize("ext", [".docx", ".pptx", ".xlsx"])
def test_encrypted_office_files_are_refused(tmp_path, ext):
    p = tmp_path / f"locked{ext}"
    p.write_bytes(OLE_MAGIC + b"\x00" * 504)
    before = p.read_bytes()
    cmds = (
        ["inspect", p, "--to", "id"],
        ["extract", p, "--out", tmp_path / "s.jsonl", "--to", "id"],
        ["init", p, "--to", "id"],
    )
    for cmd in cmds:
        r = cli(*cmd)
        assert r.returncode == 4, (cmd, r.stderr)
        assert "password-protected" in r.stderr.lower() or "encrypted" in r.stderr.lower() or "ole" in r.stderr.lower()
    assert p.read_bytes() == before
    assert not (tmp_path / "s.jsonl").exists()
