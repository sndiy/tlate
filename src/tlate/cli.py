"""Command line interface: ``tlate <command>``.

Commands: setup, init, inspect, extract, ocr, pilot, batch, apply, compare, qa, verify, glossary-scan, lang.
Run ``tlate <command> --help`` for details. Exit codes: see tlate.errors.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from tlate import __version__
from tlate.errors import (
    BudgetExceededError,
    DependencyMissingError,
    ExitCode,
    InputError,
    OverwriteRefusedError,
    TlateError,
    UsageError,
)
from tlate.languages import (
    check_language_packs,
    find_languages_dir,
    lang_file_tag,
    normalize_lang,
    output_token_ratio,
    pack_qa_status,
    profile_for,
)
from tlate.limits import ResourceLimits, check_file_size, check_page_count, check_segment_count
from tlate.protection import LEGAL_NOTICE_MESSAGE, enforce_protection_policy
from tlate.safety import (
    MANIFEST,
    make_project_result_dir,
    make_result_dir,
    read_manifest,
    record_output,
    sha256_file,
    unique_path,
    verify_result_dir,
    write_new_text,
)

log = logging.getLogger("tlate")


def _setup_logging(verbose: int, quiet: bool, log_file: str | None) -> None:
    level = logging.WARNING if quiet else (logging.DEBUG if verbose else logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s", handlers=handlers, force=True)


def _print(obj) -> None:
    text = obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


def _limits_from_args(a) -> ResourceLimits:
    max_file_mb = getattr(a, "max_file_mb", None)
    max_pages = getattr(a, "max_pages", None)
    max_segments = getattr(a, "max_segments", None)
    max_file_bytes: int | None = None
    if max_file_mb is not None:
        if max_file_mb <= 0:
            raise UsageError("--max-file-mb must be a positive number")
        max_file_bytes = int(max_file_mb * 1024 * 1024)
    if max_pages is not None and max_pages <= 0:
        raise UsageError("--max-pages must be a positive integer")
    if max_segments is not None and max_segments <= 0:
        raise UsageError("--max-segments must be a positive integer")
    return ResourceLimits.from_env(
        max_file_bytes=max_file_bytes,
        max_pages=max_pages,
        max_segments=max_segments,
    )


def _check_budget(preview_or_tokens: int, budget: int | None, context: dict) -> None:
    if budget is None:
        return
    if budget < 0:
        raise UsageError("--budget-tokens must be non-negative")
    if preview_or_tokens > budget:
        log.error(
            "Token budget exceeded: estimated %d > budget %d. Breakdown: %s",
            preview_or_tokens,
            budget,
            json.dumps(context, ensure_ascii=False),
        )
        raise BudgetExceededError(
            f"estimated input tokens ({preview_or_tokens}) exceed --budget-tokens ({budget}); "
            "refusing without trimming"
        )


def _style_guide_ref(tgt_lang: str) -> str:
    langs_dir = find_languages_dir()
    if langs_dir is not None:
        for cand in (tgt_lang, tgt_lang.split("-")[0]):
            if (langs_dir / cand / "style-guide.md").is_file():
                return f"languages/{cand}/style-guide.md"
    return "skills/tlate/references/style-guides/default.md"


def _resolve_target_lang(explicit: str | None, metadata: dict, source_label: str) -> str:
    raw = explicit if explicit is not None else metadata.get("target_language")
    if not raw:
        raise UsageError(f"--to is required (or {source_label} must provide target_language)")
    return normalize_lang(raw, allow_auto=False)


def _warn_pack_status(tgt_lang: str) -> tuple[str, list[str]]:
    status, unchecked, warning = pack_qa_status(tgt_lang)
    if warning:
        log.warning("%s", warning)
    return status, unchecked


def _protection_flags(a, manifest: dict | None = None) -> tuple[bool, bool, list[str]]:
    inherited = list(manifest.get("acknowledged_flags", [])) if manifest else []
    allow_edit = bool(getattr(a, "allow_edit_restricted", False) or "--allow-edit-restricted" in inherited)
    allow_signed = bool(getattr(a, "allow_signed", False) or "--allow-signed" in inherited)
    flags: list[str] = []
    if allow_edit:
        flags.append("--allow-edit-restricted")
    if allow_signed:
        flags.append("--allow-signed")
    return allow_edit, allow_signed, flags


def _load_effective_config(a, *, start: Path | None = None, manifest: dict | None = None):
    from tlate.config import load_config

    explicit_cfg = getattr(a, "config", None)
    cfg_path: Path | None = None
    if explicit_cfg:
        cfg_path = Path(explicit_cfg)
    elif manifest and manifest.get("config_path"):
        cand = Path(manifest["config_path"])
        if cand.is_file():
            cfg_path = cand
    profile = getattr(a, "profile", None) or (manifest.get("profile") if manifest else None)
    return load_config(cfg_path, start=start, profile=profile)


# --------------------------------------------------------------------------- commands


def cmd_setup(a) -> int:
    from tlate.setup_ws import setup_workspace

    res = setup_workspace(Path(a.directory), dry_run=a.dry_run)
    _print(
        {
            "workspace": str(res.target_dir),
            "created": res.created,
            "skipped_existing": res.skipped_existing,
            "dry_run": res.dry_run,
            "next_step": (
                f"Place documents in {res.target_dir / 'documents'}, open {res.target_dir} in your AI agent, "
                "and ask it to translate using tlate (skills/tlate/SKILL.md) and AGENTS.md."
            ),
        }
    )
    return ExitCode.OK


def cmd_init(a) -> int:
    src = Path(a.source)
    if not src.exists():
        raise InputError(f"file or directory not found: {src}")
    cfg = _load_effective_config(a, start=src)
    effective_enc = getattr(a, "encoding", None) or cfg.encoding
    raw_src = cfg.source_lang if (a.source_lang == "auto" and cfg.source_lang) else a.source_lang
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = normalize_lang(a.target_lang, allow_auto=False)
    _warn_pack_status(tgt_lang)
    limits = _limits_from_args(a)
    allow_edit, allow_signed, ack_flags = _protection_flags(a)

    extra_manifest: dict = {}
    if ack_flags:
        extra_manifest["acknowledged_flags"] = ack_flags
    if cfg.config_path is not None:
        extra_manifest["config_path"] = str(cfg.config_path)
    if cfg.profile:
        extra_manifest["profile"] = cfg.profile
    effective_enc = getattr(a, "encoding", None) or cfg.encoding
    if effective_enc:
        extra_manifest["encoding"] = effective_enc

    if src.is_dir():
        from tlate.project import discover_project_files

        files_meta, skipped_files = discover_project_files(
            src,
            config=cfg,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
        )
        if skipped_files:
            extra_manifest["skipped_files"] = skipped_files
        if any(f.get("legal_notice_needed") for f in files_meta):
            extra_manifest["legal_notice_needed"] = True
            extra_manifest["legal_notice"] = LEGAL_NOTICE_MESSAGE
        d = make_project_result_dir(
            src,
            files_meta,
            Path(a.out_root) if a.out_root else None,
            dry_run=a.dry_run,
            source_lang=src_lang,
            target_lang=tgt_lang,
            extra_manifest=extra_manifest or None,
        )
        if a.dry_run:
            log.info("dry-run: would create project result %s", d)
        _print(str(d))
        return ExitCode.OK

    if not src.is_file():
        raise InputError(f"file not found: {src}")
    check_file_size(src, limits)
    prot_report = enforce_protection_policy(
        src,
        command="init",
        allow_edit_restricted=allow_edit,
        allow_signed=allow_signed,
        limits=limits,
    )
    if prot_report.detections:
        extra_manifest["protection_detections"] = [d.to_dict() for d in prot_report.detections]
    if prot_report.legal_notice_needed:
        extra_manifest["legal_notice_needed"] = True
        extra_manifest["legal_notice"] = LEGAL_NOTICE_MESSAGE
    d = make_result_dir(
        src,
        Path(a.out_root) if a.out_root else None,
        dry_run=a.dry_run,
        source_lang=src_lang,
        target_lang=tgt_lang,
        extra_manifest=extra_manifest or None,
    )
    if a.dry_run:
        log.info("dry-run: would create %s", d)
    _print(str(d))
    return ExitCode.OK


def cmd_inspect(a) -> int:
    from tlate.formats import handler_for_path
    from tlate.images import inspect_embedded_images
    from tlate.memory import build_cost_preview
    from tlate.pipeline import extract_file

    src = Path(a.file)
    if not src.exists():
        raise InputError(f"file or directory not found: {src}")
    limits = _limits_from_args(a)
    cfg = _load_effective_config(a, start=src)
    effective_enc = getattr(a, "encoding", None) or cfg.encoding
    raw_src = cfg.source_lang if (a.source_lang == "auto" and cfg.source_lang) else a.source_lang
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = normalize_lang(a.target_lang, allow_auto=False)
    pack_status, _ = _warn_pack_status(tgt_lang)
    allow_edit, allow_signed, _ = _protection_flags(a)

    if src.is_dir():
        from tlate.project import discover_project_files, extract_project

        files_meta, skipped_files = discover_project_files(
            src,
            config=cfg,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
        )
        segs, ext_meta = extract_project(
            src,
            src / "_dry.jsonl",
            files_meta=files_meta,
            source_lang=src_lang,
            target_lang=tgt_lang,
            config=cfg,
            limits=limits,
            allow_edit_restricted=True,
            allow_signed=True,
            dry_run=True,
            encoding=effective_enc,
        )
        cost_preview = build_cost_preview(
            segs,
            source_lang=src_lang,
            target_lang=tgt_lang,
            max_tokens=a.max_tokens,
        )
        info: dict = {
            "mode": "project",
            "file": str(src),
            "format": "project",
            "source_language": src_lang,
            "target_language": tgt_lang,
            "language_pack_status": pack_status,
            "file_count": len(ext_meta["files"]),
            "files": ext_meta["files"],
            "skipped_files": skipped_files,
            "cost_preview": cost_preview,
            "segments": cost_preview["segments_total"],
            "segments_pending": cost_preview["segments_pending"],
            "chars_pending": sum(len(s.text) for s in segs if s.status == "pending"),
            "estimated_input_tokens": cost_preview["estimated_input_tokens"],
            "legal_notice_needed": bool(ext_meta.get("legal_notice_needed")),
        }
        if info["legal_notice_needed"]:
            info["legal_notice"] = LEGAL_NOTICE_MESSAGE
        if cfg.config_path is not None:
            info["config_path"] = str(cfg.config_path)
        if cfg.profile:
            info["profile"] = cfg.profile
        _check_budget(cost_preview["estimated_input_tokens"], a.budget_tokens, cost_preview)
        _print(info)
        if a.json:
            write_new_text(Path(a.json), json.dumps(info, indent=2, ensure_ascii=False))
        return ExitCode.OK

    if not src.is_file():
        raise InputError(f"file not found: {src}")
    check_file_size(src, limits)
    handler = handler_for_path(src, a.format, config=cfg)
    prot_report = enforce_protection_policy(
        src,
        command="inspect",
        fmt=handler.name,
        allow_edit_restricted=allow_edit,
        allow_signed=allow_signed,
        limits=limits,
    )
    info = {
        "file": str(src),
        "size_bytes": src.stat().st_size,
        "sha256": sha256_file(src),
        "format": handler.name,
        "stability": handler.stability,
        "source_language": src_lang,
        "target_language": tgt_lang,
        "language_pack_status": pack_status,
        "missing_dependencies": handler.missing_dependencies(),
        "encrypted": False,
        "protection": prot_report.to_dict(),
        "legal_notice_needed": prot_report.legal_notice_needed,
    }
    if prot_report.legal_notice_needed:
        info["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if not info["missing_dependencies"]:
        handler.check_access(src)
        insp = handler.inspect_info(src)
        if "pages" in insp:
            check_page_count(int(insp["pages"]), limits)
        info.update(insp)
        uc = handler.unit_count(src)
        if uc:
            info["units"] = {"count": uc[0], "unit": uc[1]}
            if uc[1] == "pages":
                check_page_count(int(uc[0]), limits)
        _, segs, ext_meta = extract_file(
            src,
            a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            limits=limits,
            allow_edit_restricted=True,
            allow_signed=True,
            config=cfg,
            encoding=effective_enc,
        )
        if ext_meta.get("legal_notice_needed"):
            info["legal_notice_needed"] = True
            info["legal_notice"] = LEGAL_NOTICE_MESSAGE
        try:
            img_info = inspect_embedded_images(src, handler.name, limits=limits)
        except DependencyMissingError as exc:
            img_info = {"available": False, "error": str(exc)}
        cost_preview = build_cost_preview(
            segs,
            source_lang=src_lang,
            target_lang=tgt_lang,
            max_tokens=a.max_tokens,
        )
        info["images"] = img_info
        info["cost_preview"] = cost_preview
        info["segments"] = cost_preview["segments_total"]
        info["segments_pending"] = cost_preview["segments_pending"]
        info["chars_pending"] = sum(len(s.text) for s in segs if s.status == "pending")
        info["estimated_input_tokens"] = cost_preview["estimated_input_tokens"]
        _check_budget(cost_preview["estimated_input_tokens"], a.budget_tokens, cost_preview)
    _print(info)
    if a.json:
        write_new_text(Path(a.json), json.dumps(info, indent=2, ensure_ascii=False))
    return ExitCode.OK


def cmd_extract(a) -> int:
    from tlate.memory import TranslationMemory, build_cost_preview
    from tlate.pipeline import extract_file, stream_extract_to
    from tlate.segments import iter_segments, write_segments

    src = Path(a.source)
    limits = _limits_from_args(a)
    if a.max_tokens <= 0:
        raise UsageError("--max-tokens must be a positive integer")
    manifest: dict = {}
    res_dir: Path | None = None
    if a.result:
        res_dir = Path(a.result)
        if (res_dir / MANIFEST).is_file():
            manifest = read_manifest(res_dir)
        out = res_dir / "work" / "segments.jsonl"
        ckpt_path = res_dir / "work" / "extract-checkpoint.jsonl"
    elif a.out:
        out = Path(a.out)
        ckpt_path = out.with_name(out.stem + ".extract-checkpoint.jsonl")
    else:
        raise UsageError("give --result <result folder> or --out <segments.jsonl>")

    cfg = _load_effective_config(a, start=src, manifest=manifest)
    effective_enc = getattr(a, "encoding", None) or manifest.get("encoding") or cfg.encoding
    raw_src = a.source_lang if a.source_lang is not None else manifest.get("source_language", cfg.source_lang or "auto")
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = _resolve_target_lang(a.target_lang, manifest, "--result MANIFEST.json")
    pack_status, _ = _warn_pack_status(tgt_lang)
    allow_edit, allow_signed, _ = _protection_flags(a, manifest)

    is_project = src.is_dir() or manifest.get("mode") == "project"
    extracted_segs: list | None = None

    if is_project:
        from tlate.project import extract_project

        extracted_segs, meta = extract_project(
            src,
            out,
            files_meta=manifest.get("files") if manifest else None,
            source_lang=src_lang,
            target_lang=tgt_lang,
            config=cfg,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            dry_run=True,
            encoding=effective_enc,
        )
        cost_preview = build_cost_preview(
            extracted_segs,
            source_lang=src_lang,
            target_lang=tgt_lang,
            max_tokens=a.max_tokens,
        )
        _check_budget(cost_preview["estimated_input_tokens"], a.budget_tokens, cost_preview)
        if not a.dry_run:
            write_segments(out, extracted_segs, meta)
        total_segs = len(extracted_segs)
        pending_segs = sum(1 for s in extracted_segs if s.status == "pending")
        skip_segs = total_segs - pending_segs
        chars_pending = int(meta.get("chars_pending", 0))
    elif a.dry_run:
        log.info("Dry-run extracting %s (%s -> %s)", src.name, src_lang, tgt_lang)
        _, segments, meta = extract_file(
            src,
            a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            config=cfg,
            encoding=effective_enc,
        )
        extracted_segs = segments
        cost_preview = build_cost_preview(
            segments,
            source_lang=src_lang,
            target_lang=tgt_lang,
            max_tokens=a.max_tokens,
        )
        total_segs = len(segments)
        pending_segs = sum(1 for s in segments if s.status == "pending")
        skip_segs = total_segs - pending_segs
        chars_pending = sum(len(s.text) for s in segments if s.status == "pending")
    else:
        log.info("Extracting %s -> %s (resume=%s)", src.name, out, a.resume)
        _, meta = stream_extract_to(
            src,
            out,
            a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            limits=limits,
            checkpoint_path=ckpt_path,
            resume=a.resume,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            collect=False,
            config=cfg,
            encoding=effective_enc,
        )
        total_segs = int(meta.get("segment_count", 0))
        pending_segs = int(meta.get("pending_count", 0))
        skip_segs = int(meta.get("skip_count", 0))
        chars_pending = int(meta.get("chars_pending", 0))
        log.info(
            "Extracted %d segments (%d pending, %d skipped)",
            total_segs,
            pending_segs,
            skip_segs,
        )
        cost_preview = build_cost_preview(
            iter_segments(out),
            source_lang=src_lang,
            target_lang=tgt_lang,
            max_tokens=a.max_tokens,
        )

    _check_budget(cost_preview["estimated_input_tokens"], a.budget_tokens, cost_preview)
    summary: dict = {
        "format": meta["format"],
        "source_language": src_lang,
        "target_language": tgt_lang,
        "language_pack_status": pack_status,
        "segments": total_segs,
        "pending": pending_segs,
        "skip": skip_segs,
        "skipped_by_reason": cost_preview["skipped_by_reason"],
        "chars_pending": chars_pending,
        "estimated_input_tokens": cost_preview["estimated_input_tokens"],
        "cost_preview": cost_preview,
        "segments_file": str(out),
        "checkpoint_file": str(ckpt_path),
    }
    if is_project:
        summary["mode"] = "project"
        summary["file_count"] = meta.get("file_count", 0)
        summary["files"] = meta.get("files", [])
    if getattr(a, "existing_target", None):
        from tlate.sync import sync_segments, write_sync_translations

        new_segs = extracted_segs if extracted_segs is not None else list(iter_segments(out))
        tr_dir = (res_dir / "work" / "translations") if res_dir is not None else (out.parent / "translations")
        tm_path = (res_dir / "work" / "tm.jsonl") if res_dir is not None else (out.parent / "tm.jsonl")
        tm_obj = TranslationMemory(tm_path)
        sync_res = sync_segments(
            new_segs,
            Path(a.existing_target),
            previous_source=Path(a.previous_source) if getattr(a, "previous_source", None) else None,
            fmt=a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            config=cfg,
            tm=tm_obj,
            is_project=is_project,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
        )
        sync_res.sync_translations_file = write_sync_translations(
            tr_dir,
            sync_res.seeded_translations,
            tm=tm_obj,
            seg_by_id={s.id: s for s in new_segs},
            dry_run=a.dry_run,
        )
        summary["sync"] = sync_res.to_dict()
    if meta.get("legal_notice_needed"):
        summary["legal_notice_needed"] = True
        summary["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if meta.get("protection_detections"):
        summary["protection_detections"] = meta["protection_detections"]
    if a.dry_run:
        summary["dry_run"] = True
    _print(summary)
    return ExitCode.OK


def cmd_ocr(a) -> int:
    from tlate.memory import build_cost_preview
    from tlate.ocr import run_ocr
    from tlate.segments import meta_path_for, stream_write_segments

    if a.dpi <= 0:
        raise UsageError("--dpi must be a positive integer")
    if not (0.0 <= a.min_confidence <= 1.0):
        raise UsageError("--min-confidence must be between 0.0 and 1.0")
    if a.crop_max_side <= 0:
        raise UsageError("--crop-max-side must be a positive integer")
    if a.max_tokens <= 0:
        raise UsageError("--max-tokens must be a positive integer")

    limits = _limits_from_args(a)
    src = Path(a.source)
    manifest: dict = {}
    if a.result:
        res_dir = Path(a.result)
        if (res_dir / MANIFEST).is_file():
            manifest = read_manifest(res_dir)
        out = res_dir / "work" / "segments.jsonl"
        ckpt_path = res_dir / "work" / "ocr-checkpoint.jsonl"
        if a.overlay_dir:
            overlay_dir: Path | None = Path(a.overlay_dir)
        elif a.overlays:
            overlay_dir = res_dir / "reports" / "ocr-overlays"
        else:
            overlay_dir = None
        if a.crop_dir:
            crop_dir: Path | None = Path(a.crop_dir)
        elif a.export_crops:
            crop_dir = res_dir / "reports" / "ocr-crops"
        else:
            crop_dir = None
    elif a.out:
        out = Path(a.out)
        ckpt_path = out.with_name(out.stem + ".ocr-checkpoint.jsonl")
        if a.overlay_dir:
            overlay_dir = Path(a.overlay_dir)
        elif a.overlays:
            overlay_dir = out.parent / "ocr-overlays"
        else:
            overlay_dir = None
        if a.crop_dir:
            crop_dir = Path(a.crop_dir)
        elif a.export_crops:
            crop_dir = out.parent / "ocr-crops"
        else:
            crop_dir = None
    else:
        raise UsageError("give --result <result folder> or --out <segments.jsonl>")

    if not a.dry_run:
        for candidate in (out, meta_path_for(out)):
            if candidate.exists():
                raise OverwriteRefusedError(f"refusing to overwrite existing file: {candidate}")

    raw_src = a.source_lang if a.source_lang is not None else manifest.get("source_language", "auto")
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = _resolve_target_lang(a.target_lang, manifest, "--result MANIFEST.json")
    pack_status, _ = _warn_pack_status(tgt_lang)
    allow_edit, allow_signed, _ = _protection_flags(a, manifest)

    log.info("Running OCR pipeline on %s (dpi=%d, resume=%s)", src.name, a.dpi, a.resume)
    res = run_ocr(
        src,
        engine=a.engine,
        source_lang=src_lang,
        target_lang=tgt_lang,
        dpi=a.dpi,
        min_confidence=a.min_confidence,
        overlay_dir=overlay_dir,
        dry_run=a.dry_run,
        checkpoint_path=ckpt_path,
        resume=a.resume,
        crop_dir=crop_dir,
        crop_max_side=a.crop_max_side,
        limits=limits,
        allow_edit_restricted=allow_edit,
        allow_signed=allow_signed,
    )
    cost_preview = build_cost_preview(
        res.segments,
        source_lang=src_lang,
        target_lang=tgt_lang,
        max_tokens=a.max_tokens,
    )
    _check_budget(cost_preview["estimated_input_tokens"], a.budget_tokens, cost_preview)
    if not a.dry_run:
        _, _, full_meta = stream_write_segments(out, res.segments, res.meta, limits=limits)
        res.meta = full_meta

    pending = [s for s in res.segments if s.status == "pending"]
    summary = {
        "format": res.meta["format"],
        "source_language": src_lang,
        "target_language": tgt_lang,
        "language_pack_status": pack_status,
        "ocr_engine": res.meta["ocr_engine"],
        "page_modes": res.meta["page_modes"],
        "segments": len(res.segments),
        "pending": len(pending),
        "skip": len(res.segments) - len(pending),
        "skipped_by_reason": cost_preview["skipped_by_reason"],
        "low_confidence_count": len(res.low_confidence_ids),
        "low_confidence_segments": res.low_confidence_ids,
        "chars_pending": sum(len(s.text) for s in pending),
        "estimated_input_tokens": cost_preview["estimated_input_tokens"],
        "cost_preview": cost_preview,
        "segments_file": str(out),
        "checkpoint_file": str(ckpt_path),
        "overlay_files": res.meta.get("overlay_files", []),
        "crop_files": res.meta.get("crop_files", []),
    }
    if res.meta.get("legal_notice_needed"):
        summary["legal_notice_needed"] = True
        summary["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if res.meta.get("protection_detections"):
        summary["protection_detections"] = res.meta["protection_detections"]
    if a.dry_run:
        summary["dry_run"] = True
    _print(summary)
    return ExitCode.OK


def cmd_pilot(a) -> int:
    from tlate.memory import select_pilot_segments
    from tlate.segments import read_segments

    if a.count <= 0:
        raise UsageError("--count must be a positive integer")
    segments = read_segments(Path(a.segments))
    sampled = select_pilot_segments(segments, count=a.count)
    if a.out and not a.dry_run:
        body = "".join(s.to_json() + "\n" for s in sampled)
        write_new_text(Path(a.out), body)
    payload: dict = {
        "segments_file": str(a.segments),
        "count_requested": a.count,
        "count_selected": len(sampled),
        "segment_ids": [s.id for s in sampled],
        "segments": [json.loads(s.to_json()) for s in sampled],
    }
    if a.out:
        payload["out_file"] = str(a.out)
    if a.dry_run:
        payload["dry_run"] = True
    _print(payload)
    return ExitCode.OK


def cmd_batch(a) -> int:
    from tlate.glossary import load_voice_bible, parse_glossary
    from tlate.memory import TranslationMemory, plan_batches, render_stable_prefix
    from tlate.segments import meta_path_for, read_meta, read_segments, read_translations

    if a.max_tokens <= 0:
        raise UsageError("--max-tokens must be a positive integer")
    if a.context_segments < 0:
        raise UsageError("--context-segments must be >= 0")

    limits = _limits_from_args(a)
    seg_path = Path(a.segments)
    work = seg_path.parent
    result_dir_hint = work.parent if work.name == "work" else work
    tr_dir = Path(a.translations) if a.translations else work / "translations"
    tm_path = Path(a.tm) if a.tm else work / "tm.jsonl"
    out_dir = Path(a.out_dir) if a.out_dir else work / "batches"
    segments = read_segments(seg_path)
    check_segment_count(len(segments), limits)
    meta = read_meta(seg_path) if meta_path_for(seg_path).is_file() else {}
    raw_src = a.source_lang if a.source_lang is not None else meta.get("source_language", "auto")
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = _resolve_target_lang(a.target_lang, meta, "segments.meta.json")
    pack_status, _ = _warn_pack_status(tgt_lang)
    ratio = output_token_ratio(src_lang, tgt_lang)
    tgt_prof = profile_for(tgt_lang)

    cfg = _load_effective_config(
        a,
        start=Path(meta["source_path"]) if meta.get("source_path") else seg_path,
        manifest=meta,
    )
    glossary_obj = None
    glossary_path = Path(a.glossary) if a.glossary else cfg.resolve_path(cfg.glossary)
    if glossary_path is not None:
        if not glossary_path.is_file():
            raise InputError(f"glossary file not found: {glossary_path}")
        glossary_obj = parse_glossary(glossary_path)
    voice_bible_path = Path(a.voice_bible) if a.voice_bible else cfg.resolve_path(cfg.voice_bible)
    voice_bible_obj = load_voice_bible(
        voice_bible_path,
        glossary_path=glossary_path,
        result_dir=result_dir_hint,
    )

    done = read_translations(tr_dir) if tr_dir.exists() else {}
    tm = TranslationMemory(tm_path)
    plan = plan_batches(
        segments,
        done,
        tm,
        a.max_tokens,
        output_ratio=ratio,
        structure_aware=not a.no_structure_grouping,
        context_segments=a.context_segments,
        glossary=glossary_obj,
        voice_bible=voice_bible_obj,
        fuzzy_tm=a.fuzzy_tm,
        wire_format=a.wire_format,
    )
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = unique_path(out_dir / f"run-{stamp}")
    summary = {
        "source_language": src_lang,
        "target_language": tgt_lang,
        "language_pack_status": pack_status,
        "wire_format": plan.wire_format,
        "pending_total": plan.pending_total,
        "already_translated": plan.already_done,
        "tm_hits": len(plan.tm_hits),
        "duplicates_skipped": plan.duplicates,
        "batches": len(plan.batches),
        "segments_in_batches": sum(len(b) for b in plan.batches),
        "estimated_input_tokens": plan.input_tokens,
        "wire_overhead_tokens": plan.wire_overhead_tokens,
        "context_tokens": plan.context_tokens,
        "glossary_tokens": plan.glossary_tokens,
        "voice_tokens": plan.voice_tokens,
        "estimated_output_tokens": plan.output_tokens,
        "fuzzy_suggestions": plan.fuzzy_suggestions,
        "batch_dir": str(run_dir),
        "translations_dir": str(tr_dir),
    }
    if voice_bible_obj is not None and voice_bible_obj.source_path:
        summary["voice_bible_file"] = voice_bible_obj.source_path
    _check_budget(plan.input_tokens, a.budget_tokens, summary)
    if a.dry_run:
        summary["dry_run"] = True
        _print(summary)
        return ExitCode.OK

    prefix_md = render_stable_prefix(
        source_lang=src_lang,
        target_lang=tgt_lang,
        style_guide_path=_style_guide_ref(tgt_lang),
        glossary=glossary_obj,
        voice_bible=voice_bible_obj,
        wire_format=plan.wire_format,
    )
    stable_prefix_path = work / "stable-prefix.md"
    if not stable_prefix_path.exists():
        write_new_text(stable_prefix_path, prefix_md)
    elif plan.batches:
        stable_prefix_path = run_dir / "stable-prefix.md"
        write_new_text(stable_prefix_path, prefix_md)
    if stable_prefix_path.exists():
        summary["stable_prefix_file"] = str(stable_prefix_path)

    if plan.tm_hits:
        lines = "".join(json.dumps({"id": i, "text": t}, ensure_ascii=False) + "\n" for i, t in plan.tm_hits.items())
        write_new_text(unique_path(tr_dir / f"tm-{stamp}.jsonl"), lines)

    files = []
    for n, batch in enumerate(plan.batches, 1):
        name = f"batch-{n:04d}.jsonl"
        meta_name = f"batch-{n:04d}.meta.json"
        if plan.wire_format == "compact":
            body = "".join(json.dumps({"i": s.id, "t": s.text}, ensure_ascii=False) + "\n" for s in batch)
        else:
            body = "".join(json.dumps({"id": s.id, "text": s.text}, ensure_ascii=False) + "\n" for s in batch)
        write_new_text(run_dir / name, body)
        ctx = plan.batch_contexts[n - 1] if n - 1 < len(plan.batch_contexts) else []
        gl_entry = plan.batch_glossaries[n - 1] if n - 1 < len(plan.batch_glossaries) else None
        v_entry = plan.batch_voices[n - 1] if n - 1 < len(plan.batch_voices) else []
        batch_meta: dict = {
            "batch_file": name,
            "wire_format": plan.wire_format,
            "context": ctx,
        }
        if gl_entry is not None:
            batch_meta["glossary"] = gl_entry
        if v_entry:
            batch_meta["voices"] = v_entry
        write_new_text(run_dir / meta_name, json.dumps(batch_meta, indent=2, ensure_ascii=False))
        file_entry: dict = {
            "file": name,
            "meta_file": meta_name,
            "segments": len(batch),
            "translations_file": str(tr_dir / name),
            "context": ctx,
        }
        if gl_entry is not None:
            file_entry["glossary"] = gl_entry
        if v_entry:
            file_entry["voices"] = v_entry
        files.append(file_entry)

    if files:
        schema_desc = '{"i", "t"} (or {"id", "text"})' if plan.wire_format == "compact" else '{"id", "text"}'
        index = {
            **summary,
            "files": files,
            "instructions": (
                f"Translate each line's text into {tgt_prof.name}. Keep every token like ⟦P1⟧ exactly once. "
                "Do not translate context items with do_not_translate=true. "
                f"Write {schema_desc} JSONL lines to the matching translations_file."
            ),
        }
        write_new_text(run_dir / "index.json", json.dumps(index, indent=2, ensure_ascii=False))
    _print(summary)
    return ExitCode.OK


def cmd_apply(a) -> int:
    from tlate.checkpoint import SegmentStateLog
    from tlate.formats.base import ApplyOptions
    from tlate.memory import TranslationMemory
    from tlate.pipeline import apply_translations
    from tlate.segments import meta_path_for, read_meta, read_translations

    result_dir = Path(a.result) if a.result else None
    manifest: dict = {}
    seg_meta: dict = {}
    if result_dir:
        manifest = read_manifest(result_dir)
        raw_src = a.source_lang if a.source_lang is not None else manifest.get("source_language", "auto")
        src_lang = normalize_lang(raw_src, allow_auto=True)
        tgt_lang = _resolve_target_lang(a.target_lang, manifest, "--result MANIFEST.json")
        tag = lang_file_tag(tgt_lang)

        source = Path(a.source) if a.source else Path(manifest["source_path"])
        seg_path = Path(a.segments) if a.segments else result_dir / "work" / "segments.jsonl"
        tr_path = Path(a.translations) if a.translations else result_dir / "work" / "translations"
        is_project = bool(manifest.get("mode") == "project" or source.is_dir())
        if a.out:
            out = Path(a.out)
        elif is_project:
            out = result_dir / "output"
        else:
            out = unique_path(result_dir / "output" / f"{source.stem}_{tag}{source.suffix}")
        tm_path = Path(a.tm) if a.tm else result_dir / "work" / "tm.jsonl"
    else:
        if not (a.source and a.segments and a.translations and a.out):
            raise UsageError("without --result you must give SOURCE, --segments, --translations and --out")
        source, seg_path, tr_path, out = Path(a.source), Path(a.segments), Path(a.translations), Path(a.out)
        tm_path = Path(a.tm) if a.tm else None
        if meta_path_for(seg_path).is_file():
            try:
                seg_meta = read_meta(seg_path)
            except TlateError:
                seg_meta = {}
        raw_src = a.source_lang if a.source_lang is not None else seg_meta.get("source_language", "auto")
        src_lang = normalize_lang(raw_src, allow_auto=True)
        tgt_lang = _resolve_target_lang(a.target_lang, seg_meta, "segments.meta.json")
        is_project = bool(seg_meta.get("mode") == "project" or source.is_dir())

    if not seg_meta and meta_path_for(seg_path).is_file():
        try:
            seg_meta = read_meta(seg_path)
        except TlateError:
            seg_meta = {}
    if seg_meta.get("mode") == "project":
        is_project = True

    limits = _limits_from_args(a)
    cfg = _load_effective_config(a, start=source, manifest=manifest or seg_meta)
    effective_enc = (
        getattr(a, "encoding", None)
        or seg_meta.get("encoding")
        or manifest.get("encoding")
        or cfg.encoding
    )
    allow_edit, allow_signed, ack_flags = _protection_flags(a, manifest if result_dir else None)
    translations = read_translations(tr_path)
    state_log = SegmentStateLog(result_dir / "work" / "state.jsonl") if (result_dir and not a.dry_run) else None

    if is_project:
        from tlate.project import apply_project

        summary = apply_project(
            source,
            seg_path,
            translations,
            out,
            allow_partial=a.allow_partial,
            options=ApplyOptions(
                set_lang=not a.keep_lang,
                lang=tgt_lang,
                source_lang=src_lang,
                allow_extra_pages=bool(a.allow_extra_pages),
                encoding=effective_enc,
            ),
            dry_run=a.dry_run,
            tm=TranslationMemory(tm_path) if tm_path and not a.dry_run else None,
            state_log=state_log,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            limits=limits,
            result_dir=result_dir if not a.dry_run else None,
        )
        summary["source_language"] = src_lang
        summary["target_language"] = tgt_lang
        report_path = Path(a.report) if a.report else (
            unique_path(result_dir / "reports" / "apply-report.json") if result_dir and not a.dry_run else None
        )
        if report_path:
            write_new_text(report_path, json.dumps(summary, indent=2, ensure_ascii=False))
            summary["report"] = str(report_path)
        _print(summary)
        return ExitCode.OK
    res = apply_translations(
        source,
        seg_path,
        translations,
        out,
        allow_partial=a.allow_partial,
        options=ApplyOptions(
            set_lang=not a.keep_lang,
            lang=tgt_lang,
            source_lang=src_lang,
            allow_extra_pages=bool(a.allow_extra_pages),
            encoding=effective_enc,
        ),
        dry_run=a.dry_run,
        tm=TranslationMemory(tm_path) if tm_path and not a.dry_run else None,
        state_log=state_log,
        allow_edit_restricted=allow_edit,
        allow_signed=allow_signed,
        limits=limits,
    )
    summary = {
        "output": str(out),
        "written": res.written,
        "dry_run": a.dry_run,
        "source_language": src_lang,
        "target_language": tgt_lang,
        "translated": res.translated,
        "identical_to_source": res.unchanged_source,
        "propagated_from_duplicates": res.propagated,
        "skipped_non_text": res.skipped,
        "kept_source_ids": res.kept_source_ids,
        "problems": res.problems,
        "review_flags": res.report.flags,
        "notes": res.report.notes,
        "source_sha256_unchanged": True,
        "signature_neutralized": res.signature_neutralized,
    }
    if res.protection_report and res.protection_report.legal_notice_needed:
        summary["legal_notice_needed"] = True
        summary["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if res.report.metadata:
        summary["layout_metadata"] = res.report.metadata
    if res.written and result_dir:
        record_output(result_dir, out, {"kind": "apply"})
    if res.signature_neutralized:
        prov = {
            "source_sha256": res.source_sha256,
            "output_sha256": res.output_sha256,
            "detections": [d.to_dict() for d in res.protection_report.detections] if res.protection_report else [],
            "tool_version": __version__,
            "utc_time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "language_pair": {"from": src_lang, "to": tgt_lang},
            "acknowledged_flags": ack_flags,
            "signature_neutralized": True,
            "note": "unsigned derivative translation; not certified",
        }
        if not a.dry_run:
            if a.provenance:
                prov_path = unique_path(Path(a.provenance))
            elif result_dir:
                prov_path = unique_path(result_dir / "reports" / "provenance.json")
            else:
                prov_path = unique_path(out.with_name(f"{out.stem}.provenance.json"))
            write_new_text(prov_path, json.dumps(prov, indent=2, ensure_ascii=False))
            summary["provenance_file"] = str(prov_path)
    report_path = Path(a.report) if a.report else (
        unique_path(result_dir / "reports" / "apply-report.json") if result_dir and not a.dry_run else None
    )
    if report_path:
        write_new_text(report_path, json.dumps(summary, indent=2, ensure_ascii=False))
        summary["report"] = str(report_path)
    _print(summary)
    return ExitCode.OK


def cmd_compare(a) -> int:
    from tlate.compare import compare_files

    limits = _limits_from_args(a)
    pages = [int(p) for p in a.pages.split(",")] if a.pages else [1]
    outs = compare_files(
        Path(a.source),
        Path(a.translated),
        Path(a.out),
        pages=pages,
        zoom=a.zoom,
        limits=limits,
        allow_edit_restricted=bool(a.allow_edit_restricted),
        allow_signed=bool(a.allow_signed),
    )
    _print({"images": [str(p) for p in outs]})
    return ExitCode.OK


def _collect_result_review_artifacts(res_dir: Path | None) -> tuple[Path | None, Path | None, list[dict]]:
    if res_dir is None:
        return None, None, []
    reports_dir = res_dir / "reports"
    apply_report: Path | None = None
    if reports_dir.is_dir():
        cands = sorted(reports_dir.glob("apply-report*.json"), key=lambda p: (p.stat().st_mtime_ns, p.stem))
        if cands:
            apply_report = cands[-1]
    state_log = res_dir / "work" / "state.jsonl"
    state_log_path = state_log if state_log.is_file() else None
    fuzzy: list[dict] = []
    batches_dir = res_dir / "work" / "batches"
    if batches_dir.is_dir():
        for idx_file in sorted(batches_dir.glob("run-*/index.json")):
            try:
                data = json.loads(idx_file.read_text(encoding="utf-8"))
                fuzzy.extend(data.get("fuzzy_suggestions") or [])
            except (OSError, json.JSONDecodeError):
                continue
    return apply_report, state_log_path, fuzzy


def cmd_qa(a) -> int:
    from tlate.qa import generate_review_csv, run_qa
    from tlate.segments import meta_path_for, read_meta

    manifest: dict = {}
    res_dir: Path | None = Path(a.result) if a.result else None
    seg_path: Path | None = Path(a.segments) if a.segments else None
    tr_path: Path | None = Path(a.translations) if a.translations else None
    if res_dir is not None:
        if (res_dir / MANIFEST).is_file():
            manifest = read_manifest(res_dir)
        if seg_path is None:
            cand_seg = res_dir / "work" / "segments.jsonl"
            if cand_seg.is_file():
                seg_path = cand_seg
        if tr_path is None:
            cand_tr = res_dir / "work" / "translations"
            if cand_tr.exists():
                tr_path = cand_tr

    if not manifest and seg_path is not None and meta_path_for(seg_path).is_file():
        try:
            manifest = read_meta(seg_path)
        except TlateError:
            manifest = {}

    raw_src = a.source_lang if a.source_lang is not None else manifest.get("source_language", "auto")
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = _resolve_target_lang(a.target_lang, manifest, "--result MANIFEST.json")
    _warn_pack_status(tgt_lang)

    is_project = bool(manifest.get("mode") == "project")
    if a.source and a.target:
        src, tgt = Path(a.source), Path(a.target)
    elif res_dir is not None and is_project:
        src = Path(a.source) if a.source else Path(manifest["source_path"])
        tgt = Path(a.target) if a.target else (res_dir / "output")
    else:
        raise UsageError("give SOURCE and TARGET (or --result for a project workspace)")

    if src.is_dir() or is_project:
        from tlate.project import run_project_qa

        if not src.is_dir():
            raise InputError(f"directory not found: {src}")
        if not tgt.is_dir():
            raise InputError(f"directory not found: {tgt}")
        if src.resolve() == tgt.resolve():
            raise UsageError("source and target directories are the same")
        cfg = _load_effective_config(a, start=src, manifest=manifest)
        gl_path = Path(a.glossary) if a.glossary else cfg.resolve_path(cfg.glossary)
        vb_path = Path(a.voice_bible) if getattr(a, "voice_bible", None) else cfg.resolve_path(cfg.voice_bible)
        effective_enc = getattr(a, "encoding", None) or manifest.get("encoding") or cfg.encoding
        res = run_project_qa(
            src,
            tgt,
            glossary_path=gl_path,
            voice_bible=vb_path,
            source_lang=src_lang,
            target_lang=tgt_lang,
            segments_path=seg_path,
            translations_path=tr_path,
            files_meta=manifest.get("files") if manifest else None,
            config=cfg,
            encoding=effective_enc,
            result_dir=res_dir,
        )
    else:
        for p in (src, tgt):
            if not p.is_file():
                raise InputError(f"file not found: {p}")
        if src.resolve() == tgt.resolve():
            raise UsageError("source and target are the same file")
        cfg = _load_effective_config(a, start=src, manifest=manifest)
        gl_path = Path(a.glossary) if a.glossary else cfg.resolve_path(cfg.glossary)
        vb_path = Path(a.voice_bible) if getattr(a, "voice_bible", None) else cfg.resolve_path(cfg.voice_bible)
        effective_enc = getattr(a, "encoding", None) or manifest.get("encoding") or cfg.encoding
        res = run_qa(
            src,
            tgt,
            gl_path,
            a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            segments_path=seg_path,
            translations_path=tr_path,
            voice_bible=vb_path,
            config=cfg,
            encoding=effective_enc,
            result_dir=res_dir,
        )
    csv_meta: dict | None = None
    if a.review_csv:
        apply_report_path, state_log_path, fuzzy = _collect_result_review_artifacts(res_dir)
        csv_path, total_rows, flagged_rows = generate_review_csv(
            Path(a.review_csv),
            segments_path=seg_path,
            translations_path=tr_path,
            source=src if src.is_file() else None,
            target=tgt if tgt.is_file() else None,
            fmt=a.format,
            apply_report_path=apply_report_path,
            state_log_path=state_log_path,
            fuzzy_suggestions=fuzzy,
        )
        csv_meta = {
            "review_csv": str(csv_path),
            "review_csv_rows": total_rows,
            "review_csv_flagged": flagged_rows,
        }
        log.info("review CSV saved: %s (%d rows, %d flagged)", csv_path, total_rows, flagged_rows)

    md = res.to_markdown(src, tgt)
    if a.json:
        payload = res.to_dict(src, tgt)
        if csv_meta is not None:
            payload.update(csv_meta)
        _print(payload)
    else:
        _print(md)
    if a.report:
        rp = unique_path(Path(a.report))
        write_new_text(rp, md)
        log.info("report saved: %s", rp)
    if res.errors or (a.strict and res.warnings):
        return ExitCode.FAILED
    return ExitCode.OK


def cmd_review_sheet(a) -> int:
    from tlate.qa import generate_review_csv

    res_dir: Path | None = Path(a.result) if a.result else None
    seg_path: Path | None = Path(a.segments) if a.segments else None
    tr_path: Path | None = Path(a.translations) if a.translations else None
    apply_report_path: Path | None = Path(a.apply_report) if a.apply_report else None
    state_log_path: Path | None = None
    fuzzy: list[dict] = []

    if res_dir is not None:
        if seg_path is None:
            cand_seg = res_dir / "work" / "segments.jsonl"
            if cand_seg.is_file():
                seg_path = cand_seg
        if tr_path is None:
            cand_tr = res_dir / "work" / "translations"
            if cand_tr.exists():
                tr_path = cand_tr
        auto_apply, state_log_path, fuzzy = _collect_result_review_artifacts(res_dir)
        if apply_report_path is None:
            apply_report_path = auto_apply

    if a.out:
        out_path = Path(a.out)
    elif res_dir is not None:
        out_path = unique_path(res_dir / "reports" / "review_sheet.csv")
    else:
        raise UsageError("give --out <review.csv> (or --result <result folder>)")

    written, total_rows, flagged_rows = generate_review_csv(
        out_path,
        segments_path=seg_path,
        translations_path=tr_path,
        source=Path(a.source) if a.source else None,
        target=Path(a.target) if a.target else None,
        fmt=a.format,
        apply_report_path=apply_report_path,
        state_log_path=state_log_path,
        fuzzy_suggestions=fuzzy,
        sample_ratio=a.sample_ratio,
        min_sample=a.min_sample,
    )
    _print(
        {
            "review_csv": str(written),
            "total_rows": total_rows,
            "flagged_rows": flagged_rows,
            "sampled_rows": total_rows - flagged_rows,
        }
    )
    return ExitCode.OK


def cmd_verify(a) -> int:
    ok, messages = verify_result_dir(Path(a.result))
    _print("\n".join(messages))
    return ExitCode.OK if ok else ExitCode.FAILED


def cmd_sync(a) -> int:
    from tlate.memory import TranslationMemory
    from tlate.pipeline import extract_file
    from tlate.segments import meta_path_for, read_meta, read_segments, write_segments
    from tlate.sync import sync_segments, write_sync_translations

    src = Path(a.source)
    if not src.exists():
        raise InputError(f"source not found: {src}")
    limits = _limits_from_args(a)
    manifest: dict = {}
    res_dir: Path | None = Path(a.result) if a.result else None
    seg_path: Path | None = Path(a.out) if a.out else None

    if res_dir is not None:
        if (res_dir / MANIFEST).is_file():
            manifest = read_manifest(res_dir)
        if seg_path is None:
            seg_path = res_dir / "work" / "segments.jsonl"
        tr_dir = Path(a.translations) if a.translations else (res_dir / "work" / "translations")
        tm_path = Path(a.tm) if a.tm else (res_dir / "work" / "tm.jsonl")
    else:
        if seg_path is None and src.suffix.lower() != ".jsonl":
            raise UsageError("give --result <result folder> or --out <segments.jsonl>")
        if src.suffix.lower() == ".jsonl":
            seg_path = src
        work_base = seg_path.parent if seg_path is not None else src.parent
        tr_dir = Path(a.translations) if a.translations else (work_base / "translations")
        tm_path = Path(a.tm) if a.tm else (work_base / "tm.jsonl")

    if not manifest and seg_path is not None and meta_path_for(seg_path).is_file():
        try:
            manifest = read_meta(seg_path)
        except TlateError:
            manifest = {}

    cfg = _load_effective_config(a, start=src, manifest=manifest)
    raw_src = a.source_lang if a.source_lang is not None else manifest.get("source_language", cfg.source_lang or "auto")
    src_lang = normalize_lang(raw_src, allow_auto=True)
    tgt_lang = _resolve_target_lang(a.target_lang, manifest, "--result MANIFEST.json")
    _warn_pack_status(tgt_lang)
    allow_edit, allow_signed, _ = _protection_flags(a, manifest)

    is_project = bool(src.is_dir() or manifest.get("mode") == "project")
    if src.suffix.lower() == ".jsonl":
        segments = read_segments(src)
    elif seg_path is not None and seg_path.is_file():
        segments = read_segments(seg_path)
    elif is_project:
        from tlate.project import extract_project

        segments, meta = extract_project(
            src,
            seg_path or (src / "_dry.jsonl"),
            files_meta=manifest.get("files") if manifest else None,
            source_lang=src_lang,
            target_lang=tgt_lang,
            config=cfg,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            dry_run=True,
        )
        if seg_path is not None and not a.dry_run:
            write_segments(seg_path, segments, meta)
    else:
        _, segments, meta = extract_file(
            src,
            a.format,
            source_lang=src_lang,
            target_lang=tgt_lang,
            limits=limits,
            allow_edit_restricted=allow_edit,
            allow_signed=allow_signed,
            config=cfg,
        )
        if seg_path is not None and not a.dry_run:
            write_segments(seg_path, segments, meta)

    tm_obj = TranslationMemory(tm_path)
    sync_res = sync_segments(
        segments,
        Path(a.existing_target),
        previous_source=Path(a.previous_source) if a.previous_source else None,
        fmt=a.format,
        source_lang=src_lang,
        target_lang=tgt_lang,
        config=cfg,
        tm=tm_obj,
        is_project=is_project,
        allow_edit_restricted=allow_edit,
        allow_signed=allow_signed,
    )
    sync_res.sync_translations_file = write_sync_translations(
        tr_dir,
        sync_res.seeded_translations,
        tm=tm_obj if not a.dry_run else None,
        seg_by_id={s.id: s for s in segments},
        dry_run=a.dry_run,
    )
    payload = {
        "source_language": src_lang,
        "target_language": tgt_lang,
        "mode": "project" if is_project else "single",
        "segments_file": str(seg_path) if seg_path else None,
        "translations_dir": str(tr_dir),
        **sync_res.to_dict(),
    }
    if a.dry_run:
        payload["dry_run"] = True
    _print(payload)
    return ExitCode.OK


def cmd_glossary_scan(a) -> int:
    from tlate.glossary import Glossary, check_pairs, count_term, parse_glossary, scan_candidates
    from tlate.protect import restore, strip_tokens
    from tlate.segments import meta_path_for, read_meta, read_segments, read_translations

    inp = Path(a.input)
    meta: dict = {}
    if inp.suffix == ".jsonl":
        segments = read_segments(inp)
        if meta_path_for(inp).is_file():
            meta = read_meta(inp)
        raw_src = a.source_lang if a.source_lang is not None else meta.get("source_language", "auto")
        src_lang = normalize_lang(raw_src, allow_auto=True)
        tgt_lang = _resolve_target_lang(a.target_lang, meta, "segments.meta.json")
    else:
        from tlate.pipeline import extract_file

        raw_src = a.source_lang if a.source_lang is not None else "auto"
        src_lang = normalize_lang(raw_src, allow_auto=True)
        tgt_lang = _resolve_target_lang(a.target_lang, meta, "input file")
        _, segments, meta = extract_file(inp, a.format, source_lang=src_lang, target_lang=tgt_lang)
    src_tag = lang_file_tag(src_lang)
    tgt_tag = lang_file_tag(tgt_lang)

    texts = {s.id: strip_tokens(restore(s.text, s.protect)) for s in segments if s.status == "pending"}
    g = parse_glossary(Path(a.glossary)) if a.glossary else Glossary()
    known = {src_term.lower() for src_term, _ in g.pairs} | {x.lower() for x in g.excluded}
    cands = [
        (t, c)
        for t, c in scan_candidates(texts.values(), a.top, a.min_count, source_lang=src_lang)
        if t.lower() not in known
    ]
    lines = ["# Glossary scan", "", f"- Input: `{inp}`", f"- Segments: {len(texts)}", ""]
    if g.pairs:
        joined = "\n".join(texts.values())
        lines += ["## Glossary terms in source", "", f"| {src_tag} | {tgt_tag} | occurrences |", "|---|---|---|"]
        lines += [f"| {src_term} | {tgt_term} | {count_term(src_term, joined)} |" for src_term, tgt_term in g.pairs]
        lines.append("")
    lines += ["## Candidate terms (not yet in glossary)", "", "| Term | Occurrences |", "|---|---|"]
    lines += [f"| {t} | {c} |" for t, c in cands] or ["| (none) | |"]
    issues: list[str] = []
    if a.translations:
        tr = read_translations(Path(a.translations))
        seg_by_id = {s.id: s for s in segments}
        items = [
            (i, texts[i], strip_tokens(restore(t, seg_by_id[i].protect))) for i, t in tr.items() if i in texts
        ]
        issues = check_pairs(g, items)
        lines += ["", "## Glossary compliance on translations", ""]
        lines += [f"- {x}" for x in issues] or ["- (no issues)"]
    md = "\n".join(lines) + "\n"
    _print(md)
    if a.out:
        write_new_text(unique_path(Path(a.out)), md)
    return ExitCode.FAILED if any(x.startswith("ERROR") for x in issues) else ExitCode.OK


def cmd_lang_check(a) -> int:
    report = check_language_packs(
        a.codes or None,
        languages_dir=Path(a.dir) if a.dir else None,
    )
    if a.json:
        _print(report)
    else:
        lines = [
            f"Language packs checked: {report['checked']} ({report['languages_dir']})",
        ]
        for pk in report["packs"]:
            mark = "OK" if pk["valid"] else "FAIL"
            lines.append(f"- {mark}: {pk['code']} (status={pk['status']})")
            for err in pk["errors"]:
                lines.append(f"    {err}")
        if not report["packs"] and report["errors"]:
            lines.extend(f"ERROR: {e}" for e in report["errors"])
        _print("\n".join(lines))
    return ExitCode.OK if report["valid"] else ExitCode.FAILED


# --------------------------------------------------------------------------- parser


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # usage errors -> exit 2 with a short message
        self.print_usage(sys.stderr)
        self.exit(ExitCode.USAGE, f"{self.prog}: error: {message}\n")


def _add_limit_args(
    subparser: argparse.ArgumentParser,
    *,
    include_file_limits: bool = True,
    include_page_limits: bool = True,
    include_segment_limits: bool = True,
    include_budget: bool = True,
) -> None:
    if include_budget:
        subparser.add_argument(
            "--budget-tokens",
            type=int,
            default=None,
            help="fail with exit 7 if estimated input tokens exceed this budget (never trims)",
        )
    if include_file_limits:
        subparser.add_argument("--max-file-mb", type=float, default=None, help="max input file size in MiB")
    if include_page_limits:
        subparser.add_argument("--max-pages", type=int, default=None, help="max PDF/document page count")
    if include_segment_limits:
        subparser.add_argument("--max-segments", type=int, default=None, help="max extracted segment count")


def _add_protection_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--allow-edit-restricted",
        action="store_true",
        help="acknowledge authorization to translate an edit-restricted file",
    )
    subparser.add_argument(
        "--allow-signed",
        action="store_true",
        help="acknowledge that the original digital signature will not be valid for the translated output",
    )


def _add_config_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("--config", help="path to tlate.toml project config")
    subparser.add_argument("--profile", help="override tlate.toml profile preset (e.g. rpgmaker, unity, web)")
    subparser.add_argument(
        "--encoding",
        help="explicit text encoding (e.g. utf-8, shift_jis, cp932, utf-16-le, euc_kr, gb18030, cp1252)",
    )


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="count", default=0, help="debug logging")
    common.add_argument("-q", "--quiet", action="store_true", help="warnings and errors only")
    common.add_argument("--log-file", help="also append logs to this file")

    p = _Parser(prog="tlate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                parents=[common])
    p.add_argument("--version", action="version", version=f"tlate {__version__}")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)

    s = sub.add_parser(
        "setup",
        parents=[common],
        help="bootstrap a standalone translation folder (no git clone needed)",
    )
    s.add_argument("directory", nargs="?", default=".", help="target workspace folder (default: current directory)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("init", parents=[common], help="create a safe result folder (NOT a git repo)")
    s.add_argument("source", help="source file or project directory")
    s.add_argument("--from", dest="source_lang", default="auto", help="source language code or 'auto' (default: auto)")
    s.add_argument("--to", dest="target_lang", required=True, help="target language code (BCP-47, e.g. en, id, ja, ar)")
    s.add_argument("--out-root", help="parent folder (default: tlate-output/ next to the source)")
    _add_config_args(s)
    _add_limit_args(s, include_page_limits=False, include_segment_limits=False, include_budget=False)
    _add_protection_args(s)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser(
        "inspect",
        parents=[common],
        help="inspect a file or directory (format, encryption, size, segments)",
    )
    s.add_argument("file", help="source file or project directory")
    s.add_argument("--format", help="force a format handler")
    s.add_argument("--from", dest="source_lang", default="auto", help="source language code or 'auto' (default: auto)")
    s.add_argument("--to", dest="target_lang", required=True, help="target language code (BCP-47, e.g. en, id, ja, ar)")
    s.add_argument("--max-tokens", type=int, default=1500, help="estimated input tokens per batch for cost preview")
    _add_config_args(s)
    _add_limit_args(s)
    _add_protection_args(s)
    s.add_argument("--json", help="also write the report to this NEW file")
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("extract", parents=[common], help="extract segments to JSONL")
    s.add_argument("source", help="source file or project directory")
    s.add_argument("--result", help="result folder from init (writes work/segments.jsonl)")
    s.add_argument("--out", help="explicit segments.jsonl path")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required without --result)")
    s.add_argument("--format")
    s.add_argument("--resume", action="store_true", help="resume interrupted extraction from checkpoint")
    s.add_argument("--existing-target", help="seed unchanged translations from an existing target file/dir")
    s.add_argument("--previous-source", help="optional previous source file/dir for 3-way patch sync")
    s.add_argument("--max-tokens", type=int, default=1500, help="estimated input tokens per batch for cost preview")
    _add_config_args(s)
    _add_limit_args(s)
    _add_protection_args(s)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_extract)

    s = sub.add_parser("ocr", parents=[common], help="hybrid OCR + text-layer extraction for PDFs")
    s.add_argument("source")
    s.add_argument("--result", help="result folder from init (writes work/segments.jsonl)")
    s.add_argument("--out", help="explicit segments.jsonl path")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required without --result)")
    s.add_argument(
        "--engine",
        choices=["auto", "tesserocr", "tesseract", "rapidocr"],
        default=None,
        help="OCR engine (default: TLATE_OCR_ENGINE or auto)",
    )
    s.add_argument("--dpi", type=int, default=200, help="rasterization DPI for OCR pages (default: 200)")
    s.add_argument(
        "--min-confidence",
        type=float,
        default=0.75,
        help="flag OCR boxes below this confidence 0.0..1.0 (default: 0.75)",
    )
    s.add_argument("--overlay-dir", help="write visual bbox overlay PNGs into this directory")
    s.add_argument(
        "--overlays",
        action="store_true",
        help="write bbox overlays to <result>/reports/ocr-overlays (or next to --out)",
    )
    s.add_argument("--resume", action="store_true", help="resume interrupted OCR from checkpoint")
    s.add_argument(
        "--export-crops",
        action="store_true",
        help="export cropped PNGs ONLY for flagged low-confidence OCR segments",
    )
    s.add_argument("--crop-dir", help="write flagged crop PNGs into this directory (implies --export-crops)")
    s.add_argument(
        "--crop-max-side",
        type=int,
        default=512,
        help="max pixel width/height for exported crop PNGs (default: 512)",
    )
    s.add_argument("--max-tokens", type=int, default=1500, help="estimated input tokens per batch for cost preview")
    _add_limit_args(s)
    _add_protection_args(s)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_ocr)

    s = sub.add_parser("pilot", parents=[common], help="sample representative pending segments for pilot review")
    s.add_argument("segments", help="path to segments.jsonl")
    s.add_argument("--count", type=int, default=10, help="number of segments to sample (default: 10)")
    s.add_argument("--out", help="write sampled pilot segments to this NEW JSONL file")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_pilot)

    s = sub.add_parser("batch", parents=[common], help="plan token-budgeted batches of pending segments (resumable)")
    s.add_argument("segments")
    s.add_argument("--translations", help="existing translations dir (default: <work>/translations)")
    s.add_argument("--tm", help="translation memory JSONL (default: <work>/tm.jsonl)")
    s.add_argument("--out-dir", help="batch output dir (default: <work>/batches)")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required unless in metadata)")
    s.add_argument("--max-tokens", type=int, default=1500, help="estimated input tokens per batch")
    s.add_argument(
        "--context-segments",
        type=int,
        default=1,
        help="max preceding read-only context segments per batch (default: 1)",
    )
    s.add_argument("--glossary", help="glossary.md path for relevant-only per-batch term injection")
    s.add_argument(
        "--voice-bible",
        help=(
            "voice-bible.md path for style, register, and character voice locking "
            "(auto-detected beside glossary.md or in <result>/voice-bible.md)"
        ),
    )
    s.add_argument(
        "--wire-format",
        choices=["jsonl", "compact"],
        default="jsonl",
        help="batch JSONL schema: jsonl ({id,text}) or compact ({i,t})",
    )
    s.add_argument(
        "--fuzzy-tm",
        action="store_true",
        help="include review_required fuzzy TM suggestions without auto-applying",
    )
    s.add_argument(
        "--no-structure-grouping",
        action="store_true",
        help="disable heading/table structure-aware batch grouping",
    )
    _add_config_args(s)
    _add_limit_args(s, include_file_limits=False, include_page_limits=False)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_batch)

    s = sub.add_parser("apply", parents=[common], help="write a NEW translated file or project folder")
    s.add_argument("source", nargs="?")
    s.add_argument("--result", help="result folder from init (derives all paths)")
    s.add_argument("--segments")
    s.add_argument("--translations", help="translations JSONL file or directory")
    s.add_argument("--out", help="output path (must not exist)")
    s.add_argument("--tm", help="append applied pairs to this translation memory JSONL")
    s.add_argument("--report", help="write the apply report JSON to this NEW file")
    s.add_argument("--provenance", help="write provenance JSON (when neutralizing signatures) to this NEW file")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required unless in metadata)")
    s.add_argument("--allow-partial", action="store_true", help="keep source text for missing/invalid segments")
    s.add_argument("--keep-lang", action="store_true", help="do not set the document language metadata in output")
    s.add_argument(
        "--allow-extra-pages",
        action="store_true",
        help="allow overflowing PDF blocks to spill onto appended continuation pages (default: keep source page count)",
    )
    _add_config_args(s)
    _add_limit_args(s, include_budget=False)
    _add_protection_args(s)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_apply)

    s = sub.add_parser("compare", parents=[common], help="render a side-by-side PNG (source | translation)")
    s.add_argument("source")
    s.add_argument("translated")
    s.add_argument("--out", required=True, help="PNG path (multiple pages get -p<N> suffixes)")
    s.add_argument("--pages", help="comma-separated 1-based pages (PDF), default 1")
    s.add_argument("--zoom", type=float, default=1.5)
    _add_limit_args(s, include_segment_limits=False, include_budget=False)
    _add_protection_args(s)
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("qa", parents=[common], help="automated QA between source and translated file/dir")
    s.add_argument("source", nargs="?")
    s.add_argument("target", nargs="?")
    s.add_argument("--result", help="result folder from init (infers segments, translations, and languages)")
    s.add_argument("--segments", help="optional segments.jsonl for duplicate consistency check")
    s.add_argument("--translations", help="optional translations file/dir for duplicate consistency check")
    s.add_argument("--glossary")
    s.add_argument(
        "--voice-bible",
        help="optional voice-bible.md for light register/avoid-term QA (auto-detected beside glossary or in <result>)",
    )
    s.add_argument("--report", help="Markdown report path (never overwritten; -N suffix added)")
    s.add_argument("--review-csv", help="write deterministic CSV human-review sheet to this NEW file")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto' (default: auto)")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required without --result)")
    s.add_argument("--format")
    s.add_argument("--json", action="store_true", help="print QA result as JSON instead of Markdown")
    s.add_argument("--strict", action="store_true", help="warnings also fail (exit 1)")
    _add_config_args(s)
    s.set_defaults(func=cmd_qa)

    s = sub.add_parser(
        "review-sheet",
        parents=[common],
        help="generate a deterministic CSV human-review sheet (flagged + stratified sample)",
    )
    s.add_argument("--result", help="result folder from init (infers segments, translations, and flags)")
    s.add_argument("--segments", help="segments.jsonl path")
    s.add_argument("--translations", help="translations file/dir")
    s.add_argument("--apply-report", help="optional apply-report.json for layout/overflow review flags")
    s.add_argument("--source", help="optional source file when --segments is omitted")
    s.add_argument("--target", help="optional translated file when --segments is omitted")
    s.add_argument("--format", help="optional format handler when --source/--target are used")
    s.add_argument("--out", help="output CSV path (exclusive write; never overwrites)")
    s.add_argument("--sample-ratio", type=float, default=0.10, help="stratified unflagged sample ratio (default: 0.10)")
    s.add_argument("--min-sample", type=int, default=10, help="minimum unflagged sample rows (default: 10)")
    s.set_defaults(func=cmd_review_sheet)

    s = sub.add_parser("verify", parents=[common], help="verify source and recorded outputs are unchanged")
    s.add_argument("result")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser(
        "sync",
        parents=[common],
        help="seed unchanged translations from an existing target file/directory",
    )
    s.add_argument("source", help="updated source file, directory, or segments.jsonl")
    s.add_argument("--existing-target", required=True, help="existing translated file or directory")
    s.add_argument("--previous-source", help="optional previous source file/directory for 3-way sync")
    s.add_argument("--result", help="result folder from init")
    s.add_argument("--out", help="explicit segments.jsonl path")
    s.add_argument("--translations", help="translations dir for sync-*.jsonl (default: <work>/translations)")
    s.add_argument("--tm", help="translation memory JSONL")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required without --result)")
    s.add_argument("--format")
    _add_config_args(s)
    _add_limit_args(s, include_budget=False)
    _add_protection_args(s)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser("glossary-scan", parents=[common], help="find term candidates and glossary violations")
    s.add_argument("input", help="source file or segments.jsonl")
    s.add_argument("--glossary")
    s.add_argument("--translations")
    s.add_argument("--from", dest="source_lang", default=None, help="source language code or 'auto'")
    s.add_argument("--to", dest="target_lang", default=None, help="target language code (required unless in metadata)")
    s.add_argument("--top", type=int, default=40)
    s.add_argument("--min-count", type=int, default=2)
    s.add_argument("--format")
    s.add_argument("--out")
    s.set_defaults(func=cmd_glossary_scan)

    lang_p = sub.add_parser("lang", parents=[common], help="inspect and validate language packs")
    lang_sub = lang_p.add_subparsers(dest="lang_command", required=True, parser_class=_Parser)
    lc = lang_sub.add_parser("check", parents=[common], help="validate language packs under languages/")
    lc.add_argument("codes", nargs="*", help="optional BCP-47 language pack codes to check (default: all)")
    lc.add_argument("--dir", help="override languages directory path")
    lc.add_argument("--json", action="store_true", help="print machine-readable JSON output")
    lc.set_defaults(func=cmd_lang_check)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    a = parser.parse_args(argv)
    _setup_logging(a.verbose, a.quiet, a.log_file)
    try:
        return int(a.func(a))
    except TlateError as exc:
        log.error("%s", exc)
        return int(exc.exit_code)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
