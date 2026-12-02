"""Multi-file / project mode: directory discovery, unified extraction, mirrored apply, and cross-file QA."""

from __future__ import annotations

import logging
import math
import os
from dataclasses import replace
from pathlib import Path

from tlate.checkpoint import SegmentStateLog
from tlate.config import CONFIG_FILENAME, TlateConfig
from tlate.errors import InputError, SafetyError, UnsupportedFormatError, ValidationError
from tlate.formats import handler_for_path
from tlate.formats.base import ApplyOptions
from tlate.glossary import VoiceBible, load_voice_bible
from tlate.languages import normalize_lang, pack_qa_status
from tlate.limits import ResourceLimits, check_file_size, check_segment_count
from tlate.memory import TranslationMemory, normalize_key
from tlate.pipeline import _prepare_handler_with_policy, extract_file
from tlate.protect import check_tokens
from tlate.protection import LEGAL_NOTICE_MESSAGE, enforce_protection_policy
from tlate.qa import (
    QAResult,
    check_duplicate_consistency,
    check_segment_constraints,
    check_voice_consistency,
    run_qa,
)
from tlate.safety import record_output, sha256_bytes, sha256_file, unique_path, write_new_bytes
from tlate.segments import Segment, read_meta, read_segments, read_translations, write_segments

log = logging.getLogger("tlate")

DEFAULT_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "tlate-output",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)


def _skip_config_files(root: Path, config: TlateConfig | None) -> set[Path]:
    ignored: set[Path] = {(root / CONFIG_FILENAME).resolve()}
    if config is not None:
        if config.config_path is not None:
            ignored.add(config.config_path.resolve())
        for raw in (config.glossary, config.voice_bible):
            p = config.resolve_path(raw)
            if p is not None:
                ignored.add(p.resolve())
    return ignored


def discover_project_files(
    root: Path,
    *,
    config: TlateConfig | None = None,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Recursively discover translatable files in ``root`` respecting ``tlate.toml`` and protection rules."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise InputError(f"directory not found: {root}")

    ignored_paths = _skip_config_files(root, config)
    candidates: list[tuple[str, Path]] = []
    for cur_dir, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in DEFAULT_SKIP_DIRS and not d.startswith(".")
        )
        cur_path = Path(cur_dir)
        for fname in sorted(filenames):
            fp = (cur_path / fname).resolve()
            if fp in ignored_paths or fname == CONFIG_FILENAME:
                continue
            rel_posix = fp.relative_to(root).as_posix()
            candidates.append((rel_posix, fp))
    candidates.sort(key=lambda item: item[0])

    discovered: list[dict] = []
    skipped: list[dict] = []
    for rel_posix, fp in candidates:
        if config is not None and not config.file_allowed(rel_posix):
            skipped.append({"rel_path": rel_posix, "reason": "excluded_by_config"})
            continue
        try:
            handler = handler_for_path(fp, config=config)
        except UnsupportedFormatError:
            skipped.append({"rel_path": rel_posix, "reason": "unsupported_format"})
            continue
        check_file_size(fp, limits)
        prot = enforce_protection_policy(
            fp,
            command="init",
            fmt=handler.name,
            allow_edit_restricted=allow_edit_restricted,
            allow_signed=allow_signed,
            limits=limits,
        )
        entry: dict = {
            "rel_path": rel_posix,
            "source_path": str(fp),
            "format": handler.name,
            "size_bytes": fp.stat().st_size,
            "sha256": sha256_file(fp),
            "missing_dependencies": handler.missing_dependencies(),
        }
        if prot.detections:
            entry["protection_detections"] = [d.to_dict() for d in prot.detections]
        if prot.legal_notice_needed:
            entry["legal_notice_needed"] = True
        discovered.append(entry)

    if not discovered:
        raise InputError(f"no supported translatable files found in directory: {root}")
    return discovered, skipped


