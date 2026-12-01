"""Stdlib OOXML (DOCX, PPTX, XLSX) fixture builders and readers using zipfile + ElementTree.

Replaces ``python-docx``, ``python-pptx``, and ``openpyxl`` in tests and evals with zero
external dependencies.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

_XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _xml_space_attr(text: str) -> str:
    if text != text.strip() or "  " in text or "\n" in text:
        return ' xml:space="preserve"'
    return ""


def _write_zip_parts(target: Path | io.BytesIO, parts: dict[str, bytes | str]) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, content in parts.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            z.writestr(name, data)


# --------------------------------------------------------------------------- DOCX


@dataclass
class DocxRun:
    text: str
    bold: bool = False


@dataclass
class DocxParagraph:
    runs: list[DocxRun]

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass
class DocxData:
    paragraphs: list[DocxParagraph]
    tables: list[list[list[str]]]
    headers: list[list[str]]


def _render_w_p(item: Any, img_rel_ids: list[tuple[int, str, str]] | None = None) -> str:
    """Render a paragraph spec: str, (str, style), or list[(text, bold_bool)]."""
    if isinstance(item, str):
        runs = [(item, False)]
        style = None
    elif isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        runs = [(item[0], False)]
        style = str(item[1])
    else:
        runs = list(item)
        style = None

    ppr = f'<w:pPr><w:pStyle w:val="{escape(style)}"/></w:pPr>' if style else ""
    run_xml: list[str] = []
    for txt, is_bold in runs:
        rpr = "<w:rPr><w:b/></w:rPr>" if is_bold else ""
        run_xml.append(f'<w:r>{rpr}<w:t{_xml_space_attr(txt)}>{escape(txt)}</w:t></w:r>')
    if img_rel_ids:
        for img_id, rid, descr in img_rel_ids:
            descr_attr = f' descr="{escape(descr)}"' if descr else ""
            run_xml.append(
                "<w:r><w:drawing>"
                '<wp:inline distT="0" distB="0" distL="0" distR="0">'
                '<wp:extent cx="914400" cy="914400"/>'
                f'<wp:docPr id="{img_id}" name="Picture {img_id}"{descr_attr}/>'
                '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<pic:pic xmlns:pic="{PIC_NS}">'
                '<pic:nvPicPr><pic:cNvPr id="0" name="pic"/><pic:cNvPicPr/></pic:nvPicPr>'
                f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
                "</pic:pic></a:graphicData></a:graphic>"
                "</wp:inline></w:drawing></w:r>"
            )
    return f"<w:p>{ppr}{''.join(run_xml)}</w:p>"


def write_docx(
    target: Path | io.BytesIO,
    *,
    paragraphs: list[Any] | None = None,
    tables: list[list[list[str]]] | None = None,
    headers: list[str] | None = None,
    images: list[tuple[bytes, str]] | None = None,
) -> Path | io.BytesIO:
    """Create a minimal valid ``.docx`` archive using stdlib XML."""
    parts: dict[str, bytes | str] = {}
    body_elems: list[str] = []
    doc_rels: list[str] = []
    overrides: list[str] = [
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    ]
    rid_counter = 1

    for p in paragraphs or []:
        body_elems.append(_render_w_p(p))

    for tbl in tables or []:
        rows_xml = []
        for row in tbl:
            cells_xml = "".join(f"<w:tc>{_render_w_p(cell)}</w:tc>" for cell in row)
            rows_xml.append(f"<w:tr>{cells_xml}</w:tr>")
        body_elems.append(f"<w:tbl>{''.join(rows_xml)}</w:tbl>")

    for idx, (png_bytes, descr) in enumerate(images or [], 1):
        rid = f"rId{rid_counter}"
        rid_counter += 1
        media_name = f"media/image{idx}.png"
        parts[f"word/{media_name}"] = png_bytes
        doc_rels.append(
            f'<Relationship Id="{rid}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            f'Target="{media_name}"/>'
        )
        body_elems.append(_render_w_p([], img_rel_ids=[(idx, rid, descr)]))

    sect_pr = ""
    for h_idx, h_text in enumerate(headers or [], 1):
        rid = f"rId{rid_counter}"
        rid_counter += 1
        h_name = f"header{h_idx}.xml"
        parts[f"word/{h_name}"] = (
            f"{_XML_DECL}"
            f'<w:hdr xmlns:w="{W_NS}">{_render_w_p(h_text)}</w:hdr>'
        )
        doc_rels.append(
            f'<Relationship Id="{rid}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" '
            f'Target="{h_name}"/>'
        )
        overrides.append(
            f'<Override PartName="/word/{h_name}" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
        )
        if h_idx == 1:
            sect_pr = f'<w:sectPr><w:headerReference w:type="default" r:id="{rid}"/></w:sectPr>'

    parts["word/document.xml"] = (
        f"{_XML_DECL}"
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}">'
        f"<w:body>{''.join(body_elems)}{sect_pr}</w:body></w:document>"
    )
    parts["word/_rels/document.xml.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">{"".join(doc_rels)}</Relationships>'
    )
    parts["_rels/.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    parts["[Content_Types].xml"] = (
        f'{_XML_DECL}<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        f"{''.join(overrides)}</Types>"
    )
    _write_zip_parts(target, parts)
    return target


def read_docx(path: Path) -> DocxData:
    """Read paragraphs, tables, and headers from a ``.docx`` file."""
    p_tag = f"{{{W_NS}}}p"
    r_tag = f"{{{W_NS}}}r"
    t_tag = f"{{{W_NS}}}t"
    rpr_tag = f"{{{W_NS}}}rPr"
    b_tag = f"{{{W_NS}}}b"
    tbl_tag = f"{{{W_NS}}}tbl"
    tr_tag = f"{{{W_NS}}}tr"
    tc_tag = f"{{{W_NS}}}tc"

    def _extract_p(p_el: ET.Element) -> DocxParagraph:
        runs: list[DocxRun] = []
        for r_el in p_el.findall(r_tag):
            t_el = r_el.find(t_tag)
            if t_el is None:
                continue
            rpr = r_el.find(rpr_tag)
            is_bold = rpr is not None and rpr.find(b_tag) is not None
            runs.append(DocxRun(text=t_el.text or "", bold=is_bold))
        return DocxParagraph(runs=runs)

    with zipfile.ZipFile(path, "r") as z:
        doc_root = ET.fromstring(z.read("word/document.xml"))
        body = doc_root.find(f"{{{W_NS}}}body")
        paragraphs: list[DocxParagraph] = []
        tables: list[list[list[str]]] = []
        if body is not None:
            for child in body:
                if child.tag == p_tag:
                    paragraphs.append(_extract_p(child))
                elif child.tag == tbl_tag:
                    rows: list[list[str]] = []
                    for tr in child.findall(tr_tag):
                        cells: list[str] = []
                        for tc in tr.findall(tc_tag):
                            cells.append("".join(_extract_p(p).text for p in tc.findall(p_tag)))
                        rows.append(cells)
                    tables.append(rows)

        headers: list[list[str]] = []
        for name in sorted(n for n in z.namelist() if re.match(r"^word/header\d*\.xml$", n)):
            h_root = ET.fromstring(z.read(name))
            headers.append([_extract_p(p).text for p in h_root.iter(p_tag)])

    return DocxData(paragraphs=paragraphs, tables=tables, headers=headers)


# --------------------------------------------------------------------------- PPTX


@dataclass
class PptxSlideData:
    paragraphs: list[str]
    notes: str


def write_pptx(target: Path, *, slides: list[dict[str, Any]]) -> Path:
    """Create a minimal valid ``.pptx`` archive using stdlib XML."""
    parts: dict[str, bytes | str] = {}
    overrides: list[str] = [
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    ]
    pres_rels: list[str] = []
    sld_ids: list[str] = []
    img_counter = 0

    for s_idx, spec in enumerate(slides, 1):
        title: str | None = spec.get("title")
        body_paras: list[str] = list(spec.get("body") or [])
        notes: str | None = spec.get("notes")
        images: list[tuple[bytes, str]] = list(spec.get("images") or [])

        sp_tree: list[str] = [
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>',
            "<p:grpSpPr/>",
        ]
        shape_id = 2
        if title is not None:
            sp_tree.append(
                "<p:sp>"
                f'<p:nvSpPr><p:cNvPr id="{shape_id}" name="Title"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                "<p:spPr/>"
                f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t{_xml_space_attr(title)}>"
                f"{escape(title)}</a:t></a:r></a:p></p:txBody></p:sp>"
            )
            shape_id += 1
        if body_paras:
            p_xml = "".join(
                f"<a:p><a:r><a:t{_xml_space_attr(txt)}>{escape(txt)}</a:t></a:r></a:p>"
                for txt in body_paras
            )
            sp_tree.append(
                "<p:sp>"
                f'<p:nvSpPr><p:cNvPr id="{shape_id}" name="Content"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                "<p:spPr/>"
                f"<p:txBody><a:bodyPr/><a:lstStyle/>{p_xml}</p:txBody></p:sp>"
            )
            shape_id += 1

        slide_rels: list[str] = []
        s_rid = 1
        for png_bytes, descr in images:
            img_counter += 1
            media_name = f"media/image{img_counter}.png"
            parts[f"ppt/{media_name}"] = png_bytes
            rid = f"rId{s_rid}"
            s_rid += 1
            slide_rels.append(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                f'Target="../{media_name}"/>'
            )
            descr_attr = f' descr="{escape(descr)}"' if descr else ""
            sp_tree.append(
                "<p:pic>"
                f'<p:nvPicPr><p:cNvPr id="{shape_id}" name="Picture {img_counter}"{descr_attr}/>'
                "<p:cNvPicPr/><p:nvPr/></p:nvPicPr>"
                f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                "<p:spPr/>"
                "</p:pic>"
            )
            shape_id += 1

        if notes is not None:
            notes_name = f"notesSlide{s_idx}.xml"
            parts[f"ppt/notesSlides/{notes_name}"] = (
                f"{_XML_DECL}"
                f'<p:notes xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="{R_NS}">'
                "<p:cSld><p:spTree>"
                '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                "<p:grpSpPr/>"
                "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Notes\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>"
                f"<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t{_xml_space_attr(notes)}>"
                f"{escape(notes)}</a:t></a:r></a:p></p:txBody></p:sp>"
                "</p:spTree></p:cSld></p:notes>"
            )
            overrides.append(
                f'<Override PartName="/ppt/notesSlides/{notes_name}" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
            )
            rid = f"rId{s_rid}"
            s_rid += 1
            slide_rels.append(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" '
                f'Target="../notesSlides/{notes_name}"/>'
            )

        slide_name = f"slide{s_idx}.xml"
        parts[f"ppt/slides/{slide_name}"] = (
            f"{_XML_DECL}"
            f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="{R_NS}">'
            f"<p:cSld><p:spTree>{''.join(sp_tree)}</p:spTree></p:cSld></p:sld>"
        )
        if slide_rels:
            parts[f"ppt/slides/_rels/{slide_name}.rels"] = (
                f'{_XML_DECL}<Relationships xmlns="{REL_NS}">{"".join(slide_rels)}</Relationships>'
            )
        overrides.append(
            f'<Override PartName="/ppt/slides/{slide_name}" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
        pres_rid = f"rId{s_idx}"
        pres_rels.append(
            f'<Relationship Id="{pres_rid}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
            f'Target="slides/{slide_name}"/>'
        )
        sld_ids.append(f'<p:sldId id="{255 + s_idx}" r:id="{pres_rid}"/>')

    parts["ppt/presentation.xml"] = (
        f"{_XML_DECL}"
        f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">'
        f"<p:sldIdLst>{''.join(sld_ids)}</p:sldIdLst></p:presentation>"
    )
    parts["ppt/_rels/presentation.xml.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">{"".join(pres_rels)}</Relationships>'
    )
    parts["_rels/.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    parts["[Content_Types].xml"] = (
        f'{_XML_DECL}<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        f"{''.join(overrides)}</Types>"
    )
    _write_zip_parts(target, parts)
    return target


def read_pptx(path: Path) -> list[PptxSlideData]:
    """Read slide paragraphs and notes text from a ``.pptx`` file."""
    p_tag = f"{{{A_NS}}}p"
    t_tag = f"{{{A_NS}}}t"

    def _all_p_texts(xml_bytes: bytes) -> list[str]:
        root = ET.fromstring(xml_bytes)
        out: list[str] = []
        for p in root.iter(p_tag):
            txt = "".join(t.text or "" for t in p.iter(t_tag))
            if txt:
                out.append(txt)
        return out

    with zipfile.ZipFile(path, "r") as z:
        names = set(z.namelist())
        slides_out: list[PptxSlideData] = []
        slide_names = sorted(
            (n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"(\d+)", s).group(1)),  # type: ignore[union-attr]
        )
        for s_name in slide_names:
            idx = re.search(r"(\d+)", s_name).group(1)  # type: ignore[union-attr]
            notes_name = f"ppt/notesSlides/notesSlide{idx}.xml"
            notes_txt = "\n".join(_all_p_texts(z.read(notes_name))) if notes_name in names else ""
            slides_out.append(PptxSlideData(paragraphs=_all_p_texts(z.read(s_name)), notes=notes_txt))
        return slides_out


# --------------------------------------------------------------------------- XLSX


def _col_letter(idx: int) -> str:
    res = []
    n = idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res.append(chr(65 + rem))
    return "".join(reversed(res))


def write_xlsx(target: Path, *, sheets: list[tuple[str, list[list[Any]]]]) -> Path:
    """Create a minimal valid ``.xlsx`` archive using stdlib XML (sharedStrings + formulas + numbers)."""
    parts: dict[str, bytes | str] = {}
    shared: list[str] = []
    shared_idx: dict[str, int] = {}

    def _intern(s: str) -> int:
        if s not in shared_idx:
            shared_idx[s] = len(shared)
            shared.append(s)
        return shared_idx[s]

    overrides: list[str] = [
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/sharedStrings.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
    ]
    wb_sheets: list[str] = []
    wb_rels: list[str] = [
        f'<Relationship Id="rId{len(sheets) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
        'Target="sharedStrings.xml"/>'
    ]

    for s_idx, (sheet_name, rows) in enumerate(sheets, 1):
        row_xml_list: list[str] = []
        for r_idx, row in enumerate(rows, 1):
            cells_xml: list[str] = []
            for c_idx, val in enumerate(row, 1):
                if val is None:
                    continue
                ref = f"{_col_letter(c_idx)}{r_idx}"
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
                elif isinstance(val, str) and val.startswith("="):
                    cells_xml.append(f'<c r="{ref}"><f>{escape(val[1:])}</f></c>')
                else:
                    si = _intern(str(val))
                    cells_xml.append(f'<c r="{ref}" t="s"><v>{si}</v></c>')
            if cells_xml:
                row_xml_list.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

        s_file = f"worksheets/sheet{s_idx}.xml"
        parts[f"xl/{s_file}"] = (
            f'{_XML_DECL}<worksheet xmlns="{S_NS}">'
            f"<sheetData>{''.join(row_xml_list)}</sheetData></worksheet>"
        )
        overrides.append(
            f'<Override PartName="/xl/{s_file}" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        wb_sheets.append(f'<sheet name="{escape(sheet_name)}" sheetId="{s_idx}" r:id="rId{s_idx}"/>')
        wb_rels.append(
            f'<Relationship Id="rId{s_idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="{s_file}"/>'
        )

    si_xml = "".join(f"<si><t{_xml_space_attr(s)}>{escape(s)}</t></si>" for s in shared)
    parts["xl/sharedStrings.xml"] = (
        f'{_XML_DECL}<sst xmlns="{S_NS}" count="{len(shared)}" uniqueCount="{len(shared)}">{si_xml}</sst>'
    )
    parts["xl/workbook.xml"] = (
        f'{_XML_DECL}<workbook xmlns="{S_NS}" xmlns:r="{R_NS}">'
        f"<sheets>{''.join(wb_sheets)}</sheets></workbook>"
    )
    parts["xl/_rels/workbook.xml.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">{"".join(wb_rels)}</Relationships>'
    )
    parts["_rels/.rels"] = (
        f'{_XML_DECL}<Relationships xmlns="{REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    parts["[Content_Types].xml"] = (
        f'{_XML_DECL}<Types xmlns="{CT_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{''.join(overrides)}</Types>"
    )
    _write_zip_parts(target, parts)
    return target


def read_xlsx(path: Path) -> dict[str, dict[str, Any]]:
    """Read sheet names and cell values (strings, numbers, ``=formula``) from an ``.xlsx`` file."""
    with zipfile.ZipFile(path, "r") as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(f"{{{S_NS}}}si"):
                t_el = si.find(f"{{{S_NS}}}t")
                if t_el is not None:
                    shared.append(t_el.text or "")
                else:
                    shared.append("".join(el.text or "" for el in si.iter(f"{{{S_NS}}}t")))

        wb_root = ET.fromstring(z.read("xl/workbook.xml"))
        rels_root = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {
            el.attrib["Id"]: el.attrib["Target"]
            for el in rels_root.findall(f"{{{REL_NS}}}Relationship")
        }

        out: dict[str, dict[str, Any]] = {}
        for sheet_el in wb_root.findall(f".//{{{S_NS}}}sheet"):
            sname = sheet_el.attrib["name"]
            rid = sheet_el.attrib[f"{{{R_NS}}}id"]
            target = rid_to_target[rid].lstrip("/")
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            s_root = ET.fromstring(z.read(target))
            cells: dict[str, Any] = {}
            for c_el in s_root.findall(f".//{{{S_NS}}}c"):
                ref = c_el.attrib.get("r", "")
                ctype = c_el.attrib.get("t", "")
                f_el = c_el.find(f"{{{S_NS}}}f")
                if f_el is not None:
                    cells[ref] = f"={f_el.text or ''}"
                    continue
                if ctype == "inlineStr":
                    is_el = c_el.find(f"{{{S_NS}}}is")
                    cells[ref] = "".join(t.text or "" for t in is_el.iter(f"{{{S_NS}}}t")) if is_el is not None else ""
                    continue
                v_el = c_el.find(f"{{{S_NS}}}v")
                if v_el is None or v_el.text is None:
                    continue
                if ctype == "s":
                    cells[ref] = shared[int(v_el.text)]
                else:
                    raw = v_el.text
                    cells[ref] = int(raw) if re.fullmatch(r"-?\d+", raw) else float(raw)
            out[sname] = cells
        return out
