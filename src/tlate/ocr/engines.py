"""Pluggable OCR engine abstraction, adapters (tesserocr, Tesseract CLI, RapidOCR), and registry."""

from __future__ import annotations

import csv
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tlate.errors import DependencyMissingError
from tlate.languages import normalize_lang
from tlate.ocr.types import OcrBox

_TESS_LANG_MAP: dict[str, str] = {
    "auto": "eng",
    "en": "eng",
    "id": "ind",
    "ja": "jpn",
    "ar": "ara",
    "zh": "chi_sim",
    "zh-hans": "chi_sim",
    "zh-hant": "chi_tra",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "es": "spa",
    "pt": "por",
    "ru": "rus",
    "it": "ita",
    "nl": "nld",
    "vi": "vie",
    "th": "tha",
    "ms": "msa",
    "hi": "hin",
    "tr": "tur",
    "pl": "pol",
    "uk": "ukr",
    "he": "heb",
}


class OcrEngine(ABC):
    """Abstract OCR backend returning pixel-space ``OcrBox`` detections."""

    name: str = ""

    @abstractmethod
    def is_available(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def recognize(self, image: Any, *, lang: str = "auto") -> list[OcrBox]:
        raise NotImplementedError


def _poly_to_bbox(box: Any) -> tuple[float, float, float, float] | None:
    if box is None:
        return None
    if hasattr(box, "tolist"):
        box = box.tolist()
    if isinstance(box, (list, tuple)) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
        x0, y0, x1, y1 = (float(v) for v in box)
        return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if isinstance(box, (list, tuple)) and len(box) == 8 and all(isinstance(v, (int, float)) for v in box):
        xs = [float(box[i]) for i in range(0, 8, 2)]
        ys = [float(box[i]) for i in range(1, 8, 2)]
        return (min(xs), min(ys), max(xs), max(ys))
    if isinstance(box, (list, tuple)) and box and isinstance(box[0], (list, tuple)):
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def _clamp_conf(val: Any) -> float:
    try:
        c = float(val)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, min(1.0, c)), 4)


def _parse_rapidocr_result(raw: Any) -> list[OcrBox]:
    """Normalize RapidOCR v1/v2/v3 outputs (including numpy ndarrays) into ``list[OcrBox]``."""
    if raw is None:
        return []
    out: list[OcrBox] = []

    # RapidOCR v2+ object API: attributes .boxes, .txts, .scores (may be numpy ndarrays)
    if hasattr(raw, "boxes") and hasattr(raw, "txts"):
        raw_boxes = getattr(raw, "boxes", None)
        raw_txts = getattr(raw, "txts", None)
        raw_scores = getattr(raw, "scores", None)
        boxes = [] if raw_boxes is None else raw_boxes
        txts = [] if raw_txts is None else raw_txts
        scores = [1.0] * len(txts) if raw_scores is None else raw_scores
        for box, txt, score in zip(boxes, txts, scores):
            text = str(txt or "").strip()
            bbox = _poly_to_bbox(box)
            if text and bbox is not None:
                out.append(OcrBox(bbox=bbox, text=text, confidence=_clamp_conf(score)))
        return out

    # Tuple form (detections, elapsed)
    items = raw
    if (
        isinstance(raw, tuple)
        and len(raw) == 2
        and (raw[0] is None or isinstance(raw[0], (list, tuple)) or hasattr(raw[0], "tolist"))
    ):
        items = raw[0]
    if items is None or len(items) == 0:
        return []

    for entry in items:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        box = entry[0]
        txt = str(entry[1] or "").strip()
        score = entry[2] if len(entry) >= 3 else 1.0
        bbox = _poly_to_bbox(box)
        if txt and bbox is not None:
            out.append(OcrBox(bbox=bbox, text=txt, confidence=_clamp_conf(score)))
    return out


