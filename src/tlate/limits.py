"""Resource limits and ZIP/image safety guards (Phase P3b).

All resource-limit refusals raise ``ResourceLimitError`` (a subclass of ``SafetyError``, exit code 4).
Path traversal in archives raises ``SafetyError`` (exit code 4).
"""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tlate.errors import InputError, ResourceLimitError, SafetyError, UsageError

if TYPE_CHECKING:
    from tlate.segments import Segment

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_RATIO_MIN_FILE_BYTES = 1_048_576


def _parse_int_env(name: str, default: int, override: int | None) -> int:
    if override is not None:
        return int(override)
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise UsageError(f"invalid integer for {name}: {raw!r}") from exc


def _parse_float_env(name: str, default: float, override: float | None) -> float:
    if override is not None:
        return float(override)
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise UsageError(f"invalid number for {name}: {raw!r}") from exc


@dataclass(frozen=True)
class ResourceLimits:
    """Configurable upper bounds to guard against zip bombs, giant PDFs, and oversized images."""

    max_file_bytes: int = 200 * 1024 * 1024
    max_pages: int = 2000
    max_segments: int = 100_000
    max_zip_uncompressed_bytes: int = 500 * 1024 * 1024
    max_zip_ratio: float = 100.0
    max_zip_entries: int = 50_000
    max_image_pixels: int = 50_000_000
    max_segment_chars: int = 8_000

    @classmethod
    def from_env(
        cls,
        *,
        max_file_bytes: int | None = None,
        max_pages: int | None = None,
        max_segments: int | None = None,
        max_zip_uncompressed_bytes: int | None = None,
        max_zip_ratio: float | None = None,
        max_zip_entries: int | None = None,
        max_image_pixels: int | None = None,
        max_segment_chars: int | None = None,
    ) -> ResourceLimits:
        """Build ``ResourceLimits`` with optional CLI overrides and ``TLATE_MAX_*`` env fallbacks."""
        defaults = cls()
        return cls(
            max_file_bytes=_parse_int_env("TLATE_MAX_FILE_BYTES", defaults.max_file_bytes, max_file_bytes),
            max_pages=_parse_int_env("TLATE_MAX_PAGES", defaults.max_pages, max_pages),
            max_segments=_parse_int_env("TLATE_MAX_SEGMENTS", defaults.max_segments, max_segments),
            max_zip_uncompressed_bytes=_parse_int_env(
                "TLATE_MAX_ZIP_UNCOMPRESSED_BYTES",
                defaults.max_zip_uncompressed_bytes,
                max_zip_uncompressed_bytes,
            ),
            max_zip_ratio=_parse_float_env("TLATE_MAX_ZIP_RATIO", defaults.max_zip_ratio, max_zip_ratio),
            max_zip_entries=_parse_int_env("TLATE_MAX_ZIP_ENTRIES", defaults.max_zip_entries, max_zip_entries),
            max_image_pixels=_parse_int_env(
                "TLATE_MAX_IMAGE_PIXELS", defaults.max_image_pixels, max_image_pixels
            ),
            max_segment_chars=_parse_int_env(
                "TLATE_MAX_SEGMENT_CHARS", defaults.max_segment_chars, max_segment_chars
            ),
        )


def _resolve_limits(limits: ResourceLimits | None) -> ResourceLimits:
    return limits if limits is not None else ResourceLimits.from_env()


def check_file_size(path: Path, limits: ResourceLimits | None = None) -> int:
    """Verify ``path`` does not exceed ``max_file_bytes``. Returns file size in bytes."""
    path = Path(path)
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    lim = _resolve_limits(limits)
    size = path.stat().st_size
    if size > lim.max_file_bytes:
        raise ResourceLimitError(
            f"{path.name} is {size:,} bytes, exceeding max_file_bytes limit ({lim.max_file_bytes:,} bytes)"
        )
    return size


def check_page_count(count: int, limits: ResourceLimits | None = None) -> None:
    """Raise ``ResourceLimitError`` if ``count`` exceeds ``max_pages``."""
    lim = _resolve_limits(limits)
    if count > lim.max_pages:
        raise ResourceLimitError(f"page count ({count}) exceeds max_pages limit ({lim.max_pages})")


def check_segment_count(count: int, limits: ResourceLimits | None = None) -> None:
    """Raise ``ResourceLimitError`` if ``count`` exceeds ``max_segments``."""
    lim = _resolve_limits(limits)
    if count > lim.max_segments:
        raise ResourceLimitError(f"segment count ({count}) exceeds max_segments limit ({lim.max_segments})")


def check_image_pixels(width: int, height: int, limits: ResourceLimits | None = None) -> None:
    """Raise ``ResourceLimitError`` if ``width * height`` exceeds ``max_image_pixels``."""
    lim = _resolve_limits(limits)
    if width < 0 or height < 0:
        raise ResourceLimitError(f"invalid negative image dimensions: {width}x{height}")
    pixels = width * height
    if pixels > lim.max_image_pixels:
        raise ResourceLimitError(
            f"image pixel count ({pixels:,} px, {width}x{height}) exceeds "
            f"max_image_pixels limit ({lim.max_image_pixels:,})"
        )


def _is_unsafe_zip_member(filename: str) -> bool:
    if "\x00" in filename:
        return True
    norm = filename.replace("\\", "/")
    if norm.startswith("/") or _DRIVE_PREFIX_RE.match(norm):
        return True
    parts = [p for p in norm.split("/") if p]
    return ".." in parts


def check_zip_safety(path: Path, limits: ResourceLimits | None = None) -> None:
    """Inspect ZIP central directory before reading any member bytes.

    Refuses path traversal entries (``SafetyError``) as well as excessive entry counts,
    uncompressed sizes, or compression ratios (``ResourceLimitError``).
    """
    path = Path(path)
    lim = _resolve_limits(limits)
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise InputError(f"not a valid ZIP archive: {path}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > lim.max_zip_entries:
            raise ResourceLimitError(
                f"{path.name} has {len(infos)} ZIP entries, exceeding max_zip_entries ({lim.max_zip_entries})"
            )
        total_uncompressed = 0
        for info in infos:
            if _is_unsafe_zip_member(info.filename):
                raise SafetyError(f"unsafe ZIP member path in {path.name}: {info.filename!r}")
            total_uncompressed += info.file_size
            if total_uncompressed > lim.max_zip_uncompressed_bytes:
                raise ResourceLimitError(
                    f"{path.name} uncompressed size exceeds max_zip_uncompressed_bytes "
                    f"({lim.max_zip_uncompressed_bytes:,} bytes)"
                )
            if info.file_size > _RATIO_MIN_FILE_BYTES:
                ratio = info.file_size / max(info.compress_size, 1)
                if ratio > lim.max_zip_ratio:
                    raise ResourceLimitError(
                        f"{path.name} member {info.filename!r} compression ratio {ratio:.1f}:1 "
                        f"exceeds max_zip_ratio ({lim.max_zip_ratio:.1f}:1)"
                    )


def flag_oversized_segment(seg: Segment, limits: ResourceLimits | None = None) -> Segment:
    """Flag segments longer than ``max_segment_chars`` without altering or truncating text."""
    lim = _resolve_limits(limits)
    if len(seg.text) > lim.max_segment_chars:
        flags = seg.style.setdefault("review_flags", [])
        if "oversized_segment" not in flags:
            flags.append("oversized_segment")
        seg.style["char_count"] = len(seg.text)
    return seg
