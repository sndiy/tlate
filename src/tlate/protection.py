"""Shared protection detection, policy enforcement, and signature neutralization.

Works with pure Python stdlib even when optional extras (``[pdf]``, ``[office]``, ``[ocr]``)
are not installed. Contains zero decryption, password-cracking, or DRM-removal code.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from tlate.errors import EncryptedInputError, InputError
from tlate.limits import ResourceLimits, check_file_size, check_zip_safety

log = logging.getLogger("tlate")

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
EPUB_FONT_OBFUSCATION = frozenset(
    {
        "http://www.idpf.org/2008/embedding",
        "http://ns.adobe.com/pdf/enc#RC",
    }
)

PROTECTION_KINDS = (
    "encrypted_open",
    "drm",
    "edit_restricted",
    "signed",
    "macros_or_active",
)

ENCRYPTED_OPEN_MESSAGE = (
    "File is password-protected. Open it with the official app using your own password, "
    "save an unprotected copy, and run tlate on that copy."
)

LEGAL_NOTICE_MESSAGE = (
    "Legal/official document markers detected; this output is not a certified/sworn translation."
)

# PDF raw byte patterns (chunked scan; never logs raw document content)
_PDF_ENCRYPT_RE = re.compile(rb"/Encrypt\s*(?:\d+\s+\d+\s+R|<<)|/Filter\s*/Standard\b")
_PDF_PERM_P_RE = re.compile(rb"/P\s+(-?\d+)")
_PDF_SIG_PATTERNS: tuple[tuple[str, re.Pattern[bytes], str], ...] = (
    ("pdf:/Type/Sig", re.compile(rb"/Type\s*/Sig\b"), "PDF contains a /Type /Sig signature dictionary"),
    ("pdf:/FT/Sig", re.compile(rb"/FT\s*/Sig\b"), "PDF contains a /FT /Sig signature field"),
    ("pdf:/ByteRange", re.compile(rb"/ByteRange\s*\["), "PDF contains a signature /ByteRange array"),
    ("pdf:/DocMDP", re.compile(rb"/DocMDP\b"), "PDF contains /DocMDP certification permissions"),
    ("pdf:/UR3", re.compile(rb"/UR3\b"), "PDF contains /UR3 usage-rights signature"),
)
_PDF_ACTIVE_PATTERNS: tuple[tuple[str, re.Pattern[bytes], str], ...] = (
    (
        "pdf:/JavaScript",
        re.compile(rb"/JavaScript\b|/JS(?=\s|<<|\[|\(|/)"),
        "PDF contains /JavaScript or /JS action",
    ),
    ("pdf:/Launch", re.compile(rb"/Launch\b"), "PDF contains /Launch action"),
    (
        "pdf:/OpenAction",
        re.compile(rb"/OpenAction\s*<<[^>]{0,256}(?:/JS\b|/JavaScript\b|/Launch\b)"),
        "PDF contains JavaScript/Launch /OpenAction",
    ),
)

_ZIP_RMS_MARKERS = (
    "drmlicense",
    "rightsmanagement",
    "drmencrypteddataspace",
    "encryptedpackage",
    "dataspaces",
)

_OLE_RMS_MARKERS = (
    b"EncryptedPackage",
    "EncryptedPackage".encode("utf-16le"),
    b"DRMEncryptedDataSpace",
    "DRMEncryptedDataSpace".encode("utf-16le"),
    b"RightsManagement",
    "RightsManagement".encode("utf-16le"),
    b"Microsoft.Metadata.DRM",
    "Microsoft.Metadata.DRM".encode("utf-16le"),
)

_MACRO_CT_MARKERS = ("macroenabled", "vbaproject", "activex")
_DTD_DECL_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_ALGO_ATTR_RE = re.compile(r"Algorithm\s*=\s*[\"']([^\"']+)[\"']")

_HIGH_LEGAL_MARKERS = (
    "power of attorney",
    "last will and testament",
    "sworn translation",
    "sworn statement",
    "court order",
    "birth certificate",
    "marriage certificate",
    "death certificate",
    "affidavit",
    "notarized",
    "notarial",
    "notary",
    "subpoena",
    "plaintiff",
    "defendant",
    "witnesseth",
    "indemnification",
    "arbitration",
    "deed",
)
_MEDIUM_LEGAL_MARKERS = (
    "contract",
    "agreement",
    "certificate",
    "sworn",
    "court",
    "litigation",
    "jurisdiction",
    "whereas",
    "hereby",
    "statute",
    "covenant",
    "testament",
    "summons",
)
_HIGH_LEGAL_RE = re.compile(
    r"\b(" + "|".join(re.escape(m) for m in _HIGH_LEGAL_MARKERS) + r")\b",
    re.IGNORECASE,
)
_MEDIUM_LEGAL_RE = re.compile(
    r"\b(" + "|".join(re.escape(m) for m in _MEDIUM_LEGAL_MARKERS) + r")\b",
    re.IGNORECASE,
)
_XML_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class ProtectionDetection:
    """Single protection or active-content finding."""

    kind: str
    location: str
    evidence: str
    confidence: str = "high"

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "location": self.location,
            "evidence": self.evidence,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class LegalContentNotice:
    """Result of scanning text or a document for legal/official markers."""

    needed: bool
    markers: tuple[str, ...] = ()
    notice: str = ""

    def __bool__(self) -> bool:
        return self.needed

    def to_dict(self) -> dict[str, Any]:
        return {
            "needed": self.needed,
            "markers": list(self.markers),
            "notice": self.notice,
        }


@dataclass(frozen=True)
class ProtectionReport:
    """Structured result of ``detect_protection``."""

    path: str
    format_hint: str
    detections: tuple[ProtectionDetection, ...] = ()
    legal_notice_needed: bool = False
    legal_markers: tuple[str, ...] = ()

    def has_kind(self, kind: str) -> bool:
        return any(d.kind == kind for d in self.detections)

    def by_kind(self, kind: str) -> list[ProtectionDetection]:
        return [d for d in self.detections if d.kind == kind]

    @property
    def kinds(self) -> list[str]:
        return list(dict.fromkeys(d.kind for d in self.detections))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "path": self.path,
            "format_hint": self.format_hint,
            "kinds": self.kinds,
            "detections": [d.to_dict() for d in self.detections],
            "legal_notice_needed": self.legal_notice_needed,
            "legal_markers": list(self.legal_markers),
        }
        if self.legal_notice_needed:
            out["legal_notice"] = LEGAL_NOTICE_MESSAGE
        return out


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _attr_by_local(el: ET.Element, name: str) -> str | None:
    if name in el.attrib:
        return el.attrib[name]
    suffix = "}" + name
    for k, v in el.attrib.items():
        if k.endswith(suffix) or k == name:
            return v
    return None


def _parse_xml_safe_stdlib(data: bytes) -> ET.Element:
    """Parse XML bytes using stdlib ElementTree after rejecting DTD/ENTITY declarations."""
    if _DTD_DECL_RE.search(data[:8192]) or _DTD_DECL_RE.search(data):
        raise InputError("XML input contains disallowed DOCTYPE or ENTITY declaration")
    return ET.fromstring(data)


def _is_truthy_xml_flag(val: str | None) -> bool:
    if val is None:
        return False
    return val.strip().lower() in {"1", "true", "yes", "on"}


class LegalContentScanner:
    """Incremental line/chunk scanner for legal/official disclaimer markers."""

    def __init__(self) -> None:
        self._found: list[str] = []
        self._seen: set[str] = set()
        self._high_hit: bool = False
        self._medium_distinct: set[str] = set()
        self._heading_medium: bool = False

    def _add(self, marker: str) -> None:
        low = marker.lower()
        if low not in self._seen:
            self._seen.add(low)
            self._found.append(low)

    def feed(self, text: str) -> None:
        if not text:
            return
        for m in _HIGH_LEGAL_RE.finditer(text):
            self._high_hit = True
            self._add(m.group(1))
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            is_md_heading = line.startswith("#")
            words = line.lstrip("#").strip().split()
            is_title_line = is_md_heading or (0 < len(words) <= 8 and not line.endswith((".", "!", "?", ";")))
            for m in _MEDIUM_LEGAL_RE.finditer(line):
                term = m.group(1).lower()
                self._medium_distinct.add(term)
                self._add(term)
                if is_title_line:
                    self._heading_medium = True

    def result(self) -> LegalContentNotice:
        needed = self._high_hit or len(self._medium_distinct) >= 2 or self._heading_medium
        if not needed:
            return LegalContentNotice(needed=False)
        return LegalContentNotice(
            needed=True,
            markers=tuple(self._found[:12]),
            notice=LEGAL_NOTICE_MESSAGE,
        )


def detect_legal_content(text_or_path: str | Path) -> LegalContentNotice:
    """Inspect text or a document path for legal/official markers triggering a certification disclaimer."""
    if isinstance(text_or_path, Path):
        text = _extract_text_for_legal_scan(text_or_path)
    else:
        text = str(text_or_path)

    if not text.strip():
        return LegalContentNotice(needed=False)

    scanner = LegalContentScanner()
    scanner.feed(text)
    return scanner.result()


def _extract_text_for_legal_scan(path: Path, max_chars: int = 200_000) -> str:
    if not path.is_file():
        return ""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return ""

    if head == OLE_MAGIC:
        return ""

    suf = path.suffix.lower()
    if head.startswith(b"%PDF-") or suf == ".pdf":
        if importlib.util.find_spec("pymupdf") is not None:
            try:
                import pymupdf  # type: ignore

                doc = pymupdf.open(path)
                try:
                    if doc.needs_pass or doc.is_encrypted:
                        return ""
                    chunks: list[str] = []
                    total = 0
                    for idx, page in enumerate(doc):
                        if idx >= 20 or total >= max_chars:
                            break
                        txt = page.get_text("text") or ""
                        chunks.append(txt)
                        total += len(txt)
                    return "\n".join(chunks)[:max_chars]
                finally:
                    doc.close()
            except Exception:
                return ""
        if importlib.util.find_spec("pypdfium2") is not None:
            try:
                import pypdfium2 as pdfium  # type: ignore

                doc = pdfium.PdfDocument(str(path))
                try:
                    chunks = []
                    total = 0
                    for idx in range(min(len(doc), 20)):
                        if total >= max_chars:
                            break
                        page = doc[idx]
                        tp = None
                        try:
                            tp = page.get_textpage()
                            txt = tp.get_text_range() or ""
                            chunks.append(txt)
                            total += len(txt)
                        finally:
                            if tp is not None:
                                tp.close()
                            page.close()
                    return "\n".join(chunks)[:max_chars]
                finally:
                    doc.close()
            except Exception:
                return ""
        return ""

    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x01\x02") or suf in {".docx", ".pptx", ".xlsx", ".epub"}:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                if any(i.flag_bits & 0x1 for i in zf.infolist()):
                    return ""
                chunks = []
                total = 0
                for info in zf.infolist():
                    if info.is_dir() or total >= max_chars:
                        continue
                    low = info.filename.lower()
                    if not low.endswith((".xml", ".xhtml", ".html", ".htm")):
                        continue
                    if low.startswith("_rels/") or low.endswith(".rels") or low == "[content_types].xml":
                        continue
                    if info.file_size > 2_000_000:
                        continue
                    raw = zf.read(info.filename).decode("utf-8", "replace")
                    stripped = " ".join(_XML_TAG_RE.sub(" ", raw).split())
                    if stripped:
                        chunks.append(stripped)
                        total += len(stripped)
                return "\n".join(chunks)[:max_chars]
        except Exception:
            return ""

    try:
        return path.read_bytes()[:max_chars].decode("utf-8", "replace")
    except OSError:
        return ""


def _scan_pdf_raw(path: Path) -> dict[str, Any]:
    """Chunked, bounded-memory raw byte scan for PDF encryption, signatures, and JS/active actions."""
    has_encrypt = False
    perm_values: list[int] = []
    sig_hits: dict[str, tuple[str, str]] = {}
    active_hits: dict[str, tuple[str, str]] = {}

    chunk_size = 2 * 1024 * 1024
    overlap = 4096
    tail = b""

    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk_size)
            if not block:
                break
            buf = tail + block
            if _PDF_ENCRYPT_RE.search(buf):
                has_encrypt = True
                for m in _PDF_PERM_P_RE.finditer(buf):
                    try:
                        perm_values.append(int(m.group(1)))
                    except ValueError:
                        pass
            for loc, pat, ev in _PDF_SIG_PATTERNS:
                if loc not in sig_hits and pat.search(buf):
                    sig_hits[loc] = (loc, ev)
            for loc, pat, ev in _PDF_ACTIVE_PATTERNS:
                if loc not in active_hits and pat.search(buf):
                    active_hits[loc] = (loc, ev)
            tail = buf[-overlap:] if len(buf) > overlap else buf

    return {
        "has_encrypt": has_encrypt,
        "perm_values": perm_values,
        "sig_hits": list(sig_hits.values()),
        "active_hits": list(active_hits.values()),
    }


def _pdf_denied_perms_from_int(perms: int) -> list[str]:
    checks = (
        (8, "modify"),
        (16, "copy"),
        (32, "annotate"),
        (256, "form"),
        (1024, "assemble"),
    )
    return [name for bit, name in checks if not (perms & bit)]


def _detect_pdf(path: Path) -> tuple[list[ProtectionDetection], str]:
    detections: list[ProtectionDetection] = []
    seen: set[tuple[str, str]] = set()
    legal_text = ""

    def _add(kind: str, location: str, evidence: str, confidence: str = "high") -> None:
        key = (kind, location)
        if key not in seen:
            seen.add(key)
            detections.append(
                ProtectionDetection(kind=kind, location=location, evidence=evidence, confidence=confidence)
            )

    raw = _scan_pdf_raw(path)
    pymupdf_available = importlib.util.find_spec("pymupdf") is not None

    if pymupdf_available:
        import pymupdf  # type: ignore

        try:
            doc = pymupdf.open(path)
        except Exception as exc:
            raise InputError(f"cannot open PDF {path}: {exc}") from exc
        try:
            if doc.needs_pass or doc.is_encrypted:
                _add(
                    "encrypted_open",
                    "pdf:pymupdf",
                    "PDF requires a password to open",
                    "high",
                )
            else:
                denied = _pdf_denied_perms_from_int(int(doc.permissions))
                if raw["has_encrypt"] or denied:
                    detail = f"denied permissions: {', '.join(denied)}" if denied else "owner /Encrypt present"
                    _add(
                        "edit_restricted",
                        "pdf:/Encrypt",
                        f"PDF has permission restrictions ({detail})",
                        "high",
                    )

                if doc.get_sigflags() > 0:
                    _add("signed", "pdf:AcroForm/SigFlags", "PDF AcroForm indicates digital signature(s)", "high")
                for pg in doc:
                    for wg in pg.widgets():
                        if wg.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                            _add(
                                "signed",
                                "pdf:signature_widget",
                                f"PDF contains signature widget {wg.field_name!r}",
                                "high",
                            )
                            break
                cat = doc.pdf_catalog()
                perms_val = doc.xref_get_key(cat, "Perms")
                if perms_val[0] != "null" and ("DocMDP" in perms_val[1] or "UR3" in perms_val[1]):
                    _add("signed", "pdf:catalog/Perms", "PDF catalog contains /Perms signature permissions", "high")

                open_act = doc.xref_get_key(cat, "OpenAction")
                if open_act[0] != "null" and any(tok in open_act[1] for tok in ("/JS", "/JavaScript", "/Launch")):
                    _add("macros_or_active", "pdf:catalog/OpenAction", "PDF catalog /OpenAction triggers JS/Launch")
                names_val = doc.xref_get_key(cat, "Names")
                if names_val[0] != "null" and "/JavaScript" in names_val[1]:
                    _add("macros_or_active", "pdf:catalog/Names", "PDF catalog /Names contains /JavaScript")

                chunks: list[str] = []
                total = 0
                for idx, pg in enumerate(doc):
                    if idx >= 20 or total >= 200_000:
                        break
                    txt = pg.get_text("text") or ""
                    chunks.append(txt)
                    total += len(txt)
                legal_text = "\n".join(chunks)[:200_000]
        finally:
            doc.close()
    else:
        # Optional [pdf] is NOT installed: rely on pure-stdlib raw PDF scan + optional pypdfium2 open check.
        if raw["has_encrypt"]:
            pdfium_status = _try_pdfium_open_check(path)
            if pdfium_status == "openable":
                denied = _pdf_denied_perms_from_int(raw["perm_values"][0]) if raw["perm_values"] else []
                detail = f"denied permissions: {', '.join(denied)}" if denied else "/Encrypt present"
                _add(
                    "edit_restricted",
                    "pdf:/Encrypt",
                    f"PDF has permission restrictions ({detail})",
                    "high",
                )
            else:
                _add(
                    "encrypted_open",
                    "pdf:/Encrypt",
                    "PDF contains /Encrypt dictionary (user password required or unverified without [pdf])",
                    "high",
                )

    for loc, ev in raw["sig_hits"]:
        _add("signed", loc, ev, "high")
    for loc, ev in raw["active_hits"]:
        _add("macros_or_active", loc, ev, "high")

    return detections, legal_text


def _try_pdfium_open_check(path: Path) -> str:
    """Return 'openable', 'encrypted', or 'unavailable' using optional pypdfium2."""
    if importlib.util.find_spec("pypdfium2") is None:
        return "unavailable"
    try:
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(str(path))
        try:
            _ = len(doc)
            return "openable"
        finally:
            doc.close()
    except Exception as exc:
        msg = str(exc).lower()
        if "password" in msg or "encrypt" in msg:
            return "encrypted"
        return "unavailable"


def _detect_zip_container(
    path: Path,
    fmt: str | None,
    limits: ResourceLimits | None,
) -> tuple[list[ProtectionDetection], str, str]:
    check_zip_safety(path, limits)
    detections: list[ProtectionDetection] = []
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, location: str, evidence: str, confidence: str = "high") -> None:
        key = (kind, location)
        if key not in seen:
            seen.add(key)
            detections.append(
                ProtectionDetection(kind=kind, location=location, evidence=evidence, confidence=confidence)
            )

    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise InputError(f"not a valid ZIP/OOXML/EPUB archive: {path}") from exc

    legal_chunks: list[str] = []
    legal_chars = 0
    inferred_fmt = fmt or path.suffix.lower().lstrip(".") or "zip"

    with zf:
        infos = zf.infolist()
        encrypted_entries = [i.filename for i in infos if (i.flag_bits & 0x1)]
        if encrypted_entries:
            _add(
                "encrypted_open",
                "zip:central-directory",
                f"password-encrypted ZIP entries: {', '.join(encrypted_entries[:5])}",
                "high",
            )

        names = [i.filename for i in infos if not i.is_dir()]
        encrypted_set = set(encrypted_entries)
        lower_map = {n.lower(): n for n in names}

        for n in names:
            low = n.lower()
            if any(m in low for m in _ZIP_RMS_MARKERS):
                _add("encrypted_open", f"zip:{n}", f"RMS/IRM protection entry {n}", "high")

        is_epub = inferred_fmt == "epub"
        if not is_epub and "mimetype" in lower_map and lower_map["mimetype"] not in encrypted_set:
            if b"application/epub+zip" in zf.read(lower_map["mimetype"])[:64]:
                is_epub = True
                inferred_fmt = "epub"

        if not is_epub and inferred_fmt not in {"docx", "pptx", "xlsx"}:
            if any(n.startswith("word/") for n in names):
                inferred_fmt = "docx"
            elif any(n.startswith("ppt/") for n in names):
                inferred_fmt = "pptx"
            elif any(n.startswith("xl/") for n in names):
                inferred_fmt = "xlsx"

        # EPUB DRM and signature checks
        if is_epub or "meta-inf/rights.xml" in lower_map or "meta-inf/encryption.xml" in lower_map:
            if "meta-inf/rights.xml" in lower_map:
                _add(
                    "drm",
                    f"zip:{lower_map['meta-inf/rights.xml']}",
                    "EPUB contains META-INF/rights.xml (DRM)",
                    "high",
                )
            if "meta-inf/encryption.xml" in lower_map:
                enc_name = lower_map["meta-inf/encryption.xml"]
                if enc_name in encrypted_set:
                    _add("drm", f"zip:{enc_name}", "EPUB META-INF/encryption.xml is encrypted", "high")
                else:
                    enc_bytes = zf.read(enc_name)
                    algos = _extract_epub_encryption_algorithms(enc_bytes)
                    unknown = [a for a in algos if a not in EPUB_FONT_OBFUSCATION]
                    if not algos or unknown:
                        detail = ", ".join(unknown) if unknown else "no EncryptionMethod Algorithm found"
                        _add(
                            "drm",
                            f"zip:{enc_name}",
                            f"EPUB META-INF/encryption.xml contains encrypted resources ({detail})",
                            "high",
                        )
            if "meta-inf/signatures.xml" in lower_map:
                _add(
                    "signed",
                    f"zip:{lower_map['meta-inf/signatures.xml']}",
                    "EPUB contains META-INF/signatures.xml digital signature",
                    "high",
                )

        # OOXML edit restrictions (pure-stdlib ElementTree; no lxml required)
        if "word/settings.xml" in lower_map and lower_map["word/settings.xml"] not in encrypted_set:
            _scan_word_settings(zf.read(lower_map["word/settings.xml"]), lower_map["word/settings.xml"], _add)

        if "xl/workbook.xml" in lower_map and lower_map["xl/workbook.xml"] not in encrypted_set:
            _scan_xlsx_workbook(zf.read(lower_map["xl/workbook.xml"]), lower_map["xl/workbook.xml"], _add)

        for n in sorted(names):
            low = n.lower()
            if re.match(r"^xl/worksheets/[^/]+\.xml$", low) and n not in encrypted_set:
                _scan_xlsx_sheet(zf.read(n), n, _add)

        if "ppt/presentation.xml" in lower_map and lower_map["ppt/presentation.xml"] not in encrypted_set:
            _scan_pptx_presentation(zf.read(lower_map["ppt/presentation.xml"]), lower_map["ppt/presentation.xml"], _add)

        # OOXML signatures
        for n in sorted(names):
            low = n.lower()
            if low.startswith("_xmlsignatures/") or "/_xmlsignatures/" in low:
                _add("signed", f"zip:{n}", f"OOXML digital signature part {n}", "high")
            elif low.endswith(".rels") and n not in encrypted_set:
                _scan_rels_for_signatures(zf.read(n), n, _add)

        # OOXML macros or ActiveX (report only)
        for n in sorted(names):
            low = n.lower()
            if low.endswith("vbaproject.bin"):
                _add("macros_or_active", f"zip:{n}", f"VBA macro project {n}", "high")
            elif low.startswith("activex/") or "/activex/" in low:
                _add("macros_or_active", f"zip:{n}", f"ActiveX control part {n}", "high")
        if "[content_types].xml" in lower_map and lower_map["[content_types].xml"] not in encrypted_set:
            _scan_content_types_for_macros(
                zf.read(lower_map["[content_types].xml"]),
                lower_map["[content_types].xml"],
                _add,
            )

        # Legal-content text sample when readable
        if not any(d.kind in {"encrypted_open", "drm"} for d in detections):
            for info in infos:
                if info.is_dir() or info.filename in encrypted_set or legal_chars >= 200_000:
                    continue
                low = info.filename.lower()
                if not low.endswith((".xml", ".xhtml", ".html", ".htm")):
                    continue
                if low.startswith("_rels/") or low.endswith(".rels") or low == "[content_types].xml":
                    continue
                if info.file_size > 2_000_000:
                    continue
                raw_txt = zf.read(info.filename).decode("utf-8", "replace")
                plain = " ".join(_XML_TAG_RE.sub(" ", raw_txt).split())
                if plain:
                    legal_chunks.append(plain)
                    legal_chars += len(plain)

    return detections, inferred_fmt, "\n".join(legal_chunks)[:200_000]


def _extract_epub_encryption_algorithms(data: bytes) -> list[str]:
    try:
        root = _parse_xml_safe_stdlib(data)
        algos: list[str] = []
        for el in root.iter():
            if _local_tag(el.tag) == "EncryptionMethod":
                alg = el.get("Algorithm")
                if alg:
                    algos.append(alg.strip())
        if algos:
            return algos
    except (ET.ParseError, InputError):
        pass
    return _ALGO_ATTR_RE.findall(data.decode("utf-8", "replace"))


def _scan_word_settings(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError as exc:
        raise InputError(f"malformed XML in {part}: {exc}") from exc
    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "documentProtection":
            enf = _attr_by_local(el, "enforcement")
            if enf is not None and enf.strip().lower() in {"0", "false"}:
                continue
            edit = _attr_by_local(el, "edit") or "unspecified"
            add_fn(
                "edit_restricted",
                f"zip:{part}",
                f"DOCX w:documentProtection (edit={edit}, enforcement={enf or 'default'})",
                "high",
            )
        elif lt == "writeProtection":
            add_fn("edit_restricted", f"zip:{part}", "DOCX w:writeProtection", "high")
        elif lt == "readOnlyRecommended":
            val = _attr_by_local(el, "val")
            if val is None or _is_truthy_xml_flag(val):
                add_fn("edit_restricted", f"zip:{part}", "DOCX w:readOnlyRecommended", "high")


def _scan_xlsx_workbook(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError as exc:
        raise InputError(f"malformed XML in {part}: {exc}") from exc
    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "workbookProtection":
            add_fn("edit_restricted", f"zip:{part}", "XLSX workbookProtection", "high")
        elif lt == "fileSharing":
            ro = _attr_by_local(el, "readOnlyRecommended")
            rp = _attr_by_local(el, "reservationPassword")
            if _is_truthy_xml_flag(ro) or rp is not None or ro is None:
                add_fn("edit_restricted", f"zip:{part}", "XLSX fileSharing readOnlyRecommended", "high")


def _scan_xlsx_sheet(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError as exc:
        raise InputError(f"malformed XML in {part}: {exc}") from exc
    for el in root.iter():
        if _local_tag(el.tag) == "sheetProtection":
            sheet_flag = _attr_by_local(el, "sheet")
            if sheet_flag is not None and sheet_flag.strip().lower() in {"0", "false"}:
                continue
            add_fn("edit_restricted", f"zip:{part}", f"XLSX sheetProtection in {part}", "high")


def _scan_pptx_presentation(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError as exc:
        raise InputError(f"malformed XML in {part}: {exc}") from exc
    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "modifyVerifier":
            add_fn("edit_restricted", f"zip:{part}", "PPTX p:modifyVerifier write protection", "high")
        elif lt == "fileSharing":
            ro = _attr_by_local(el, "readOnlyRecommended")
            if _is_truthy_xml_flag(ro) or ro is None:
                add_fn("edit_restricted", f"zip:{part}", "PPTX fileSharing readOnlyRecommended", "high")


def _scan_rels_for_signatures(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError:
        return
    for el in root.iter():
        if _local_tag(el.tag) == "Relationship":
            rtype = (el.get("Type") or "").lower()
            if "digital-signature" in rtype:
                add_fn("signed", f"zip:{part}", f"OOXML digital-signature relationship in {part}", "high")


def _scan_content_types_for_macros(data: bytes, part: str, add_fn) -> None:
    try:
        root = _parse_xml_safe_stdlib(data)
    except ET.ParseError:
        return
    for el in root.iter():
        ct = (el.get("ContentType") or "").lower()
        if any(tok in ct for tok in _MACRO_CT_MARKERS):
            add_fn("macros_or_active", f"zip:{part}", f"Macro/ActiveX content type: {el.get('ContentType')}", "high")


def detect_protection(
    path: Path,
    fmt: str | None = None,
    *,
    limits: ResourceLimits | None = None,
) -> ProtectionReport:
    """Detect encryption, DRM, edit restrictions, digital signatures, and macros/active content.

    Pure-stdlib compatible even when optional extras (``[pdf]``, ``[office]``, ``[ocr]``) are missing.
    """
    path = Path(path)
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    check_file_size(path, limits)

    with open(path, "rb") as fh:
        head = fh.read(8)

    ext_hint = (fmt or path.suffix.lower().lstrip(".") or "unknown").lower()

    if head == OLE_MAGIC:
        sample = path.read_bytes()[: 2 * 1024 * 1024]
        has_rms = any(marker in sample for marker in _OLE_RMS_MARKERS)
        ev = (
            "OLE compound container with encrypted OOXML / RMS markers"
            if has_rms
            else "OLE compound container (encrypted Office file or legacy binary format)"
        )
        return ProtectionReport(
            path=str(path),
            format_hint=ext_hint,
            detections=(ProtectionDetection(kind="encrypted_open", location="ole:header", evidence=ev),),
        )

    is_pdf = ext_hint == "pdf" or head.startswith(b"%PDF-")
    if is_pdf:
        detections, legal_text = _detect_pdf(path)
        legal = detect_legal_content(legal_text) if legal_text else LegalContentNotice(needed=False)
        return ProtectionReport(
            path=str(path),
            format_hint="pdf",
            detections=tuple(detections),
            legal_notice_needed=legal.needed,
            legal_markers=legal.markers,
        )

    is_zip = head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x01\x02") or ext_hint in {
        "docx",
        "pptx",
        "xlsx",
        "epub",
    }
    if is_zip:
        detections, inferred_fmt, legal_text = _detect_zip_container(path, fmt, limits)
        legal = detect_legal_content(legal_text) if legal_text else LegalContentNotice(needed=False)
        return ProtectionReport(
            path=str(path),
            format_hint=inferred_fmt,
            detections=tuple(detections),
            legal_notice_needed=legal.needed,
            legal_markers=legal.markers,
        )

    # Text / HTML / Markdown / i18n / Subtitles
    try:
        text_sample = path.read_bytes()[:200_000].decode("utf-8", "replace")
    except OSError:
        text_sample = ""
    legal = detect_legal_content(text_sample)
    return ProtectionReport(
        path=str(path),
        format_hint=ext_hint,
        detections=(),
        legal_notice_needed=legal.needed,
        legal_markers=legal.markers,
    )


def enforce_protection_policy(
    path: Path,
    *,
    command: str,
    fmt: str | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    limits: ResourceLimits | None = None,
) -> ProtectionReport:
    """Enforce the shared protection policy matrix across CLI commands and pipelines."""
    report = detect_protection(path, fmt=fmt, limits=limits)

    if report.has_kind("encrypted_open"):
        raise EncryptedInputError(ENCRYPTED_OPEN_MESSAGE)

    drm_items = report.by_kind("drm")
    if drm_items:
        details = "; ".join(d.evidence for d in drm_items)
        raise EncryptedInputError(
            f"{path.name} has DRM or encrypted resources ({details}). Refusing; tlate never removes DRM."
        )

    edit_items = report.by_kind("edit_restricted")
    if edit_items:
        for d in edit_items:
            log.warning("Edit restriction detected (%s): %s", d.location, d.evidence)
        if command not in {"inspect", "compare"}:
            if not allow_edit_restricted:
                details = "; ".join(d.evidence for d in edit_items)
                raise EncryptedInputError(
                    f"{path.name} is edit-restricted ({details}). "
                    "Pass --allow-edit-restricted to acknowledge authorization to translate this file."
                )
            if command == "apply" and report.format_hint == "pdf":
                raise EncryptedInputError(
                    f"Cannot apply translations to edit-restricted PDF {path.name}: "
                    "rewriting a PDF would alter or strip its /Encrypt protection dictionary."
                )

    signed_items = report.by_kind("signed")
    if signed_items:
        for d in signed_items:
            log.warning("Digital signature detected (%s): %s", d.location, d.evidence)
        if command not in {"inspect", "compare"} and not allow_signed:
            details = "; ".join(d.evidence for d in signed_items)
            raise EncryptedInputError(
                f"{path.name} is digitally signed ({details}). "
                "Pass --allow-signed to acknowledge that the original signature will not be valid "
                "for the translated output."
            )

    for d in report.by_kind("macros_or_active"):
        log.warning("Active content/macros detected (report only, never executed) at %s: %s", d.location, d.evidence)

    if report.legal_notice_needed:
        log.warning("%s (markers: %s)", LEGAL_NOTICE_MESSAGE, ", ".join(report.legal_markers))

    return report


def _serialize_xml_preserving_default_ns(root: ET.Element) -> bytes:
    if root.tag.startswith("{") and "}" in root.tag:
        ns = root.tag[1:].split("}", 1)[0]
        ET.register_namespace("", ns)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def neutralize_ooxml_rels_xml(data: bytes) -> bytes:
    """Remove digital-signature Relationship entries from a .rels XML payload."""
    root = _parse_xml_safe_stdlib(data)
    changed = False
    for child in list(root):
        if _local_tag(child.tag) == "Relationship":
            rtype = (child.get("Type") or "").lower()
            if "digital-signature" in rtype:
                root.remove(child)
                changed = True
    if not changed:
        return data
    return _serialize_xml_preserving_default_ns(root)


def neutralize_ooxml_content_types_xml(data: bytes) -> bytes:
    """Remove digital-signature Overrides and .sigs Default entries from [Content_Types].xml."""
    root = _parse_xml_safe_stdlib(data)
    changed = False
    for child in list(root):
        lt = _local_tag(child.tag)
        ct = (child.get("ContentType") or "").lower()
        if lt == "Override":
            pn = (child.get("PartName") or "").lower()
            if pn.startswith("/_xmlsignatures/") or "digital-signature" in ct:
                root.remove(child)
                changed = True
        elif lt == "Default":
            ext = (child.get("Extension") or "").lower()
            if ext == "sigs" and "digital-signature" in ct:
                root.remove(child)
                changed = True
    if not changed:
        return data
    return _serialize_xml_preserving_default_ns(root)


def verify_clean_zip_bytes(data: bytes) -> None:
    """Verify ZIP-based output bytes open cleanly and have valid XML parts without remaining signatures."""
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            low = info.filename.lower()
            if low.startswith("_xmlsignatures/") or low == "meta-inf/signatures.xml":
                raise InputError(f"signature part remained in neutralized output: {info.filename}")
            if low.endswith((".xml", ".rels", ".xhtml", ".opf")):
                _parse_xml_safe_stdlib(zf.read(info.filename))