def extract_project(
    source_dir: Path,
    out_segments: Path,
    *,
    files_meta: list[dict] | None = None,
    source_lang: str = "auto",
    target_lang: str | None = None,
    config: TlateConfig | None = None,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    dry_run: bool = False,
    encoding: str | None = None,
) -> tuple[list[Segment], dict]:
    """Extract all supported files in ``source_dir`` into one unified ``segments.jsonl``."""
    source_dir = Path(source_dir).resolve()
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False) if target_lang is not None else None

    skipped_files: list[dict] = []
    if files_meta is None:
        files_meta, skipped_files = discover_project_files(
            source_dir,
            config=config,
            limits=limits,
            allow_edit_restricted=allow_edit_restricted,
            allow_signed=allow_signed,
        )

    all_segments: list[Segment] = []
    file_entries: list[dict] = []
    skipped_by_reason: dict[str, int] = {}
    chars_pending = 0
    estimated_input_tokens = 0
    skip_count = 0
    legal_needed = False
    all_detections: list[dict] = []

    for f_idx, fmeta in enumerate(files_meta, 1):
        src_path = Path(fmeta["source_path"])
        rel_posix = str(fmeta["rel_path"])
        handler, file_segs, f_extract_meta = extract_file(
            src_path,
            fmeta.get("format"),
            source_lang=src_lang,
            target_lang=tgt_lang,
            limits=limits,
            allow_edit_restricted=allow_edit_restricted,
            allow_signed=allow_signed,
            config=config,
            encoding=encoding,
        )
        file_pending = 0
        for seg in file_segs:
            orig_id = seg.id
            seg.id = f"f{f_idx:04d}:{orig_id}"
            seg.loc["file"] = rel_posix
            seg.loc["orig_id"] = orig_id
            seg.style["file"] = rel_posix
            if seg.status == "pending":
                file_pending += 1
                chars_pending += len(seg.text)
                estimated_input_tokens += max(1, math.ceil(len(seg.text) / 4.0))
            else:
                skip_count += 1
                reason = seg.skip_reason or "no_translatable_text"
                skipped_by_reason[reason] = skipped_by_reason.get(reason, 0) + 1
            all_segments.append(seg)

        check_segment_count(len(all_segments), limits)
        if f_extract_meta.get("legal_notice_needed"):
            legal_needed = True
        for det in f_extract_meta.get("protection_detections") or []:
            all_detections.append({"file": rel_posix, **det})

        file_entries.append(
            {
                "file_index": f_idx,
                "rel_path": rel_posix,
                "source_path": str(src_path.resolve()),
                "format": handler.name,
                "sha256": f_extract_meta["source_sha256"],
                "size_bytes": f_extract_meta["source_size_bytes"],
                "segments": len(file_segs),
                "pending": file_pending,
            }
        )

    meta: dict = {
        "mode": "project",
        "format": "project",
        "source_path": str(source_dir),
        "source_name": source_dir.name,
        "file_count": len(file_entries),
        "files": file_entries,
        "skipped_files": skipped_files,
        "source_language": src_lang,
        "skip_count": skip_count,
        "skipped_by_reason": skipped_by_reason,
        "chars_pending": chars_pending,
        "estimated_input_tokens": estimated_input_tokens,
        "legal_notice_needed": legal_needed,
    }
    if tgt_lang is not None:
        meta["target_language"] = tgt_lang
    if legal_needed:
        meta["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if all_detections:
        meta["protection_detections"] = all_detections
    effective_enc = encoding or (config.encoding if config is not None else None)
    if effective_enc:
        meta["encoding"] = effective_enc
    if config is not None and config.config_path is not None:
        meta["config_path"] = str(config.config_path)
    if config is not None and config.profile:
        meta["profile"] = config.profile

    if not dry_run:
        write_segments(Path(out_segments), all_segments, meta)
    return all_segments, meta


def _resolve_project_output_root(output_dir: Path, rel_paths: list[str]) -> Path:
    output_dir = Path(output_dir)
    if any((output_dir / rel).exists() for rel in rel_paths):
        return unique_path(output_dir / "run-2")
    return output_dir


def apply_project(
    source_dir: Path,
    segments_path: Path,
    translations: dict[str, str],
    output_dir: Path,
    *,
    allow_partial: bool = False,
    options: ApplyOptions | None = None,
    dry_run: bool = False,
    tm: TranslationMemory | None = None,
    state_log: SegmentStateLog | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    limits: ResourceLimits | None = None,
    result_dir: Path | None = None,
) -> dict:
    """Apply translations across a multi-file project, mirroring folder structure in ``output_dir``."""
    options = options or ApplyOptions()
    segments = read_segments(segments_path)
    check_segment_count(len(segments), limits)
    meta = read_meta(segments_path)
    if meta.get("encoding") and not options.encoding:
        options = replace(options, encoding=str(meta["encoding"]))
    files_meta = list(meta.get("files") or [])
    if not files_meta:
        raise ValidationError("project segments metadata is missing 'files'")

    # Cross-file deduplication map across all pending segments
    by_text: dict[str, str] = {}
    for seg in segments:
        tr = translations.get(seg.id)
        if seg.status == "pending" and tr is not None and not check_tokens(seg.text, tr):
            by_text.setdefault(normalize_key(seg.text), tr)

    segs_by_file: dict[str, list[Segment]] = {f["rel_path"]: [] for f in files_meta}
    for seg in segments:
        rel = seg.loc.get("file") or seg.style.get("file")
        if rel not in segs_by_file:
            segs_by_file[str(rel)] = []
        segs_by_file[str(rel)].append(seg)

    target_root = _resolve_project_output_root(
        Path(output_dir),
        [str(f["rel_path"]) for f in files_meta],
    )

    missing_all: list[str] = []
    problems_all: list[str] = []
    kept_source_ids: list[str] = []
    translated_total = 0
    unchanged_total = 0
    propagated_total = 0
    skipped_total = 0
    all_flags: list[dict] = []
    all_notes: list[str] = []
    sig_neutralized_any = False
    legal_notice_any = False
    prepared_renders: list[tuple[dict, Path, list[Segment], dict[str, str], object, object, str]] = []

    for fmeta in files_meta:
        rel = str(fmeta["rel_path"])
        src_file = Path(fmeta["source_path"])
        if not src_file.is_file():
            raise InputError(f"project source file missing: {src_file}")
        before = sha256_file(src_file)
        if before != fmeta.get("sha256"):
            raise SafetyError(
                f"source file changed since extraction ({rel}): SHA-256 mismatch; re-run extract"
            )
        handler, prot_report = _prepare_handler_with_policy(
            src_file,
            fmeta.get("format"),
            limits=limits,
            command="apply",
            allow_edit_restricted=allow_edit_restricted,
            allow_signed=allow_signed,
        )
        if prot_report.legal_notice_needed:
            legal_notice_any = True
        sig_neutralized = bool(prot_report.has_kind("signed") and allow_signed)
        if sig_neutralized:
            sig_neutralized_any = True

        file_segs = segs_by_file.get(rel, [])
        orig_segs: list[Segment] = []
        per_file_final: dict[str, str] = {}
        for seg in file_segs:
            orig_id = str(seg.loc.get("orig_id") or seg.id)
            orig_seg = replace(seg, id=orig_id)
            orig_segs.append(orig_seg)
            if seg.status == "skip":
                skipped_total += 1
                continue
            tr = translations.get(seg.id)
            if tr is None:
                tr = by_text.get(normalize_key(seg.text))
                if tr is not None:
                    propagated_total += 1
            if tr is None:
                missing_all.append(seg.id)
                kept_source_ids.append(seg.id)
                continue
            problems = check_tokens(seg.text, tr)
            if problems:
                problems_all.append(f"{seg.id}: " + "; ".join(problems))
                kept_source_ids.append(seg.id)
                continue
            per_file_final[orig_id] = tr
            if tr == seg.text:
                unchanged_total += 1
            else:
                translated_total += 1

        file_opts = (
            replace(options, neutralize_signatures=True)
            if sig_neutralized and not options.neutralize_signatures
            else options
        )
        prepared_renders.append((fmeta, src_file, orig_segs, per_file_final, handler, file_opts, before))

    if missing_all and not allow_partial:
        shown = ", ".join(missing_all[:20]) + (" ..." if len(missing_all) > 20 else "")
        raise ValidationError(f"{len(missing_all)} segment(s) have no translation: {shown} (use --allow-partial)")
    if problems_all and not allow_partial:
        raise ValidationError("token validation failed:\n  " + "\n  ".join(problems_all[:30]))

    written_files: list[dict] = []
    tm_pairs: list[tuple[str, str]] = []
    state_entries: list[tuple[str, str, str | None]] = []

    for fmeta, src_file, orig_segs, per_file_final, handler, file_opts, before in prepared_renders:
        rel = str(fmeta["rel_path"])
        data, report = handler.render(src_file, orig_segs, per_file_final, file_opts)
        if sha256_file(src_file) != before:
            raise SafetyError(f"source changed while rendering {rel}: {src_file}")
        dest = target_root / rel
        if not dry_run:
            write_new_bytes(dest, data)
            if result_dir is not None:
                record_output(result_dir, dest, {"kind": "apply", "rel_path": rel})
        for fl in report.flags:
            all_flags.append({"file": rel, **fl})
        for note in report.notes:
            all_notes.append(f"[{rel}] {note}")
        written_files.append(
            {
                "rel_path": rel,
                "output": str(dest),
                "sha256": sha256_bytes(data),
                "format": handler.name,
            }
        )
        for seg in segs_by_file.get(rel, []):
            orig_id = str(seg.loc.get("orig_id") or seg.id)
            if orig_id in per_file_final:
                tr_val = per_file_final[orig_id]
                if tr_val != seg.text:
                    tm_pairs.append((seg.text, tr_val))
                seg_flags = list(seg.style.get("review_flags") or [])
                state_entries.append((seg.id, "flagged" if seg_flags else "done", ",".join(seg_flags) or None))
            elif seg.status == "skip":
                state_entries.append((seg.id, "skip", seg.skip_reason))
            else:
                state_entries.append((seg.id, "pending", "missing_translation"))

    if not dry_run:
        if tm is not None and tm_pairs:
            tm.add_many(tm_pairs)
        if state_log is not None and state_entries:
            state_log.record_many(state_entries)

    summary = {
        "mode": "project",
        "output": str(target_root),
        "output_dir": str(target_root),
        "written": not dry_run,
        "dry_run": dry_run,
        "files_written": len(written_files) if not dry_run else 0,
        "files": written_files,
        "translated": translated_total,
        "identical_to_source": unchanged_total,
        "propagated_from_duplicates": propagated_total,
        "skipped_non_text": skipped_total,
        "kept_source_ids": kept_source_ids,
        "problems": problems_all,
        "review_flags": all_flags,
        "notes": all_notes,
        "source_sha256_unchanged": True,
        "signature_neutralized": sig_neutralized_any,
    }
    if legal_notice_any:
        summary["legal_notice_needed"] = True
        summary["legal_notice"] = LEGAL_NOTICE_MESSAGE
    return summary


def run_project_qa(
    source_dir: Path,
    target_dir: Path,
    *,
    glossary_path: Path | None = None,
    voice_bible: Path | VoiceBible | None = None,
    source_lang: str = "auto",
    target_lang: str,
    segments_path: Path | None = None,
    translations_path: Path | None = None,
    files_meta: list[dict] | None = None,
    config: TlateConfig | None = None,
    encoding: str | None = None,
    result_dir: Path | None = None,
) -> QAResult:
    """Run per-file QA across mirrored project directories plus cross-file Smart QA."""
    src_root = Path(source_dir).resolve()
    tgt_root = Path(target_dir).resolve()
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False)
    pack_status, unchecked, _ = pack_qa_status(tgt_lang)
    eff_enc = encoding or (config.encoding if config is not None else None)

    if files_meta is None:
        if segments_path is not None and Path(segments_path).is_file():
            meta = read_meta(Path(segments_path))
            files_meta = list(meta.get("files") or [])
        if not files_meta:
            files_meta, _ = discover_project_files(src_root, config=config)

    res = QAResult(
        source_lang=src_lang,
        target_lang=tgt_lang,
        language_pack_status=pack_status,
        unchecked_rules=list(unchecked),
    )

    for fmeta in files_meta:
        rel = str(fmeta["rel_path"])
        src_file = Path(fmeta.get("source_path") or (src_root / rel))
        tgt_file = tgt_root / rel
        if not tgt_file.is_file():
            res.errors.append(f"[{rel}] Missing translated file: {tgt_file}")
            continue
        file_qa = run_qa(
            src_file,
            tgt_file,
            glossary=glossary_path,
            fmt=fmeta.get("format"),
            source_lang=src_lang,
            target_lang=tgt_lang,
            config=config,
            encoding=eff_enc,
        )
        res.errors.extend(f"[{rel}] {e}" for e in file_qa.errors)
        res.warnings.extend(f"[{rel}] {w}" for w in file_qa.warnings)
        res.leftovers.extend(f"[{rel}] {lf}" for lf in file_qa.leftovers)
        res.notes.extend(f"[{rel}] {n}" for n in file_qa.notes)
        if file_qa.legal_notice_needed:
            res.legal_notice_needed = True

    if segments_path is not None and translations_path is not None:
        sp = Path(segments_path)
        tp = Path(translations_path)
        if sp.is_file() and tp.exists():
            segs = read_segments(sp)
            trs = read_translations(tp)
            dup_warns = check_duplicate_consistency(segs, trs)
            res.warnings.extend(dup_warns)
            if not dup_warns:
                res.notes.append("Cross-file duplicate source texts have consistent translations.")

            c_warnings, c_checked = check_segment_constraints(
                segs, trs, config=config, encoding=eff_enc
            )
            res.warnings.extend(c_warnings)
            if c_checked > 0 and not c_warnings:
                res.notes.append(f"Project segment constraints passed ({c_checked} segment(s) checked).")

            vb_obj: VoiceBible | None = None
            if isinstance(voice_bible, VoiceBible):
                vb_obj = voice_bible
            elif voice_bible is not None or glossary_path is not None or result_dir is not None:
                vb_obj = load_voice_bible(
                    Path(voice_bible) if voice_bible is not None else None,
                    glossary_path=Path(glossary_path) if glossary_path is not None else None,
                    result_dir=Path(result_dir) if result_dir is not None else None,
                )
            if vb_obj is not None and not vb_obj.is_empty:
                v_warnings, v_checked = check_voice_consistency(segs, trs, vb_obj)
                res.warnings.extend(v_warnings)
                if v_checked > 0 and not v_warnings:
                    res.notes.append(
                        f"Project voice/register consistency check passed ({v_checked} segment(s) checked)."
                    )

    return res
