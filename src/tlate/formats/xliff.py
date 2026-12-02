"""XLIFF (1.2 / 2.0) and .NET .resx XML localization handlers (stdlib xml.etree)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from tlate.errors import InputError
from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.formats.textdoc import InPlaceTextHandler, TextDoc, encode_text_doc, read_text_doc
from tlate.protect import DEFAULT_OPTIONS, MARKUP_OPTIONS, has_translatable_text, mask, restore
from tlate.segments import Segment

_RESX_DATA_RE = re.compile(
    r"<data\b([^>]*)>(.*?)</data>",
    re.S,
)
_RESX_VALUE_RE = re.compile(r"<value\b[^>]*>(.*?)</value>", re.S)
_RESX_COMMENT_RE = re.compile(r"<comment\b[^>]*>(.*?)</comment>", re.S)
_RESX_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


def _xml_unescape(text: str) -> str:
    return (
        text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&amp;", "&")
    )


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _ns_of(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag[1:].split("}", 1)[0]
    return ""


def _inner_xml(elem: ET.Element) -> str:
    parts: list[str] = []
    if elem.text:
        parts.append(_xml_escape(elem.text))
    for child in elem:
        raw = ET.tostring(child, encoding="unicode")
        # Strip default ns0: prefix ElementTree may synthesize when namespace is registered
        parts.append(raw)
    return "".join(parts)


def _set_inner_xml(elem: ET.Element, content: str, ns: str) -> None:
    for child in list(elem):
        elem.remove(child)
    elem.text = None
    if "<" in content and ">" in content:
        ns_attr = f' xmlns="{ns}"' if ns else ""
        try:
            wrapper = ET.fromstring(f"<_wrap{ns_attr}>{content}</_wrap>")
            elem.text = wrapper.text
            for child in wrapper:
                elem.append(child)
            return
        except ET.ParseError:
            pass
    elem.text = _xml_unescape(content)


class XliffHandler(FormatHandler):
    name = "xliff"
    extensions = (".xliff", ".xlf")
    stability = "beta"

    def _parse_tree(self, path: Path, encoding: str | None = None) -> tuple[ET.Element, str, object]:
        doc = read_text_doc(path, encoding=encoding)
        try:
            root = ET.fromstring(doc.text)
        except ET.ParseError as exc:
            raise InputError(f"invalid XLIFF XML: {exc}") from exc
        ns = _ns_of(root.tag)
        if ns:
            ET.register_namespace("", ns)
        return root, ns, doc

    def extract(self, path: Path) -> list[Segment]:
        return self.extract_configured(path)

    def extract_configured(
        self,
        path: Path,
        *,
        encoding: str | None = None,
        config=None,
    ) -> list[Segment]:
        root, ns, _ = self._parse_tree(path, encoding=encoding)
        version = str(root.attrib.get("version") or "1.2")
        segs: list[Segment] = []

        if version.startswith("2."):
            for unit in root.iter():
                if _local_tag(unit.tag) != "unit":
                    continue
                unit_id = str(unit.attrib.get("id") or f"unit_{len(segs) + 1}")
                note_texts = [
                    "".join(n.itertext()).strip()
                    for n in unit.iter()
                    if _local_tag(n.tag) == "note" and "".join(n.itertext()).strip()
                ]
                for seg_idx, seg_el in enumerate(
                    [c for c in unit if _local_tag(c.tag) == "segment"]
                ):
                    src_el = next((c for c in seg_el if _local_tag(c.tag) == "source"), None)
                    if src_el is None:
                        continue
                    raw = _inner_xml(src_el)
                    masked, protect = mask(raw, MARKUP_OPTIONS)
                    key = f"{unit_id}#{seg_idx}" if seg_idx > 0 else unit_id
                    style: dict = {"key": key}
                    if note_texts:
                        style["context"] = " | ".join(note_texts)
                    segs.append(
                        Segment(
                            id=f"xlf{len(segs) + 1:04d}",
                            type="string",
                            text=masked,
                            style=style,
                            loc={"key": key, "unit_id": unit_id, "seg_index": seg_idx, "xliff_version": "2.0"},
                            protect=protect,
                            status="pending" if has_translatable_text(masked) else "skip",
                        )
                    )
        else:
            for tu in root.iter():
                if _local_tag(tu.tag) != "trans-unit":
                    continue
                if tu.attrib.get("translate", "yes").lower() == "no":
                    continue
                tu_id = str(tu.attrib.get("id") or f"tu_{len(segs) + 1}")
                src_el = next((c for c in tu if _local_tag(c.tag) == "source"), None)
                if src_el is None:
                    continue
                note_texts = [
                    "".join(n.itertext()).strip()
                    for n in tu
                    if _local_tag(n.tag) == "note" and "".join(n.itertext()).strip()
                ]
                raw = _inner_xml(src_el)
                masked, protect = mask(raw, MARKUP_OPTIONS)
                style = {"key": tu_id}
                if note_texts:
                    style["context"] = " | ".join(note_texts)
                segs.append(
                    Segment(
                        id=f"xlf{len(segs) + 1:04d}",
                        type="string",
                        text=masked,
                        style=style,
                        loc={"key": tu_id, "unit_id": tu_id, "xliff_version": "1.2"},
                        protect=protect,
                        status="pending" if has_translatable_text(masked) else "skip",
                    )
                )
        return segs

    def render(
        self,
        path: Path,
        segments: list[Segment],
        translations: dict[str, str],
        options: ApplyOptions,
    ) -> tuple[bytes, RenderReport]:
        root, ns, doc = self._parse_tree(path, encoding=options.encoding)
        version = str(root.attrib.get("version") or "1.2")
        tag_target = f"{{{ns}}}target" if ns else "target"

        by_unit: dict[tuple[str, int], Segment] = {}
        for seg in segments:
            by_unit[(str(seg.loc["unit_id"]), int(seg.loc.get("seg_index", 0)))] = seg

        if version.startswith("2."):
            if options.set_lang and options.lang:
                root.attrib["trgLang"] = options.lang
            for unit in root.iter():
                if _local_tag(unit.tag) != "unit":
                    continue
                uid = str(unit.attrib.get("id") or "")
                for seg_idx, seg_el in enumerate(
                    [c for c in unit if _local_tag(c.tag) == "segment"]
                ):
                    seg = by_unit.get((uid, seg_idx))
                    if seg is None or seg.id not in translations:
                        continue
                    final = restore(translations[seg.id], seg.protect)
                    tgt_el = next((c for c in seg_el if _local_tag(c.tag) == "target"), None)
                    if tgt_el is None:
                        tgt_el = ET.SubElement(seg_el, tag_target)
                    _set_inner_xml(tgt_el, final, ns)
        else:
            if options.set_lang and options.lang:
                for f_el in root.iter():
                    if _local_tag(f_el.tag) == "file":
                        f_el.attrib["target-language"] = options.lang
            for tu in root.iter():
                if _local_tag(tu.tag) != "trans-unit":
                    continue
                uid = str(tu.attrib.get("id") or "")
                seg = by_unit.get((uid, 0))
                if seg is None or seg.id not in translations:
                    continue
                final = restore(translations[seg.id], seg.protect)
                tgt_el = next((c for c in tu if _local_tag(c.tag) == "target"), None)
                if tgt_el is None:
                    src_idx = next(
                        (idx for idx, c in enumerate(list(tu)) if _local_tag(c.tag) == "source"),
                        len(list(tu)) - 1,
                    )
                    tgt_el = ET.Element(tag_target)
                    tu.insert(src_idx + 1, tgt_el)
                _set_inner_xml(tgt_el, final, ns)

        xml_out = ET.tostring(root, encoding="unicode", xml_declaration=True)
        return encode_text_doc(doc, xml_out + "\n", encoding=options.encoding), RenderReport()


class ResxHandler(InPlaceTextHandler):
    name = "resx"
    extensions = (".resx",)

    def parse(self, doc: TextDoc, path: Path) -> list[Segment]:
        try:
            ET.fromstring(doc.text)
        except ET.ParseError as exc:
            raise InputError(f"invalid .resx XML: {exc}") from exc

        segs: list[Segment] = []
        for dm in _RESX_DATA_RE.finditer(doc.text):
            attrs = dict(_RESX_ATTR_RE.findall(dm.group(1)))
            if "type" in attrs or "mimetype" in attrs:
                continue
            vm = _RESX_VALUE_RE.search(dm.group(2))
            if vm is None:
                continue
            val_start = dm.start(2) + vm.start(1)
            val_end = dm.start(2) + vm.end(1)
            raw_val = _xml_unescape(vm.group(1))
            cm = _RESX_COMMENT_RE.search(dm.group(2))
            comment = _xml_unescape(cm.group(1).strip()) if cm else ""
            key = attrs.get("name") or f"data_{len(segs) + 1}"
            masked, protect = mask(raw_val, DEFAULT_OPTIONS)
            style: dict = {"key": key}
            if comment:
                style["context"] = comment
            segs.append(
                Segment(
                    id=f"rsx{len(segs) + 1:04d}",
                    type="string",
                    text=masked,
                    style=style,
                    loc={"start": val_start, "end": val_end, "key": key},
                    protect=protect,
                    status="pending" if has_translatable_text(masked) else "skip",
                )
            )
        return segs

    def encode(self, seg: Segment, final_text: str, doc: TextDoc) -> str:
        return _xml_escape(final_text)