class RapidOcrEngine(OcrEngine):
    """Optional RapidOCR fallback backend (Apache-2.0; not installed by ``[ocr]``)."""

    name = "rapidocr"

    def __init__(self) -> None:
        self._instance: Any = None

    def is_available(self) -> bool:
        if "rapidocr" in sys.modules:
            return True
        if importlib.util.find_spec("rapidocr") is None:
            return False
        return any(
            importlib.util.find_spec(backend) is not None
            for backend in ("onnxruntime", "torch", "openvino", "paddle")
        )

    def _get_client(self):
        if self._instance is None:
            try:
                from rapidocr import RapidOCR  # type: ignore

                self._instance = RapidOCR()
            except Exception as exc:
                raise DependencyMissingError(
                    "RapidOCR runtime is unavailable. Install optional extra: pip install 'tlate[ocr]' "
                    "(uses tesserocr) or install rapidocr + an inference backend separately."
                ) from exc
        return self._instance

    def recognize(self, image: Any, *, lang: str = "auto") -> list[OcrBox]:
        _ = lang
        client = self._get_client()
        raw = client(image)
        return _parse_rapidocr_result(raw)


def _map_tesseract_lang(lang: str) -> str:
    norm = normalize_lang(lang, allow_auto=True)
    key = norm.lower()
    if key in _TESS_LANG_MAP:
        return _TESS_LANG_MAP[key]
    base = key.split("-", 1)[0]
    if base in _TESS_LANG_MAP:
        return _TESS_LANG_MAP[base]
    if len(base) == 3 and base.isalpha():
        return base
    return "eng"


def _candidate_tessdata_dirs() -> list[Path]:
    """Return ordered candidate directories where Tesseract ``*.traineddata`` files may reside."""
    candidates: list[Path] = []
    for env_key in ("TLATE_TESSDATA_DIR", "TESSDATA_PREFIX"):
        raw = (os.environ.get(env_key) or "").strip()
        if raw:
            p = Path(raw)
            candidates.append(p)
            candidates.append(p / "tessdata")

    tess_bin = shutil.which("tesseract")
    if tess_bin:
        bin_dir = Path(tess_bin).resolve().parent
        candidates.append(bin_dir / "tessdata")
        candidates.append(bin_dir.parent / "share" / "tessdata")

    if os.name == "nt":
        candidates.extend(
            [
                Path("C:/Program Files/Tesseract-OCR/tessdata"),
                Path("C:/Program Files (x86)/Tesseract-OCR/tessdata"),
            ]
        )
        local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Tesseract-OCR" / "tessdata")
            candidates.append(Path(local_app) / "Tesseract-OCR" / "tessdata")
    else:
        candidates.extend(
            [
                Path("/usr/share/tesseract-ocr/5/tessdata"),
                Path("/usr/share/tesseract-ocr/4.00/tessdata"),
                Path("/usr/share/tesseract-ocr/tessdata"),
                Path("/usr/share/tessdata"),
                Path("/usr/local/share/tessdata"),
                Path("/opt/homebrew/share/tessdata"),
            ]
        )
    candidates.append(Path.home() / ".local" / "share" / "tessdata")

    seen: set[str] = set()
    unique: list[Path] = []
    for c in candidates:
        key = str(c)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def find_tessdata_dir(tess_lang: str | None = None) -> Path | None:
    """Locate a ``tessdata`` directory containing ``<tess_lang>.traineddata`` (or any ``*.traineddata``)."""
    for d in _candidate_tessdata_dirs():
        if not d.is_dir():
            continue
        if tess_lang:
            if (d / f"{tess_lang}.traineddata").is_file():
                return d
        elif any(d.glob("*.traineddata")):
            return d
    return None


def _missing_tessdata_message(tess_lang: str, existing_dir: Path | None) -> str:
    if existing_dir is None:
        return (
            f"Tesseract language data ('{tess_lang}.traineddata') was not found. "
            "Supply tessdata locally and set TLATE_TESSDATA_DIR or TESSDATA_PREFIX, "
            "or ask the user for explicit consent before downloading Apache-2.0 tessdata_fast "
            "(https://github.com/tesseract-ocr/tessdata_fast)."
        )
    return (
        f"Tesseract language data '{tess_lang}.traineddata' was not found in '{existing_dir}'. "
        "Supply the traineddata file locally or ask the user for explicit consent before downloading "
        "Apache-2.0 tessdata_fast (https://github.com/tesseract-ocr/tessdata_fast)."
    )


