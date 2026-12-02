"""Safety invariants: never overwrite, hash sources, record and verify outputs.

Every file this package produces is created with exclusive mode (``open(path, "xb")``),
so an existing file can never be replaced, even under a race.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import time
from pathlib import Path

from tlate import __version__
from tlate.errors import InputError, OverwriteRefusedError, SafetyError

MANIFEST = "MANIFEST.json"
OUTPUTS_LOG = "reports/outputs.jsonl"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# EPUB font obfuscation algorithms are not DRM; anything else in encryption.xml is treated as DRM.
EPUB_FONT_OBFUSCATION = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_new_bytes(path: Path, data: bytes) -> Path:
    """Create ``path`` with ``data``. Raises OverwriteRefusedError if it already exists."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "xb") as fh:
            fh.write(data)
    except FileExistsError as exc:
        raise OverwriteRefusedError(f"refusing to overwrite existing file: {path}") from exc
    return path


def write_new_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    return write_new_bytes(path, text.encode(encoding))


def append_jsonl(path: Path, record: dict) -> None:
    """Append-only log write (never truncates existing content)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def unique_path(target: Path) -> Path:
    """Return ``target`` or ``<stem>-N<suffix>`` that does not exist yet."""
    target = Path(target)
    if not target.exists():
        return target
    i = 2
    while True:
        cand = target.with_name(f"{target.stem}-{i}{target.suffix}")
        if not cand.exists():
            return cand
        i += 1


def ensure_distinct_output(source: Path, out: Path) -> None:
    src, dst = Path(source).resolve(), Path(out).resolve()
    if src == dst:
        raise SafetyError(f"output path is the source file itself: {dst}")
    if dst.exists():
        raise OverwriteRefusedError(f"output already exists, refusing to overwrite: {dst}")


def make_result_dir(
    source: Path,
    out_root: Path | None = None,
    dry_run: bool = False,
    *,
    source_lang: str = "auto",
    target_lang: str,
    extra_manifest: dict | None = None,
) -> Path:
    """Create ``<out_root>/<stem>_<LANG_TAG>_<timestamp>[-N]/{output,work,reports}`` plus MANIFEST.json."""
    from tlate.languages import lang_file_tag, normalize_lang

    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    tag = lang_file_tag(tgt_lang)

    source = Path(source).resolve()
    if not source.is_file():
        raise InputError(f"source is not a file: {source}")
    root = Path(out_root).resolve() if out_root else source.parent / "tlate-output"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{source.stem}_{tag}_{stamp}"
    if dry_run:
        return unique_path(root / base)
    root.mkdir(parents=True, exist_ok=True)
    result = None
    for i in range(1, 1000):
        cand = root / (base if i == 1 else f"{base}-{i}")
        try:
            cand.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        result = cand
        break
    if result is None:
        raise SafetyError("could not create a unique result folder")
    for sub in ("output", "work", "reports"):
        (result / sub).mkdir()
    manifest = {
        "tool": "tlate",
        "tool_version": __version__,
        "source_path": str(source),
        "source_size_bytes": source.stat().st_size,
        "source_sha256": sha256_file(source),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "python": platform.python_version(),
        "source_language": src_lang,
        "target_language": tgt_lang,
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    write_new_text(result / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))
    return result


def make_project_result_dir(
    source_dir: Path,
    files_meta: list[dict],
    out_root: Path | None = None,
    dry_run: bool = False,
    *,
    source_lang: str = "auto",
    target_lang: str,
    extra_manifest: dict | None = None,
) -> Path:
    """Create a project-mode result folder and MANIFEST.json with per-file SHA-256 hashes."""
    from tlate.languages import lang_file_tag, normalize_lang

    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    tag = lang_file_tag(tgt_lang)

    source_dir = Path(source_dir).resolve()
    if not source_dir.is_dir():
        raise InputError(f"source is not a directory: {source_dir}")
    root = Path(out_root).resolve() if out_root else source_dir.parent / "tlate-output"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{source_dir.name}_{tag}_{stamp}"
    if dry_run:
        return unique_path(root / base)
    root.mkdir(parents=True, exist_ok=True)
    result = None
    for i in range(1, 1000):
        cand = root / (base if i == 1 else f"{base}-{i}")
        try:
            cand.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        result = cand
        break
    if result is None:
        raise SafetyError("could not create a unique result folder")
    for sub in ("output", "work", "reports"):
        (result / sub).mkdir()
    manifest = {
        "tool": "tlate",
        "tool_version": __version__,
        "mode": "project",
        "source_path": str(source_dir),
        "file_count": len(files_meta),
        "files": files_meta,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "python": platform.python_version(),
        "source_language": src_lang,
        "target_language": tgt_lang,
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    write_new_text(result / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))
    return result


def read_manifest(result_dir: Path) -> dict:
    mpath = Path(result_dir) / MANIFEST
    if not mpath.is_file():
        raise InputError(f"{MANIFEST} not found in {result_dir}")
    return json.loads(mpath.read_text(encoding="utf-8"))


def record_output(result_dir: Path, output: Path, extra: dict | None = None) -> None:
    rec = {
        "path": str(Path(output).resolve()),
        "sha256": sha256_file(output),
        "recorded": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if extra:
        rec.update(extra)
    append_jsonl(Path(result_dir) / OUTPUTS_LOG, rec)


def verify_result_dir(result_dir: Path) -> tuple[bool, list[str]]:
    """Check source hash(es) from MANIFEST and every recorded output hash."""
    result_dir = Path(result_dir)
    messages: list[str] = []
    ok = True
    m = read_manifest(result_dir)
    if m.get("mode") == "project" or "files" in m:
        for rec in m.get("files") or []:
            src = Path(rec["source_path"])
            label = rec.get("rel_path") or str(src)
            if not src.is_file():
                ok = False
                messages.append(f"FAIL source missing: {label} ({src})")
            elif sha256_file(src) != rec["sha256"]:
                ok = False
                messages.append(f"FAIL source changed since the result folder was created: {label}")
            else:
                messages.append(f"OK source unchanged (sha256 {rec['sha256'][:16]}...): {label}")
    else:
        src = Path(m["source_path"])
        if not src.is_file():
            ok = False
            messages.append(f"FAIL source missing: {src}")
        elif sha256_file(src) != m["source_sha256"]:
            ok = False
            messages.append(f"FAIL source changed since the result folder was created: {src}")
        else:
            messages.append(f"OK source unchanged (sha256 {m['source_sha256'][:16]}...): {src}")
    log = result_dir / OUTPUTS_LOG
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            p = Path(rec["path"])
            if not p.is_file():
                ok = False
                messages.append(f"FAIL recorded output missing: {p}")
            elif sha256_file(p) != rec["sha256"]:
                ok = False
                messages.append(f"FAIL recorded output was modified: {p}")
            else:
                messages.append(f"OK output unchanged: {p}")
    return ok, messages


def check_ole_encrypted(path: Path) -> None:
    """Delegate OLE / encrypted Office checks to the shared protection detector."""
    from tlate.protection import enforce_protection_policy

    with open(path, "rb") as fh:
        head = fh.read(8)
    if head == OLE_MAGIC:
        enforce_protection_policy(path, command="inspect")


def check_epub_drm(path: Path) -> None:
    """Delegate EPUB DRM checks to the shared protection detector."""
    from tlate.protection import enforce_protection_policy

    enforce_protection_policy(path, command="inspect", fmt="epub")


def same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False
