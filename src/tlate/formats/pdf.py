"""PDF handler built on the pluggable ``PdfEngine`` abstraction.

Default engine: optional PyMuPDF extra ``[pdf]`` (AGPL-3.0 or Artifex commercial license;
never vendored). Encrypted/password-protected PDFs are refused. Scanned PDFs (no text layer)
are flagged during ``inspect`` and require OCR before translation (lower layout fidelity).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.pdf import PdfEdit, PdfEngine, get_engine
from tlate.protect import DEFAULT_OPTIONS, has_translatable_text, mask, restore
from tlate.protection import enforce_protection_policy
from tlate.segments import Segment


class PdfHandler(FormatHandler):
    name = "pdf"
    extensions = (".pdf",)
    stability = "beta"
    extra = "pdf"

    def __init__(self, engine: PdfEngine | None = None):
        self._engine = engine

    def _get_engine(self) -> PdfEngine:
        return self._engine if self._engine is not None else get_engine()

    def missing_dependencies(self) -> list[str]:
        if self._engine is not None:
            return [] if self._engine.is_available() else [self._engine.name]
        try:
            get_engine()
            return []
        except Exception:
            return ["pymupdf"]

    def check_access(self, path: Path) -> None:
        enforce_protection_policy(path, command="inspect", fmt="pdf")
        self._get_engine().check_access(path)

    def inspect_info(self, path: Path) -> dict:
        return self._get_engine().inspect(path)

    def unit_count(self, path: Path) -> tuple[int, str]:
        return self._get_engine().page_count(path), "pages"

    def iter_extract(self, path: Path) -> Iterator[Segment]:
        engine = self._get_engine()
        for idx, b in enumerate(engine.iter_extract_blocks(path), 1):
            masked, protect = mask(b.text, DEFAULT_OPTIONS)
            yield Segment(
                id=f"pdf{idx:04d}",
                type="block",
                text=masked,
                style={
                    "font_size": b.font_size,
                    "color_rgb": list(b.color_rgb),
                    "bold": b.bold,
                    "italic": b.italic,
                    "serif": b.serif,
                    "role": b.role,
                    "align": b.align,
                    "indent": b.indent,
                    "font_name": b.font_name,
                    "rotation": b.rotation,
                },
                loc={"page": b.page, "block_no": b.block_no, "bbox": list(b.bbox)},
                protect=protect,
                status="pending" if has_translatable_text(masked) else "skip",
            )
        for bm in engine.extract_bookmarks(path):
            title = str(bm.get("title", ""))
            if not title.strip():
                continue
            bm_idx = int(bm["index"])
            masked, protect = mask(title, DEFAULT_OPTIONS)
            yield Segment(
                id=f"pdfbm{bm_idx:04d}",
                type="bookmark",
                text=masked,
                style={"level": int(bm.get("level", 1))},
                loc={"bookmark_index": bm_idx, "page": int(bm.get("page", 1))},
                protect=protect,
                status="pending" if has_translatable_text(masked) else "skip",
            )

    def extract(self, path: Path) -> list[Segment]:
        return list(self.iter_extract(path))

    def render(self, path, segments, translations, options: ApplyOptions):
        edits: list[PdfEdit] = []
        bm_map: dict[int, str] = {}
        for seg in segments:
            tr = translations.get(seg.id)
            if tr is None:
                continue
            final = restore(tr, seg.protect)
            if seg.type == "bookmark" and "bookmark_index" in seg.loc:
                bm_map[int(seg.loc["bookmark_index"])] = final
                continue
            edits.append(
                PdfEdit(
                    page=int(seg.loc["page"]),
                    segment_id=seg.id,
                    bbox=tuple(float(v) for v in seg.loc["bbox"]),
                    text=final,
                    font_size=float(seg.style.get("font_size", 11.0)),
                    color_rgb=tuple(float(v) for v in seg.style.get("color_rgb", [0.0, 0.0, 0.0])),
                    bold=bool(seg.style.get("bold", False)),
                    italic=bool(seg.style.get("italic", False)),
                    serif=bool(seg.style.get("serif", False)),
                    ocr_source=seg.style.get("ocr_source") or seg.loc.get("source"),
                    role=str(seg.style.get("role", "body")),
                    align=str(seg.style.get("align", "left")),
                    indent=float(seg.style.get("indent", 0.0)),
                    line_height=float(seg.style.get("line_height", 1.15)),
                    font_name=str(seg.style.get("font_name", "")),
                    rotation=float(seg.style.get("rotation", 0.0)),
                    target_lang=options.lang or "und",
                )
            )
        if not edits and not bm_map and not options.neutralize_signatures:
            return Path(path).read_bytes(), RenderReport()
        engine = self._get_engine()
        kwargs: dict = {}
        if bm_map:
            kwargs["bookmarks"] = bm_map
        if options.neutralize_signatures:
            kwargs["neutralize_signatures"] = True
        if options.allow_extra_pages:
            kwargs["allow_extra_pages"] = True
        res = engine.apply_edits(path, edits, **kwargs)
        metadata: dict = {}
        if res.role_changes:
            metadata["role_changes"] = res.role_changes
        if res.layout_summary:
            metadata["layout_summary"] = res.layout_summary
        return res.data, RenderReport(flags=res.flags, notes=res.notes, metadata=metadata)

    def iter_qa_chunks(self, path: Path) -> Iterator[str]:
        return self._get_engine().iter_plain_text(path)

    def qa_text(self, path: Path) -> str:
        return self._get_engine().extract_plain_text(path)
