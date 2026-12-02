"""Extract and apply pipelines shared by the CLI and tests."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path

from tlate.checkpoint import ExtractCheckpoint, SegmentStateLog
from tlate.errors import InputError, OverwriteRefusedError, SafetyError, ValidationError
from tlate.formats import handler_for_path
from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.languages import normalize_lang
from tlate.limits import ResourceLimits, check_file_size, check_segment_count, flag_oversized_segment
from tlate.memory import TranslationMemory, normalize_key
from tlate.protect import apply_extra_patterns, check_tokens, has_translatable_text
from tlate.protection import (
    LEGAL_NOTICE_MESSAGE,
    LegalContentScanner,
    ProtectionReport,
    enforce_protection_policy,
)
from tlate.safety import ensure_distinct_output, sha256_file, write_new_bytes
from tlate.segments import (
    Segment,
    meta_path_for,
    read_meta,
    read_segments,
    stream_write_segments,
    write_segments,
)
from tlate.skip_rules import classify_skip_reason

log = logging.getLogger("tlate")


def _prepare_handler_with_policy(
    source: Path,
    fmt: str | None = None,
    *,
    limits: ResourceLimits | None = None,
    command: str = "extract",
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    config=None,
) -> tuple[FormatHandler, ProtectionReport]:
    source = Path(source)
    if not source.is_file():
        raise InputError(f"file not found: {source}")
    check_file_size(source, limits)
    handler = handler_for_path(source, fmt, config=config)
    report = enforce_protection_policy(
        source,
        command=command,
        fmt=handler.name,
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        limits=limits,
    )
    handler.ensure_available()
    handler.check_access(source)
    return handler, report


def prepare_handler(
    source: Path,
    fmt: str | None = None,
    *,
    limits: ResourceLimits | None = None,
) -> FormatHandler:
    handler, _ = _prepare_handler_with_policy(source, fmt, limits=limits, command="extract")
    return handler


def _finalize_segment(
    seg: Segment,
    *,
    src_lang: str,
    tgt_lang: str | None,
    limits: ResourceLimits | None,
    config=None,
) -> Segment:
    seg.source_lang = src_lang
    seg.target_lang = tgt_lang
    if config is not None:
        patterns = config.compiled_protect_patterns()
        if patterns and seg.text:
            masked, protect = apply_extra_patterns(seg.text, seg.protect, patterns)
            seg.text = masked
            seg.protect = protect
        for limit_key in ("max_chars", "max_lines", "max_bytes"):
            val = getattr(config, limit_key, None)
            if val is not None and limit_key not in seg.style:
                seg.style[limit_key] = val

    key_path = seg.loc.get("key") or seg.style.get("key")
    if seg.status == "pending":
        if config is not None and not has_translatable_text(seg.text):
            seg.status = "skip"
            seg.skip_reason = classify_skip_reason(
                seg.text,
                source_lang=src_lang,
                target_lang=tgt_lang,
                key=key_path,
                config=config,
            ) or "no_translatable_text"
        else:
            reason = classify_skip_reason(
                seg.text,
                source_lang=src_lang,
                target_lang=tgt_lang,
                key=key_path,
                config=config,
            )
            if reason is not None:
                seg.status = "skip"
                seg.skip_reason = reason
    elif seg.skip_reason is None:
        seg.skip_reason = (
            classify_skip_reason(
                seg.text,
                source_lang=src_lang,
                target_lang=tgt_lang,
                key=key_path,
                config=config,
            )
            or "no_translatable_text"
        )
    return flag_oversized_segment(seg, limits)


def _segment_unit_key(seg: Segment, index: int) -> str:
    if seg.type == "bookmark" or "bookmark_index" in seg.loc:
        return "bookmarks"
    if "part" in seg.loc:
        return f"part:{seg.loc['part']}"
    if "page" in seg.loc:
        return f"page:{seg.loc['page']}"
    return f"chunk:{index // 500}"


def extract_file(
    source: Path,
    fmt: str | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str | None = None,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    config=None,
    encoding: str | None = None,
) -> tuple[FormatHandler, list[Segment], dict]:
    source = Path(source)
    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False) if target_lang is not None else None
    effective_enc = encoding or (config.encoding if config is not None else None)
    handler, report = _prepare_handler_with_policy(
        source,
        fmt,
        limits=limits,
        command="extract",
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        config=config,
    )
    digest = sha256_file(source)
    segments = handler.extract_configured(source, encoding=effective_enc, config=config)
    check_segment_count(len(segments), limits)
    if sha256_file(source) != digest:
        raise SafetyError(f"source changed during extraction: {source}")
    legal_scanner = LegalContentScanner()
    for seg in segments:
        _finalize_segment(seg, src_lang=src_lang, tgt_lang=tgt_lang, limits=limits, config=config)
        legal_scanner.feed(seg.text)
    legal_res = legal_scanner.result()
    legal_needed = bool(report.legal_notice_needed or legal_res.needed)
    meta: dict = {
        "format": handler.name,
        "source_path": str(source.resolve()),
        "source_name": source.name,
        "source_size_bytes": source.stat().st_size,
        "source_sha256": digest,
        "source_language": src_lang,
        "legal_notice_needed": legal_needed,
    }
    if effective_enc:
        meta["encoding"] = effective_enc
    if config is not None and getattr(config, "config_path", None) is not None:
        meta["config_path"] = str(config.config_path)
    if config is not None and getattr(config, "profile", None):
        meta["profile"] = config.profile
    if legal_needed:
        meta["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if report.detections:
        meta["protection_detections"] = [d.to_dict() for d in report.detections]
    if tgt_lang is not None:
        meta["target_language"] = tgt_lang
    return handler, segments, meta


def extract_to(
    source: Path,
    out_segments: Path,
    fmt: str | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str | None = None,
    limits: ResourceLimits | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    config=None,
    encoding: str | None = None,
) -> tuple[list[Segment], dict]:
    _, segments, meta = extract_file(
        source,
        fmt,
        source_lang=source_lang,
        target_lang=target_lang,
        limits=limits,
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        config=config,
        encoding=encoding,
    )
    write_segments(out_segments, segments, meta)
    return segments, meta


def stream_extract_to(
    source: Path,
    out_segments: Path,
    fmt: str | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str | None = None,
    limits: ResourceLimits | None = None,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    collect: bool = True,
    config=None,
    encoding: str | None = None,
) -> tuple[list[Segment], dict]:
    """Stream extracted segments directly to ``out_segments`` with optional unit checkpoint/resume."""
    source = Path(source)
    out_segments = Path(out_segments)
    for candidate in (out_segments, meta_path_for(out_segments)):
        if candidate.exists():
            raise OverwriteRefusedError(f"refusing to overwrite existing file: {candidate}")

    src_lang = normalize_lang(source_lang, allow_auto=True)
    tgt_lang = normalize_lang(target_lang, allow_auto=False) if target_lang is not None else None
    effective_enc = encoding or (config.encoding if config is not None else None)
    handler, report = _prepare_handler_with_policy(
        source,
        fmt,
        limits=limits,
        command="extract",
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
        config=config,
    )
    digest = sha256_file(source)

    ckpt: ExtractCheckpoint | None = None
    saved_units: dict[str, dict] = {}
    if checkpoint_path is not None:
        ckpt = ExtractCheckpoint(checkpoint_path)
        if resume and Path(checkpoint_path).is_file():
            header, saved_units = ckpt.load(expected_sha256=digest, expected_format=handler.name)
            if header is None:
                ckpt.write_header(
                    source_sha256=digest,
                    fmt=handler.name,
                    source_lang=src_lang,
                    target_lang=tgt_lang,
                )
        else:
            if Path(checkpoint_path).exists() and not resume:
                raise OverwriteRefusedError(f"refusing to overwrite existing checkpoint: {checkpoint_path}")
            ckpt.write_header(
                source_sha256=digest,
                fmt=handler.name,
                source_lang=src_lang,
                target_lang=tgt_lang,
            )

    collected: list[Segment] = []
    legal_scanner = LegalContentScanner()

    def _gen():
        if resume and saved_units:
            for urec in saved_units.values():
                for d in urec.get("segments", []):
                    seg = Segment.from_dict(d)
                    legal_scanner.feed(seg.text)
                    if collect:
                        collected.append(seg)
                    yield seg

        cur_unit: str | None = None
        cur_unit_segs: list[Segment] = []
        raw_iter = (
            handler.extract_configured(source, encoding=effective_enc, config=config)
            if (effective_enc is not None or config is not None)
            else handler.iter_extract(source)
        )
        for idx, raw_seg in enumerate(raw_iter):
            ukey = _segment_unit_key(raw_seg, idx)
            if resume and ukey in saved_units:
                continue
            seg = _finalize_segment(
                raw_seg,
                src_lang=src_lang,
                tgt_lang=tgt_lang,
                limits=limits,
                config=config,
            )
            if ckpt is not None:
                if cur_unit is not None and ukey != cur_unit and cur_unit_segs:
                    ckpt.record_unit(cur_unit, cur_unit_segs)
                    cur_unit_segs = []
                cur_unit = ukey
                cur_unit_segs.append(seg)
            legal_scanner.feed(seg.text)
            if collect:
                collected.append(seg)
            yield seg

        if ckpt is not None and cur_unit is not None and cur_unit_segs:
            ckpt.record_unit(cur_unit, cur_unit_segs)

        if sha256_file(source) != digest:
            raise SafetyError(f"source changed during extraction: {source}")

    base_meta: dict = {
        "format": handler.name,
        "source_path": str(source.resolve()),
        "source_name": source.name,
        "source_size_bytes": source.stat().st_size,
        "source_sha256": digest,
        "source_language": src_lang,
    }
    if effective_enc:
        base_meta["encoding"] = effective_enc
    if config is not None and getattr(config, "config_path", None) is not None:
        base_meta["config_path"] = str(config.config_path)
    if config is not None and getattr(config, "profile", None):
        base_meta["profile"] = config.profile
    if tgt_lang is not None:
        base_meta["target_language"] = tgt_lang
    _, mp, full_meta = stream_write_segments(out_segments, _gen(), base_meta, limits=limits)
    legal_res = legal_scanner.result()
    legal_needed = bool(report.legal_notice_needed or legal_res.needed)
    full_meta["legal_notice_needed"] = legal_needed
    if legal_needed:
        full_meta["legal_notice"] = LEGAL_NOTICE_MESSAGE
    if report.detections:
        full_meta["protection_detections"] = [d.to_dict() for d in report.detections]
    if legal_needed or report.detections:
        import json

        mp.write_text(json.dumps(full_meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return collected, full_meta


@dataclass
class ApplyResult:
    output: Path | None
    written: bool
    translated: int = 0
    unchanged_source: int = 0
    skipped: int = 0
    propagated: int = 0
    kept_source_ids: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    report: RenderReport = field(default_factory=RenderReport)
    source_sha256: str = ""
    output_sha256: str = ""
    signature_neutralized: bool = False
    protection_report: ProtectionReport | None = None


def apply_translations(
    source: Path,
    segments_path: Path,
    translations: dict[str, str],
    out: Path,
    *,
    allow_partial: bool = False,
    options: ApplyOptions | None = None,
    dry_run: bool = False,
    tm: TranslationMemory | None = None,
    state_log: SegmentStateLog | None = None,
    allow_edit_restricted: bool = False,
    allow_signed: bool = False,
    limits: ResourceLimits | None = None,
) -> ApplyResult:
    options = options or ApplyOptions()
    source, out = Path(source), Path(out)
    segments = read_segments(segments_path)
    check_segment_count(len(segments), limits)
    meta = read_meta(segments_path)
    if meta.get("encoding") and not options.encoding:
        options = replace(options, encoding=str(meta["encoding"]))
    handler, prot_report = _prepare_handler_with_policy(
        source,
        meta.get("format"),
        limits=limits,
        command="apply",
        allow_edit_restricted=allow_edit_restricted,
        allow_signed=allow_signed,
    )
    before = sha256_file(source)
    if before != meta.get("source_sha256"):
        raise SafetyError(
            "source file differs from the one segments were extracted from (SHA-256 mismatch); "
            "re-run extract"
        )
    ensure_distinct_output(source, out)
    if out.suffix.lower() != source.suffix.lower():
        log.warning("output extension %s differs from source %s", out.suffix, source.suffix)

    sig_neutralized = bool(prot_report.has_kind("signed") and allow_signed)
    if sig_neutralized and not options.neutralize_signatures:
        options = replace(options, neutralize_signatures=True)

    result = ApplyResult(
        output=out,
        written=False,
        source_sha256=before,
        signature_neutralized=sig_neutralized,
        protection_report=prot_report,
    )
    by_text: dict[str, str] = {}
    for seg in segments:
        tr = translations.get(seg.id)
        if seg.status == "pending" and tr is not None and not check_tokens(seg.text, tr):
            by_text.setdefault(normalize_key(seg.text), tr)

    final: dict[str, str] = {}
    missing: list[str] = []
    for seg in segments:
        if seg.status == "skip":
            result.skipped += 1
            continue
        tr = translations.get(seg.id)
        if tr is None:
            tr = by_text.get(normalize_key(seg.text))
            if tr is not None:
                result.propagated += 1
        if tr is None:
            missing.append(seg.id)
            continue
        problems = check_tokens(seg.text, tr)
        if problems:
            result.problems.append(f"{seg.id}: " + "; ".join(problems))
            continue
        final[seg.id] = tr
        if tr == seg.text:
            result.unchanged_source += 1
        else:
            result.translated += 1

    if missing and not allow_partial:
        shown = ", ".join(missing[:20]) + (" ..." if len(missing) > 20 else "")
        raise ValidationError(f"{len(missing)} segment(s) have no translation: {shown} (use --allow-partial)")
    if result.problems and not allow_partial:
        raise ValidationError("token validation failed:\n  " + "\n  ".join(result.problems[:30]))
    bad_ids = [p.split(":", 1)[0] for p in result.problems]
    result.kept_source_ids = missing + bad_ids

    data, report = handler.render(source, segments, final, options)
    result.report = report
    if sha256_file(source) != before:
        raise SafetyError(f"source changed while rendering: {source}")
    if not dry_run:
        write_new_bytes(out, data)
        result.written = True
        from tlate.safety import sha256_bytes

        result.output_sha256 = sha256_bytes(data)
        if tm is not None:
            seg_by_id = {s.id: s for s in segments}
            tm.add_many([(seg_by_id[i].text, t) for i, t in final.items() if t != seg_by_id[i].text])
        if state_log is not None:
            missing_set = set(missing)
            problem_reasons = {p.split(":", 1)[0]: p.split(":", 1)[1].strip() for p in result.problems if ":" in p}
            report_flags_by_id: dict[str, list[str]] = {}
            for fl in report.flags:
                sid = fl.get("segment_id")
                if sid:
                    report_flags_by_id.setdefault(str(sid), []).append(str(fl.get("reason", "flagged")))
            entries: list[tuple[str, str, str | None]] = []
            for seg in segments:
                if seg.status == "skip":
                    entries.append((seg.id, "skip", seg.skip_reason))
                elif seg.id in problem_reasons:
                    entries.append((seg.id, "flagged", problem_reasons[seg.id]))
                elif seg.id in missing_set:
                    entries.append((seg.id, "pending", "missing_translation"))
                else:
                    seg_flags = list(seg.style.get("review_flags") or []) + report_flags_by_id.get(seg.id, [])
                    if seg_flags:
                        entries.append((seg.id, "flagged", ",".join(dict.fromkeys(seg_flags))))
                    else:
                        entries.append((seg.id, "done", None))
            state_log.record_many(entries)
    return result