class TesserocrEngine(OcrEngine):
    """Default local Tesseract C++ API backend via ``tesserocr`` (MIT; optional ``[ocr]`` extra)."""

    name = "tesserocr"

    def is_available(self) -> bool:
        has_pkg = "tesserocr" in sys.modules or importlib.util.find_spec("tesserocr") is not None
        if not has_pkg:
            return False
        return find_tessdata_dir() is not None

    def recognize(self, image: Any, *, lang: str = "auto") -> list[OcrBox]:
        try:
            import tesserocr  # type: ignore
        except ImportError as exc:
            raise DependencyMissingError(
                "tesserocr is not installed. Install optional extra: pip install 'tlate[ocr]'."
            ) from exc

        tess_lang = _map_tesseract_lang(lang)
        tessdata_dir = find_tessdata_dir(tess_lang)
        if tessdata_dir is None:
            raise DependencyMissingError(_missing_tessdata_message(tess_lang, find_tessdata_dir(None)))

        api_path = str(tessdata_dir).rstrip("/\\") + "/"
        out: list[OcrBox] = []
        with tesserocr.PyTessBaseAPI(path=api_path, lang=tess_lang) as api:
            if isinstance(image, (str, Path)):
                api.SetImageFile(str(image))
            else:
                api.SetImage(image)
            components = api.GetComponentImages(tesserocr.RIL.TEXTLINE, True)
            if not components:
                return []
            api.Recognize()
            for item in components:
                box = item[1]
                x = int(box["x"])
                y = int(box["y"])
                w = max(0, int(box["w"]))
                h = max(0, int(box["h"]))
                if w == 0 or h == 0:
                    continue
                api.SetRectangle(x, y, w, h)
                text = (api.GetUTF8Text() or "").strip()
                if not text:
                    continue
                conf = _clamp_conf(float(api.MeanTextConf()) / 100.0)
                out.append(OcrBox(bbox=(float(x), float(y), float(x + w), float(y + h)), text=text, confidence=conf))
        return out


def _parse_tesseract_data(data: dict) -> list[OcrBox]:
    """Group Tesseract TSV / word records into line-level ``OcrBox`` instances."""
    texts = data.get("text") or []
    n = len(texts)
    if n == 0:
        return []
    confs = data.get("conf") or [-1] * n
    lefts = data.get("left") or [0] * n
    tops = data.get("top") or [0] * n
    widths = data.get("width") or [0] * n
    heights = data.get("height") or [0] * n
    blocks = data.get("block_num")
    pars = data.get("par_num")
    lines = data.get("line_num")

    grouped: dict[tuple[int, int, int], list[tuple[float, float, float, float, str, float]]] = {}
    order: list[tuple[int, int, int]] = []
    for idx in range(n):
        word = str(texts[idx] or "").strip()
        if not word:
            continue
        try:
            raw_conf = float(confs[idx])
        except (TypeError, ValueError):
            raw_conf = -1.0
        conf = max(0.0, min(1.0, raw_conf / 100.0)) if raw_conf >= 0 else 0.0
        x0 = float(lefts[idx])
        y0 = float(tops[idx])
        x1 = x0 + max(0.0, float(widths[idx]))
        y1 = y0 + max(0.0, float(heights[idx]))
        key = (
            int(blocks[idx]) if blocks is not None else 0,
            int(pars[idx]) if pars is not None else 0,
            int(lines[idx]) if lines is not None else idx,
        )
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append((x0, y0, x1, y1, word, conf))

    out: list[OcrBox] = []
    for key in order:
        words = grouped[key]
        text = " ".join(w[4] for w in words).strip()
        if not text:
            continue
        x0 = min(w[0] for w in words)
        y0 = min(w[1] for w in words)
        x1 = max(w[2] for w in words)
        y1 = max(w[3] for w in words)
        avg_conf = sum(w[5] for w in words) / len(words)
        out.append(OcrBox(bbox=(x0, y0, x1, y1), text=text, confidence=round(avg_conf, 4)))
    return out


def _parse_tesseract_tsv(tsv_text: str) -> dict[str, list[str]]:
    """Parse ``tesseract ... tsv`` stdout into the column-dict format used by ``_parse_tesseract_data``."""
    cols: dict[str, list[str]] = {
        "block_num": [],
        "par_num": [],
        "line_num": [],
        "left": [],
        "top": [],
        "width": [],
        "height": [],
        "conf": [],
        "text": [],
    }
    reader = csv.DictReader(io.StringIO(tsv_text), delimiter="\t")
    for row in reader:
        if row.get("text") is None:
            continue
        for k in cols:
            cols[k].append(str(row.get(k) or ""))
    return cols


class TesseractOcrEngine(OcrEngine):
    """Tesseract OCR backend invoking the external ``tesseract`` CLI directly (no ``pytesseract``)."""

    name = "tesseract"

    def is_available(self) -> bool:
        return shutil.which("tesseract") is not None

    def recognize(self, image: Any, *, lang: str = "auto") -> list[OcrBox]:
        tess_bin = shutil.which("tesseract")
        if tess_bin is None:
            raise DependencyMissingError(
                "Tesseract OCR binary not found on PATH. Install Tesseract OCR or "
                "pip install 'tlate[ocr]' (uses tesserocr)."
            )

        tess_lang = _map_tesseract_lang(lang)
        cmd = [tess_bin]
        with tempfile.TemporaryDirectory() as td:
            if isinstance(image, (str, Path)):
                img_path = str(image)
            else:
                tmp_png = Path(td) / "page.png"
                image.save(tmp_png, format="PNG")
                img_path = str(tmp_png)
            cmd.extend([img_path, "stdout", "-l", tess_lang])
            tessdata_dir = os.environ.get("TLATE_TESSDATA_DIR") or os.environ.get("TESSDATA_PREFIX")
            if tessdata_dir:
                cmd.extend(["--tessdata-dir", tessdata_dir])
            cmd.append("tsv")
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )

        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            if "Failed loading language" in err or "Error opening data file" in err or "tessdata" in err.lower():
                raise DependencyMissingError(_missing_tessdata_message(tess_lang, find_tessdata_dir(None)))
            raise RuntimeError(f"tesseract CLI failed (exit {proc.returncode}): {err}")

        return _parse_tesseract_data(_parse_tesseract_tsv(proc.stdout))


_OCR_ENGINES: dict[str, Callable[[], OcrEngine]] = {}


def register_ocr_engine(name: str, factory: Callable[[], OcrEngine]) -> None:
    """Register an ``OcrEngine`` factory under ``name``."""
    _OCR_ENGINES[name.strip().lower()] = factory


def _ensure_builtin_engines() -> None:
    if "tesserocr" not in _OCR_ENGINES:
        register_ocr_engine("tesserocr", TesserocrEngine)
    if "tesseract" not in _OCR_ENGINES:
        register_ocr_engine("tesseract", TesseractOcrEngine)
    if "rapidocr" not in _OCR_ENGINES:
        register_ocr_engine("rapidocr", RapidOcrEngine)


def get_ocr_engine(name: str | None = None) -> OcrEngine:
    """Resolve an available ``OcrEngine`` from ``name``, ``TLATE_OCR_ENGINE``, or ``auto``."""
    _ensure_builtin_engines()
    chosen = (name or os.environ.get("TLATE_OCR_ENGINE") or "auto").strip().lower()
    if chosen == "auto":
        candidates = ["tesserocr", "tesseract", "rapidocr"] + [
            k for k in _OCR_ENGINES if k not in {"tesserocr", "tesseract", "rapidocr"}
        ]
        for cand in candidates:
            engine = _OCR_ENGINES[cand]()
            if engine.is_available():
                return engine
        if "tesserocr" in sys.modules or importlib.util.find_spec("tesserocr") is not None:
            raise DependencyMissingError(
                _missing_tessdata_message("eng", find_tessdata_dir(None))
            )
        raise DependencyMissingError(
            "No OCR engine is available. Install optional extra: "
            "pip install 'tlate[ocr]' (tesserocr, with local tessdata) or "
            "ensure the Tesseract CLI binary is on PATH."
        )

    if chosen not in _OCR_ENGINES:
        raise DependencyMissingError(
            f"Unknown OCR engine {chosen!r}. Supported: {', '.join(sorted(_OCR_ENGINES))}. "
            "Install optional extra: pip install 'tlate[ocr]'."
        )
    engine = _OCR_ENGINES[chosen]()
    if not engine.is_available():
        if chosen == "tesserocr":
            if "tesserocr" in sys.modules or importlib.util.find_spec("tesserocr") is not None:
                raise DependencyMissingError(_missing_tessdata_message("eng", find_tessdata_dir(None)))
            hint = "pip install 'tlate[ocr]' (and provide tessdata locally)"
        elif chosen == "tesseract":
            hint = "install the Tesseract CLI binary on PATH (or pip install 'tlate[ocr]')"
        else:
            hint = "install rapidocr + an inference backend, or use pip install 'tlate[ocr]'"
        raise DependencyMissingError(f"OCR engine {chosen!r} is not available: {hint}.")
    return engine
