"""Admin-only endpoints for universal document ingestion, review, publishing, usage, and audit logs."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel

from app.config import Settings, UNIVERSAL_DOC_CATEGORIES, canonicalize_branch, canonicalize_section, get_settings
from app.models import PublishDocumentRequest, ReviewUpdateRequest
from app.security.auth import AuthenticatedUser, get_repo, require_admin
from app.services.ai_engine import GeminiServiceError, normalize_hhmm
from app.services.chat_service import clear_qa_cache
from app.services.classifier import classify_document_deterministically
from app.services.deterministic_records import (
    _read_tabular_sheets,
    build_deterministic_universal_records,
    estimate_cloud_ai_cost,
    extract_academic_calendar_deterministically,
    extract_exam_seating_deterministically,
)
from app.services.file_parser import (
    ChunkRecord,
    DocumentParseError,
    DocumentValidationError,
    prepare_document_for_extraction,
    validate_upload_file,
)
from app.services.universal_intelligence import (
    _build_record_rule_spec,
    analyze_title_vs_content,
    build_compact_ai_preview,
    build_recommended_template_bytes,
    extract_document_scope_and_entities,
    extract_universal_structured_payloads,
    generate_search_questions,
    normalize_category_slug,
)
from app.services.xlsx_timetable_adapter import extract_timetable_deterministically

router = APIRouter(prefix="/api/admin", tags=["admin"])

_VALID_CATEGORY_CODES = {c["code"] for c in UNIVERSAL_DOC_CATEGORIES} | {"auto"}


def _is_valid_category_slug(raw: str | None) -> bool:
    if not raw:
        return False
    slug = normalize_category_slug(raw)
    return slug in _VALID_CATEGORY_CODES or (2 <= len(slug) <= 50 and bool(re.fullmatch(r"[a-z0-9_]+", slug)))


def _maybe_auto_enrich_universal_document(
    *,
    ai_engine: Any,
    repo: Any,
    admin: AuthenticatedUser,
    filename: str,
    title: str,
    description: str | None,
    doc_category: str,
    requested_category: str,
    raw_text: str,
    tables: list[dict[str, Any]],
    base_records: list[dict[str, Any]],
    base_questions: list[dict[str, Any]],
    scope: dict[str, Any],
    has_private_srn_records: bool,
    mismatch_warning: str | None,
) -> dict[str, Any]:
    """Safely use Gemini Flash-Lite on non-PII unseen/general docs to generate dynamic topic slug, facts, and search questions."""
    protected_or_structured = {
        "timetable",
        "exam_seating",
        "academic_calendar",
        "proctor_directory",
        "faculty_info",
    }
    is_configured_fn = getattr(ai_engine, "is_configured", None)
    ai_ready = bool(is_configured_fn()) if callable(is_configured_fn) else False
    eligible = (
        doc_category not in protected_or_structured
        and ai_ready
        and (len((raw_text or "").strip()) >= 20 or bool(tables))
        and (
            doc_category == "unclassified"
            or (requested_category == "auto" and not has_private_srn_records)
        )
    )
    if not eligible:
        return {
            "effective_category": doc_category,
            "records": base_records,
            "search_questions": base_questions,
            "summary_text": None,
            "mismatch_warning": mismatch_warning,
            "warnings": [],
            "model_used": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "enriched": False,
        }

    preview = build_compact_ai_preview(
        title=title,
        description=description,
        tables=tables,
        raw_text=raw_text,
        header_only_pii_safe=has_private_srn_records,
    )
    try:
        res = ai_engine.classify_and_structure_document(
            filename=filename,
            title=title,
            text_preview=preview,
            hint_category=None if doc_category == "unclassified" else doc_category,
            description=description,
            compact=True,
        )
        analyzed = res.data
        ai_slug = normalize_category_slug(analyzed.detected_category)
        # Allow Gemini to refine 'unclassified' or generic notice/circular/rules into specific dynamic topics (e.g., bus_schedule, hostel_rules)
        eff_cat = doc_category
        if doc_category == "unclassified" and ai_slug != "unclassified":
            eff_cat = ai_slug
        elif (
            requested_category == "auto"
            and doc_category in ("university_notice", "circular", "rules")
            and ai_slug not in ("unclassified", doc_category)
        ):
            eff_cat = ai_slug

        eff_mismatch = mismatch_warning
        if not analyzed.title_matches_content and analyzed.mismatch_reason and not eff_mismatch:
            eff_mismatch = f"AI verification check: {analyzed.mismatch_reason}"

        # Preserve exact deterministic table rows (0 hallucination); enrich prose docs lacking structured table rows
        has_real_table_rows = any(
            isinstance(r.get("details"), dict)
            and any(k not in ("extraction_method", "entities") for k in r["details"].keys())
            for r in base_records
        )
        ai_recs: list[dict[str, Any]] = []
        for r in analyzed.records:
            d = r.model_dump()
            kv_list = d.pop("details_kv", []) or []
            d.setdefault("details", {item["key"]: item["value"] for item in kv_list if item.get("key")})
            d.setdefault("branch", scope.get("department"))
            d.setdefault("semester", scope.get("semester"))
            d.setdefault("section", scope.get("section"))
            ai_recs.append(d)

        merged_records = (
            base_records
            if (has_private_srn_records or has_real_table_rows)
            else (ai_recs or base_records)
        )

        # Merge deduplicated AI-generated student search questions with deterministic fact-based questions + Rule Cards
        merged_questions = list(base_questions)
        seen_q = {str(q.get("question_text") or "").strip().lower() for q in merged_questions}
        rec_token_index: list[tuple[str, set[str]]] = []
        rec_rules_by_id: dict[str, dict[str, Any]] = {}
        for rec in merged_records:
            rid = str(rec.get("id") or "")
            if not rid:
                continue
            rec_rules_by_id[rid] = _build_record_rule_spec(rec, title)
            det_str = json.dumps(rec.get("details") or {}, default=str) if isinstance(rec.get("details"), dict) else ""
            r_toks = set(re.findall(r"[a-z0-9]{3,}", f"{rec.get('title') or ''} {rec.get('summary_text') or ''} {det_str}".lower()))
            if r_toks:
                rec_token_index.append((rid, r_toks))

        for q_text in getattr(analyzed, "generated_search_questions", []) or []:
            clean_q = " ".join(str(q_text or "").split()).strip()
            if len(clean_q) < 6 or clean_q.lower() in seen_q:
                continue
            seen_q.add(clean_q.lower())
            q_toks = {t for t in re.findall(r"[a-z0-9]{3,}", clean_q.lower()) if t not in {"what", "when", "where", "which", "how", "the", "for", "and"}}
            best_rid: str | None = None
            best_ov = 0
            for rid, r_toks in rec_token_index:
                ov = len(q_toks & r_toks)
                if ov > best_ov:
                    best_ov = ov
                    best_rid = rid
            matched_rid = best_rid if best_ov >= 1 else None
            merged_questions.append({
                "question_text": clean_q[:300],
                "keywords_text": f"{title} {eff_cat.replace('_', ' ')} {clean_q}"[:450],
                "doc_category": eff_cat,
                "branch": scope.get("department"),
                "semester": scope.get("semester"),
                "section": scope.get("section"),
                "answer_hint_type": "ai_generated_search",
                "target_record_id": matched_rid,
                "rule_spec": rec_rules_by_id.get(matched_rid, {}) if matched_rid else {},
            })

        repo.log_ai_usage(
            user_id=admin.user_id,
            feature="auto_enrich_universal",
            model=res.model_used,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            estimated_cost_usd=res.estimated_cost_usd,
            latency_ms=res.latency_ms,
        )
        return {
            "effective_category": eff_cat,
            "records": merged_records,
            "search_questions": merged_questions,
            "summary_text": (analyzed.subject_and_purpose or "").strip() or None,
            "mismatch_warning": eff_mismatch,
            "warnings": list(analyzed.warnings or []),
            "model_used": res.model_used,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "estimated_cost_usd": res.estimated_cost_usd,
            "enriched": True,
        }
    except Exception:
        return {
            "effective_category": doc_category,
            "records": base_records,
            "search_questions": base_questions,
            "summary_text": None,
            "mismatch_warning": mismatch_warning,
            "warnings": ["Auto Gemini enrichment skipped cleanly (unavailable/quota); saved generic deterministic records & search cues."],
            "model_used": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "enriched": False,
        }


class SrnRuleUpdate(BaseModel):
    """Admin payload to update configurable SRN regex rule."""

    pattern: str


def _chunks_to_dicts(chunks: list[ChunkRecord]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(c) for c in chunks]


def _extract_tables_for_cloud(
    file_type: str,
    raw_bytes: bytes,
    text_rep: str,
    stored_tables: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Collect structured grid rows from stored tables, Excel/CSV workbooks, or Markdown tables."""
    if stored_tables:
        return list(stored_tables)
    tables: list[dict[str, Any]] = []
    if file_type in ("xlsx", "xls", "csv"):
        for sheet_name, rows in _read_tabular_sheets(file_type, raw_bytes):
            if rows:
                tables.append({"source_sheet": sheet_name, "source_page": None, "start_row": 0, "rows": rows})
        return tables
    # Parse Markdown pipe tables emitted by python-docx / python-pptx parsers
    cur_rows: list[list[str]] = []
    for line in (text_rep or "").splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and all(re.fullmatch(r"-+", c or "-") for c in cells):
                continue
            if any(cells):
                cur_rows.append(cells)
        else:
            if len(cur_rows) >= 2 or (len(cur_rows) == 1 and len(cur_rows[0]) == 2):
                tables.append({"source_sheet": "Table", "source_page": None, "start_row": 0, "rows": cur_rows})
            cur_rows = []
    if len(cur_rows) >= 2 or (len(cur_rows) == 1 and len(cur_rows[0]) == 2):
        tables.append({"source_sheet": "Table", "source_page": None, "start_row": 0, "rows": cur_rows})
    return tables


def _pending_cloud_ai_response(
    repo: Any,
    settings: Settings,
    doc_id: str,
    version_id: str,
    effective_category: str,
    cls_confidence: str,
    parsed: Any,
    raw_bytes: bytes,
    chunk_dicts: list[dict[str, Any]],
    reason_msg: str,
    model_name: str,
) -> dict[str, Any]:
    """Store deterministic raw extract & wait for explicit Admin consent before calling Cloud Gemini."""
    page_or_sheet_count = parsed.sheet_count or parsed.slide_count or parsed.page_count or 1
    extracted_chars = len(parsed.text_representation or "")
    unreadable = [{"location": "Document", "reason": reason_msg}] if parsed.needs_ocr else []
    cost_info = estimate_cloud_ai_cost(
        model_name=model_name,
        text_len=extracted_chars,
        raw_bytes_len=len(raw_bytes),
        needs_ocr=bool(parsed.needs_ocr),
    )
    summary_text = f"Awaiting explicit Admin Gemini consent (~{cost_info['estimated_input_tokens']} input tokens, est. ${cost_info['estimated_cost_usd']:.5f})."
    repo.save_local_ingest_extraction(
        doc_id=doc_id,
        version_id=version_id,
        doc_category=effective_category,
        classification_confidence=cls_confidence,
        summary_text=summary_text,
        processing_source="cloud_pending_ai",
        page_or_sheet_count=page_or_sheet_count,
        extracted_chars=extracted_chars,
        ocr_chars=0,
        ocr_confidence_avg=None,
        unreadable_sections=unreadable,
        extracted_tables=[],
        raw_extracted_text=parsed.text_representation or "",
        processing_duration_ms=0,
        warnings=[reason_msg],
        timetable_entries=[],
        exam_seating_entries=[],
        academic_calendar_entries=[],
        universal_records=[],
        chunks=chunk_dicts,
    )
    repo.set_document_status(doc_id, "awaiting_cloud_ai", reason_msg)
    return {
        "entry_count": 0,
        "chunk_count": len(chunk_dicts),
        "flagged_count": 0,
        "detected_category": effective_category,
        "extraction_mode": "awaiting_cloud_ai",
        "model_used": "none",
        "warnings": [reason_msg],
        "gemini_recommendation": {
            "recommended": True,
            "reason": reason_msg,
            **cost_info,
        },
    }


def _run_extraction(
    repo: Any,
    ai_engine: Any,
    settings: Settings,
    admin: AuthenticatedUser,
    doc_id: str,
    version_id: str,
    requested_category: str,
    title: str,
    filename: str,
    parsed: Any,
    raw_bytes: bytes,
    branch_hint: str | None,
    semester_hint: int | None,
    section_hint: str | None,
    exam_name_hint: str | None,
    allow_gemini_fallback: bool = False,
    stored_tables: list[dict[str, Any]] | None = None,
    description: str | None = None,
    academic_year_hint: str | None = None,
) -> dict[str, Any]:
    """Run deterministic-first pipeline; NEVER invoke Gemini silently unless allow_gemini_fallback=True."""
    total_in_tok = 0
    total_out_tok = 0
    total_cost = 0.0
    used_models: list[str] = []

    try:
        # 1. Extracting (+ Cloud Vision OCR ONLY if Admin explicitly consented)
        repo.set_document_status(doc_id, "extracting", None)
        if parsed.needs_ocr:
            if not allow_gemini_fallback:
                init_cat = "unclassified" if requested_category == "auto" else requested_category
                return _pending_cloud_ai_response(
                    repo=repo,
                    settings=settings,
                    doc_id=doc_id,
                    version_id=version_id,
                    effective_category=init_cat,
                    cls_confidence="low",
                    parsed=parsed,
                    raw_bytes=raw_bytes,
                    chunk_dicts=_chunks_to_dicts(parsed.chunks),
                    reason_msg="Scanned PDF or image requires OCR. Process locally on MacBook M1 (₹0) or click 'Run Cloud Gemini Fallback' to authorize cloud Vision OCR.",
                    model_name=settings.gemini_extraction_model,
                )
            ocr_bytes = parsed.raw_media_bytes or parsed.raw_pdf_bytes or raw_bytes
            ocr_res = ai_engine.ocr_image_or_pdf(ocr_bytes, parsed.mime_type, filename)
            total_in_tok += ocr_res.input_tokens
            total_out_tok += ocr_res.output_tokens
            total_cost += ocr_res.estimated_cost_usd
            used_models.append(ocr_res.model_used)
            parsed.text_representation = ocr_res.data
            if ocr_res.data:
                parsed.chunks = [
                    ChunkRecord(chunk_index=0, chunk_text=ocr_res.data, heading="OCR Transcript", source_page=1)
                ]
            repo.log_ai_usage(
                user_id=admin.user_id,
                feature=f"ocr_{parsed.file_type}",
                model=ocr_res.model_used,
                input_tokens=ocr_res.input_tokens,
                output_tokens=ocr_res.output_tokens,
                estimated_cost_usd=ocr_res.estimated_cost_usd,
                latency_ms=ocr_res.latency_ms,
            )

        # 2. Dual Title-vs-Content Understanding (Title treated strictly as hint; flag disagreements)
        repo.set_document_status(doc_id, "classifying", None)
        dual = analyze_title_vs_content(
            filename=filename,
            title=title,
            description=description,
            content_text=parsed.text_representation,
            requested_category=requested_category,
        )
        decision = classify_document_deterministically(
            filename=filename,
            title=title,
            text_sample=parsed.text_representation,
            requested_category=requested_category,
        )
        effective_category = dual["effective_category"] if dual["effective_category"] != "unclassified" else decision.category
        cls_confidence = dual["classification_confidence"] if dual["effective_category"] != "unclassified" else decision.confidence
        mismatch_warning: str | None = dual.get("mismatch_warning")
        precomputed_universal_ai = None

        if requested_category == "auto" and effective_category == "unclassified" and decision.needs_ai_classification:
            # Pause only if file lacks readable text (needs OCR/explicit fallback); readable unseen docs proceed to generic + C1 Auto-Enrich
            if len((parsed.text_representation or "").strip()) < 20:
                if not allow_gemini_fallback:
                    repo.update_document_classification(doc_id, "unclassified", "low")
                    return _pending_cloud_ai_response(
                        repo=repo,
                        settings=settings,
                        doc_id=doc_id,
                        version_id=version_id,
                        effective_category="unclassified",
                        cls_confidence="low",
                        parsed=parsed,
                        raw_bytes=raw_bytes,
                        chunk_dicts=_chunks_to_dicts(parsed.chunks),
                        reason_msg="Category could not be confidently identified without readable text. Process on MacBook M1 or click 'Run Cloud Gemini Fallback'.",
                        model_name=settings.gemini_extraction_model,
                    )
                repo.set_document_status(doc_id, "analysing", None)
                precomputed_universal_ai = ai_engine.classify_and_structure_document(
                    filename=filename,
                    title=title,
                    text_preview=parsed.text_representation,
                    hint_category=None,
                )
                effective_category = normalize_category_slug(precomputed_universal_ai.data.detected_category)
                cls_confidence = "medium"
                total_in_tok += precomputed_universal_ai.input_tokens
                total_out_tok += precomputed_universal_ai.output_tokens
                total_cost += precomputed_universal_ai.estimated_cost_usd
                used_models.append(precomputed_universal_ai.model_used)

        repo.update_document_classification(doc_id, effective_category, cls_confidence)

        # 3. Scope, Entities & Intermediate Structured Conversion
        repo.set_document_status(doc_id, "structuring", None)
        chunk_dicts = _chunks_to_dicts(parsed.chunks)
        cloud_tables = _extract_tables_for_cloud(parsed.file_type, raw_bytes, parsed.text_representation, stored_tables=stored_tables)
        scope = extract_document_scope_and_entities(
            title=title,
            description=description,
            raw_text=parsed.text_representation or "",
            tables=cloud_tables,
            chunks=chunk_dicts,
            canonicalize_branch_fn=canonicalize_branch,
            canonicalize_section_fn=canonicalize_section,
            branch_hint=branch_hint,
            semester_hint=semester_hint,
            section_hint=section_hint,
        )
        if academic_year_hint and not scope.get("academic_year"):
            scope["academic_year"] = academic_year_hint
        eff_branch = scope.get("department") or branch_hint
        eff_sem = scope.get("semester") or semester_hint
        eff_sec = scope.get("section") or section_hint

        if effective_category == "timetable":
            det = extract_timetable_deterministically(
                file_type=parsed.file_type,
                data=raw_bytes,
                branch_hint=eff_branch,
                semester_hint=eff_sem,
                section_hint=eff_sec,
            )
            if det.handled and det.entries:
                all_tt_warnings = list(det.warnings)
                if mismatch_warning and mismatch_warning not in all_tt_warnings:
                    all_tt_warnings.append(mismatch_warning)
                sq = generate_search_questions(
                    doc_category="timetable",
                    title=title,
                    scope=scope,
                    timetable_entries=det.entries,
                )
                repo.set_document_status(doc_id, "validating_records", None)
                summary = repo.save_timetable_extraction(
                    doc_id=doc_id,
                    version_id=version_id,
                    model_used=used_models[-1] if used_models else "deterministic_openpyxl",
                    input_tokens=total_in_tok,
                    output_tokens=total_out_tok,
                    estimated_cost_usd=total_cost,
                    warnings=all_tt_warnings,
                    entries=det.entries,
                    fallback_semester=eff_sem or 1,
                    chunks=chunk_dicts,
                    summary_text=(
                        f"Deterministically extracted {len(det.entries)} slots across "
                        f"{len(det.sections_detected)} section(s) from {det.sheets_inspected} worksheet(s)."
                    ),
                    search_questions=sq,
                    mismatch_warning=mismatch_warning,
                    structured_payload=scope,
                    department=eff_branch,
                    semester=eff_sem,
                    section=eff_sec,
                    academic_year=scope.get("academic_year"),
                    effective_date=scope.get("effective_date"),
                )
                return {
                    **summary,
                    "detected_category": effective_category,
                    "extraction_mode": "deterministic",
                    "sheets_inspected": det.sheets_inspected,
                    "sections_detected": det.sections_detected,
                    "model_used": "deterministic_openpyxl",
                    "warnings": all_tt_warnings,
                }

            if not allow_gemini_fallback:
                return _pending_cloud_ai_response(
                    repo=repo,
                    settings=settings,
                    doc_id=doc_id,
                    version_id=version_id,
                    effective_category=effective_category,
                    cls_confidence=cls_confidence,
                    parsed=parsed,
                    raw_bytes=raw_bytes,
                    chunk_dicts=chunk_dicts,
                    reason_msg="Timetable layout could not be deterministically parsed on cloud. Process locally on MacBook M1 or click 'Run Cloud Gemini Fallback'.",
                    model_name=settings.gemini_extraction_model,
                )

            ai_res = ai_engine.extract_timetable(
                parsed=parsed,
                branch_hint=branch_hint,
                semester_hint=semester_hint,
                section_hint=section_hint,
            )
            extracted = ai_res.data
            entries = []
            for item in extracted.entries:
                d = item.model_dump()
                st = normalize_hhmm(d.get("start_time"))
                et = normalize_hhmm(d.get("end_time"))
                if not st or not et:
                    d["start_time"] = st or "09:00"
                    d["end_time"] = et or "10:00"
                    d["needs_review"] = True
                    d["review_note"] = (d.get("review_note") or "") + " Check unparsed time slot."
                else:
                    d["start_time"] = st
                    d["end_time"] = et
                entries.append(d)
            repo.set_document_status(doc_id, "validating_records", None)
            tt_scope = {**scope}
            if entries:
                uniq_b = sorted({canonicalize_branch(e.get("branch")) for e in entries if e.get("branch")})
                uniq_s = sorted({canonicalize_section(e.get("section"), branch=canonicalize_branch(e.get("branch"))) for e in entries if e.get("section")})
                uniq_sem = sorted({int(e["semester"]) for e in entries if e.get("semester")})
                if not tt_scope.get("department") and len(uniq_b) == 1:
                    tt_scope["department"] = uniq_b[0]
                if not tt_scope.get("section") and len(uniq_s) == 1:
                    tt_scope["section"] = uniq_s[0]
                if not tt_scope.get("semester") and len(uniq_sem) == 1:
                    tt_scope["semester"] = uniq_sem[0]
            if not tt_scope.get("department") and getattr(extracted, "document_branch_hint", None):
                tt_scope["department"] = canonicalize_branch(extracted.document_branch_hint)
            if not tt_scope.get("semester") and (getattr(extracted, "document_semester_hint", None) or semester_hint):
                tt_scope["semester"] = getattr(extracted, "document_semester_hint", None) or semester_hint
            if not tt_scope.get("section") and getattr(extracted, "document_section_hint", None):
                tt_scope["section"] = canonicalize_section(extracted.document_section_hint, branch=tt_scope.get("department"))
            sq_ai = generate_search_questions(
                doc_category="timetable",
                title=title,
                scope=tt_scope,
                timetable_entries=entries,
            )
            summary = repo.save_timetable_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=ai_res.model_used,
                input_tokens=total_in_tok + ai_res.input_tokens,
                output_tokens=total_out_tok + ai_res.output_tokens,
                estimated_cost_usd=total_cost + ai_res.estimated_cost_usd,
                warnings=extracted.warnings,
                entries=entries,
                fallback_semester=tt_scope.get("semester") or semester_hint or 1,
                chunks=chunk_dicts,
                summary_text=f"Extracted {len(entries)} timetable slot(s) via {ai_res.model_used} · {len(sq_ai)} search & Rule Card(s) generated.",
                search_questions=sq_ai,
                mismatch_warning=mismatch_warning,
                structured_payload=tt_scope,
                department=tt_scope.get("department"),
                semester=tt_scope.get("semester"),
                section=tt_scope.get("section"),
                academic_year=tt_scope.get("academic_year"),
                effective_date=tt_scope.get("effective_date"),
            )
            repo.log_ai_usage(
                user_id=admin.user_id,
                feature="extract_timetable",
                model=ai_res.model_used,
                input_tokens=ai_res.input_tokens,
                output_tokens=ai_res.output_tokens,
                estimated_cost_usd=ai_res.estimated_cost_usd,
                latency_ms=ai_res.latency_ms,
            )
            return {
                **summary,
                "detected_category": effective_category,
                "extraction_mode": "gemini_fallback",
                "model_used": ai_res.model_used,
                "warnings": extracted.warnings,
            }

        if effective_category == "exam_seating":
            seating_warnings: list[str] = []
            det_ex = extract_exam_seating_deterministically(
                file_type=parsed.file_type,
                data=raw_bytes,
                text=parsed.text_representation,
                srn_regex=repo.get_srn_regex(settings.srn_regex),
                exam_name_hint=exam_name_hint,
                stored_tables=stored_tables,
                warnings_out=seating_warnings,
            )
            if det_ex:
                if mismatch_warning and mismatch_warning not in seating_warnings:
                    seating_warnings.append(mismatch_warning)
                sq = generate_search_questions(
                    doc_category="exam_seating",
                    title=title,
                    scope=scope,
                    exam_seating_entries=det_ex,
                )
                repo.set_document_status(doc_id, "validating_records", None)
                summary = repo.save_exam_seating_extraction(
                    doc_id=doc_id,
                    version_id=version_id,
                    model_used=used_models[-1] if used_models else "deterministic_table",
                    input_tokens=total_in_tok,
                    output_tokens=total_out_tok,
                    estimated_cost_usd=total_cost,
                    warnings=seating_warnings,
                    entries=det_ex,
                    chunks=chunk_dicts,
                    summary_text=f"Deterministically extracted {len(det_ex)} SRN seating assignment(s) with 0 AI tokens.",
                    search_questions=sq,
                    mismatch_warning=mismatch_warning,
                    structured_payload=scope,
                    department=eff_branch,
                    semester=eff_sem,
                    section=eff_sec,
                    academic_year=scope.get("academic_year"),
                    effective_date=scope.get("effective_date"),
                )
                return {
                    **summary,
                    "detected_category": effective_category,
                    "extraction_mode": "deterministic",
                    "model_used": used_models[-1] if used_models else "deterministic_table",
                    "warnings": seating_warnings,
                }

            if not allow_gemini_fallback:
                return _pending_cloud_ai_response(
                    repo=repo,
                    settings=settings,
                    doc_id=doc_id,
                    version_id=version_id,
                    effective_category=effective_category,
                    cls_confidence=cls_confidence,
                    parsed=parsed,
                    raw_bytes=raw_bytes,
                    chunk_dicts=chunk_dicts,
                    reason_msg="No explicit SRN seat rows matched deterministically. Process locally on MacBook M1 or click 'Run Cloud Gemini Fallback'.",
                    model_name=settings.gemini_extraction_model,
                )

            # Prefer compact ~300-token TableLayoutMap Gemini inference when tables exist (0 row hallucination).
            layout_tables = list(stored_tables or [])
            if not layout_tables and parsed.file_type in ("xlsx", "xls", "csv"):
                from app.services.deterministic_records import _read_tabular_sheets
                for s_name, s_rows in _read_tabular_sheets(parsed.file_type, raw_bytes):
                    if s_rows:
                        layout_tables.append({"source_sheet": s_name, "source_page": None, "start_row": 0, "rows": s_rows})

            if layout_tables:
                sample_rows = (layout_tables[0].get("rows") or [])[:12]
                layout_ai = ai_engine.infer_exam_seating_layout(
                    banner_text=(parsed.text_representation or "")[:1500],
                    sample_rows=sample_rows,
                )
                total_in_tok += layout_ai.input_tokens
                total_out_tok += layout_ai.output_tokens
                total_cost += layout_ai.estimated_cost_usd
                used_models.append(layout_ai.model_used)
                repo.log_ai_usage(
                    user_id=admin.user_id,
                    feature="infer_exam_seating_layout",
                    model=layout_ai.model_used,
                    input_tokens=layout_ai.input_tokens,
                    output_tokens=layout_ai.output_tokens,
                    estimated_cost_usd=layout_ai.estimated_cost_usd,
                    latency_ms=layout_ai.latency_ms,
                )
                mapped_warnings: list[str] = []
                mapped_ex = extract_exam_seating_deterministically(
                    file_type=parsed.file_type,
                    data=raw_bytes,
                    text=parsed.text_representation,
                    srn_regex=repo.get_srn_regex(settings.srn_regex),
                    exam_name_hint=exam_name_hint,
                    stored_tables=stored_tables,
                    warnings_out=mapped_warnings,
                    custom_layout_map=layout_ai.data,
                )
                if mapped_ex:
                    sq_map = generate_search_questions(
                        doc_category="exam_seating",
                        title=title,
                        scope=scope,
                        exam_seating_entries=mapped_ex,
                    )
                    repo.set_document_status(doc_id, "validating_records", None)
                    summary = repo.save_exam_seating_extraction(
                        doc_id=doc_id,
                        version_id=version_id,
                        model_used=layout_ai.model_used,
                        input_tokens=total_in_tok,
                        output_tokens=total_out_tok,
                        estimated_cost_usd=total_cost,
                        warnings=mapped_warnings,
                        entries=mapped_ex,
                        chunks=chunk_dicts,
                        summary_text=f"Mapped layout via {layout_ai.model_used} and extracted {len(mapped_ex)} seating record(s) · {len(sq_map)} Rule Card(s).",
                        search_questions=sq_map,
                        mismatch_warning=mismatch_warning,
                        structured_payload=scope,
                        department=eff_branch,
                        semester=eff_sem,
                        section=eff_sec,
                        academic_year=scope.get("academic_year"),
                        effective_date=scope.get("effective_date"),
                    )
                    return {
                        **summary,
                        "detected_category": effective_category,
                        "extraction_mode": "gemini_layout_map",
                        "model_used": layout_ai.model_used,
                        "warnings": mapped_warnings,
                    }

            ai_res = ai_engine.extract_exam_seating(parsed=parsed, exam_name_hint=exam_name_hint)
            extracted = ai_res.data
            entries = []
            for item in extracted.entries:
                d = item.model_dump()
                d["start_time"] = normalize_hhmm(d.get("start_time"))
                d["end_time"] = normalize_hhmm(d.get("end_time"))
                entries.append(d)
            sq_es = generate_search_questions(
                doc_category="exam_seating",
                title=title,
                scope=scope,
                exam_seating_entries=entries,
            )
            repo.set_document_status(doc_id, "validating_records", None)
            summary = repo.save_exam_seating_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=ai_res.model_used,
                input_tokens=total_in_tok + ai_res.input_tokens,
                output_tokens=total_out_tok + ai_res.output_tokens,
                estimated_cost_usd=total_cost + ai_res.estimated_cost_usd,
                warnings=extracted.warnings,
                entries=entries,
                chunks=chunk_dicts,
                summary_text=f"Extracted {len(entries)} seating record(s) via {ai_res.model_used} · {len(sq_es)} Rule Card(s).",
                search_questions=sq_es,
                mismatch_warning=mismatch_warning,
                structured_payload=scope,
                department=eff_branch,
                semester=eff_sem,
                section=eff_sec,
                academic_year=scope.get("academic_year"),
                effective_date=scope.get("effective_date"),
            )
            repo.log_ai_usage(
                user_id=admin.user_id,
                feature="extract_exam_seating",
                model=ai_res.model_used,
                input_tokens=ai_res.input_tokens,
                output_tokens=ai_res.output_tokens,
                estimated_cost_usd=ai_res.estimated_cost_usd,
                latency_ms=ai_res.latency_ms,
            )
            return {
                **summary,
                "detected_category": effective_category,
                "extraction_mode": "gemini_fallback",
                "model_used": ai_res.model_used,
                "warnings": extracted.warnings,
            }

        if effective_category == "academic_calendar" and not allow_gemini_fallback and precomputed_universal_ai is None:
            cal_entries = extract_academic_calendar_deterministically(chunk_dicts)
            ext_payload = extract_universal_structured_payloads(
                doc_category=effective_category,
                title=title,
                filename=filename,
                tables=cloud_tables,
                chunks=chunk_dicts,
                raw_text=parsed.text_representation or "",
                scope=scope,
                canonicalize_branch_fn=canonicalize_branch,
                canonicalize_section_fn=canonicalize_section,
            )
            cal_warnings = [mismatch_warning] if mismatch_warning else []
            sq = generate_search_questions(
                doc_category=effective_category,
                title=title,
                scope=scope,
                calendar_entries=cal_entries,
                universal_records=ext_payload["universal_records"],
            )
            summary = repo.save_local_ingest_extraction(
                doc_id=doc_id,
                version_id=version_id,
                doc_category=effective_category,
                classification_confidence=cls_confidence,
                summary_text=f"Deterministically extracted {len(cal_entries)} academic calendar event(s) with 0 AI tokens.",
                processing_source="cloud_deterministic",
                page_or_sheet_count=parsed.sheet_count or parsed.slide_count or parsed.page_count or 1,
                extracted_chars=len(parsed.text_representation or ""),
                ocr_chars=0,
                ocr_confidence_avg=None,
                unreadable_sections=[],
                extracted_tables=cloud_tables[:25],
                raw_extracted_text=parsed.text_representation or "",
                processing_duration_ms=0,
                warnings=cal_warnings,
                timetable_entries=[],
                exam_seating_entries=[],
                academic_calendar_entries=cal_entries,
                universal_records=ext_payload["universal_records"],
                chunks=chunk_dicts,
                search_questions=sq,
                mismatch_warning=mismatch_warning,
                structured_payload=scope,
                department=eff_branch,
                semester=eff_sem,
                section=eff_sec,
                academic_year=scope.get("academic_year"),
                effective_date=scope.get("effective_date"),
            )
            cost_info = estimate_cloud_ai_cost(
                settings.gemini_extraction_model,
                len(parsed.text_representation or ""),
                len(raw_bytes),
                False,
            )
            return {
                **summary,
                "detected_category": effective_category,
                "extraction_mode": "deterministic",
                "model_used": "deterministic_cloud_parser",
                "warnings": cal_warnings,
                "gemini_recommendation": {
                    "recommended": False,
                    "reason": "Extracted locally in cloud parser without Gemini tokens. Optional Cloud Gemini Fallback remains available if needed.",
                    **cost_info,
                },
            }

        # General & Specialized Universal Documents (proctor_directory, faculty_info, exam_document, fee_rules, notices, syllabi, private SRN sheets)
        if not allow_gemini_fallback and precomputed_universal_ai is None:
            ext_payload = extract_universal_structured_payloads(
                doc_category=effective_category,
                title=title,
                filename=filename,
                tables=cloud_tables,
                chunks=chunk_dicts,
                raw_text=parsed.text_representation or "",
                scope=scope,
                canonicalize_branch_fn=canonicalize_branch,
                canonicalize_section_fn=canonicalize_section,
            )
            u_recs = ext_payload["universal_records"]
            stu_recs = ext_payload["student_records"]
            safe_chunks = ext_payload["safe_chunks"] if ext_payload["contains_private_srn_table"] else chunk_dicts
            univ_warnings: list[str] = []
            if mismatch_warning:
                univ_warnings.append(mismatch_warning)
            if ext_payload["contains_private_srn_table"] and stu_recs:
                univ_warnings.append(
                    f"Detected {len(stu_recs)} private per-SRN row(s); locked to individual student SRNs and hidden from shared public search."
                )
            sq = generate_search_questions(
                doc_category=effective_category,
                title=title,
                scope=scope,
                universal_records=u_recs,
                student_records=stu_recs,
            )
            enrich = _maybe_auto_enrich_universal_document(
                ai_engine=ai_engine,
                repo=repo,
                admin=admin,
                filename=filename,
                title=title,
                description=description,
                doc_category=effective_category,
                requested_category=requested_category,
                raw_text=parsed.text_representation or "",
                tables=cloud_tables,
                base_records=u_recs,
                base_questions=sq,
                scope=scope,
                has_private_srn_records=bool(ext_payload["contains_private_srn_table"] and stu_recs),
                mismatch_warning=mismatch_warning,
            )
            effective_category = enrich["effective_category"]
            u_recs = enrich["records"]
            sq = enrich["search_questions"]
            mismatch_warning = enrich["mismatch_warning"]
            if enrich["mismatch_warning"] and enrich["mismatch_warning"] not in univ_warnings:
                univ_warnings.append(enrich["mismatch_warning"])
            for ew in enrich["warnings"]:
                if ew and ew not in univ_warnings:
                    univ_warnings.append(ew)
            final_model = enrich["model_used"] or "deterministic_cloud_parser"
            final_summary = (
                enrich["summary_text"]
                or f"Extracted {len(u_recs)} structured record(s) and {len(stu_recs)} SRN-locked record(s) with generic + C1 engine."
            )
            repo.set_document_status(doc_id, "validating_records", None)
            summary = repo.save_universal_extraction(
                doc_id=doc_id,
                version_id=version_id,
                doc_category=effective_category,
                classification_confidence="high" if enrich["enriched"] else cls_confidence,
                summary_text=final_summary,
                model_used=final_model,
                input_tokens=total_in_tok + enrich["input_tokens"],
                output_tokens=total_out_tok + enrich["output_tokens"],
                estimated_cost_usd=total_cost + enrich["estimated_cost_usd"],
                warnings=univ_warnings,
                records=u_recs,
                chunks=safe_chunks,
                student_records=stu_recs,
                search_questions=sq,
                mismatch_warning=mismatch_warning,
                structured_payload=scope,
                department=eff_branch,
                semester=eff_sem,
                section=eff_sec,
                academic_year=scope.get("academic_year"),
                effective_date=scope.get("effective_date"),
            )
            cost_info = estimate_cloud_ai_cost(
                settings.gemini_extraction_model,
                len(parsed.text_representation or ""),
                len(raw_bytes),
                False,
            )
            return {
                **summary,
                "detected_category": effective_category,
                "extraction_mode": "hybrid_c1_auto_enrich" if enrich["enriched"] else "deterministic",
                "model_used": final_model,
                "warnings": univ_warnings,
                "gemini_recommendation": {
                    "recommended": False,
                    "reason": (
                        "Auto-enriched unseen public document via Gemini Flash-Lite (non-PII excerpt only)."
                        if enrich["enriched"]
                        else "Readable document extracted deterministically (0 AI tokens)."
                    ),
                    **cost_info,
                },
            }

        analysis_res = precomputed_universal_ai
        if analysis_res is None:
            repo.set_document_status(doc_id, "analysing", None)
            analysis_res = ai_engine.classify_and_structure_document(
                filename=filename,
                title=title,
                text_preview=parsed.text_representation,
                hint_category=effective_category,
            )
        analyzed = analysis_res.data
        records = []
        for r in analyzed.records:
            d = r.model_dump()
            kv_list = d.pop("details_kv", []) or []
            d.setdefault("details", {item["key"]: item["value"] for item in kv_list if item.get("key")})
            records.append(d)
        repo.log_ai_usage(
            user_id=admin.user_id,
            feature=f"extract_{effective_category}",
            model=analysis_res.model_used,
            input_tokens=analysis_res.input_tokens,
            output_tokens=analysis_res.output_tokens,
            estimated_cost_usd=analysis_res.estimated_cost_usd,
            latency_ms=analysis_res.latency_ms,
        )
        sq_ai = generate_search_questions(
            doc_category=effective_category,
            title=title,
            scope=scope,
            universal_records=records,
        )
        repo.set_document_status(doc_id, "validating_records", None)
        summary = repo.save_universal_extraction(
            doc_id=doc_id,
            version_id=version_id,
            doc_category=effective_category,
            classification_confidence=cls_confidence,
            summary_text=analyzed.subject_and_purpose,
            model_used=analysis_res.model_used,
            input_tokens=total_in_tok + analysis_res.input_tokens,
            output_tokens=total_out_tok + analysis_res.output_tokens,
            estimated_cost_usd=total_cost + analysis_res.estimated_cost_usd,
            warnings=analyzed.warnings + ([mismatch_warning] if mismatch_warning else []),
            records=records,
            chunks=chunk_dicts,
            search_questions=sq_ai,
            mismatch_warning=mismatch_warning,
            structured_payload=scope,
            department=eff_branch,
            semester=eff_sem,
            section=eff_sec,
            academic_year=scope.get("academic_year"),
            effective_date=scope.get("effective_date"),
        )
        return {
            **summary,
            "detected_category": effective_category,
            "extraction_mode": "universal_gemini_fallback",
            "model_used": analysis_res.model_used,
            "warnings": analyzed.warnings,
        }
    except GeminiServiceError as exc:
        repo.set_document_status(doc_id, "failed", f"AI extraction error: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Document saved, but AI extraction failed: {exc}",
        ) from exc
    except Exception as exc:
        repo.set_document_status(doc_id, "failed", f"Processing error: {type(exc).__name__}")
        raise


@router.get("/template")
def download_recommended_template(
    format: str = Query(default="xlsx"),
    _admin: AuthenticatedUser = Depends(require_admin),
) -> Response:
    """Download optional reusable Excel or Word university document template."""
    fmt_clean = "docx" if format.lower().strip() == "docx" else "xlsx"
    data, mime, filename = build_recommended_template_bytes(fmt=fmt_clean)
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/documents")
def list_documents(
    category: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """List uploaded university documents with status, extraction counts, and processing errors."""
    docs = repo.list_documents(doc_category=category, limit=limit, offset=offset)
    return {"documents": docs}


@router.post("/documents/upload")
async def upload_and_extract_document(
    request: Request,
    file: UploadFile = File(...),
    doc_category: str = Form(default="auto"),
    title: str = Form(...),
    description: str | None = Form(default=None),
    branch_hint: str | None = Form(default=None),
    semester_hint: int | None = Form(default=None),
    section_hint: str | None = Form(default=None),
    academic_year_hint: str | None = Form(default=None),
    exam_name_hint: str | None = Form(default=None),
    allow_duplicate: bool = Form(default=False),
    allow_gemini_fallback: bool = Form(default=False),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Validate, deduplicate, store securely in Neon Object Storage, and extract deterministically (no silent Gemini)."""
    clean_title = " ".join((title or "").split())
    if len(clean_title) < 2:
        raise HTTPException(status_code=422, detail="Document title is required.")
    if not _is_valid_category_slug(doc_category):
        raise HTTPException(status_code=422, detail=f"Invalid document category '{doc_category}'.")
    if doc_category != "auto":
        doc_category = normalize_category_slug(doc_category)

    raw_bytes = await file.read()
    try:
        parsed = prepare_document_for_extraction(
            filename=file.filename or "upload",
            data=raw_bytes,
            max_bytes=settings.max_upload_bytes,
        )
    except DocumentValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DocumentParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Duplicate hash detection avoids unnecessary re-storage & duplicate AI cost
    if not allow_duplicate and hasattr(repo, "find_duplicate_document_by_hash"):
        dup = repo.find_duplicate_document_by_hash(parsed.sha256_hash)
        if dup:
            return {
                "document": repo.get_document_detail(dup["id"]),
                "extraction": {
                    "duplicate_reused": True,
                    "message": f"Identical file already processed under '{dup['title']}' ({dup['status']}). Reused cleanly with 0 extra AI cost.",
                },
            }

    clean_desc = " ".join((description or "").split()) or None
    initial_cat = "unclassified" if doc_category == "auto" else doc_category
    doc_rec = repo.create_document_record(
        doc_category=initial_cat,
        title=clean_title,
        original_filename=file.filename or "upload",
        mime_type=parsed.mime_type,
        file_size_bytes=len(raw_bytes),
        sha256_hash=parsed.sha256_hash,
        uploaded_by=admin.user_id,
        file_bytes=raw_bytes,
        file_format=parsed.file_type,
        processing_source="cloud",
        description=clean_desc,
        department=branch_hint,
        semester=semester_hint,
        section=section_hint,
        academic_year=academic_year_hint,
    )
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="UPLOAD_DOCUMENT",
        target_id=doc_rec["id"],
        details={
            "title": clean_title,
            "requested_category": doc_category,
            "file_format": parsed.file_type,
            "filename": file.filename,
            "allow_gemini_fallback": allow_gemini_fallback,
        },
    )

    ai_engine = request.app.state.ai_engine
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
        settings=settings,
        admin=admin,
        doc_id=doc_rec["id"],
        version_id=doc_rec["version_id"],
        requested_category=doc_category,
        title=clean_title,
        filename=file.filename or "upload",
        parsed=parsed,
        raw_bytes=raw_bytes,
        branch_hint=branch_hint,
        semester_hint=semester_hint,
        section_hint=section_hint,
        exam_name_hint=exam_name_hint,
        allow_gemini_fallback=allow_gemini_fallback,
        description=clean_desc,
        academic_year_hint=academic_year_hint,
    )
    return {"document": repo.get_document_detail(doc_rec["id"]), "extraction": extraction}


@router.post("/documents/ingest-local")
async def ingest_local_processed_document(
    request: Request,
    file: UploadFile = File(...),
    extraction_json: str = Form(...),
    title: str = Form(...),
    description: str | None = Form(default=None),
    allow_duplicate: bool = Form(default=False),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Receive original document + verified MacBook M1 extraction JSON, store safely in Neon S3 & Postgres."""
    clean_title = " ".join((title or "").split())
    if len(clean_title) < 2:
        raise HTTPException(status_code=422, detail="Document title is required.")

    try:
        payload = json.loads(extraction_json)
        if not isinstance(payload, dict):
            raise ValueError("extraction_json must be a JSON object.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid extraction payload: {exc}") from exc

    raw_bytes = await file.read()
    filename = file.filename or payload.get("original_filename") or "upload"
    lower = filename.lower().strip()

    try:
        if lower.endswith(".doc"):
            if not raw_bytes or len(raw_bytes) > settings.max_upload_bytes:
                raise DocumentValidationError("File is empty or exceeds upload limit.")
            if not raw_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
                raise DocumentValidationError("Invalid .doc file signature.")
            file_type = "doc"
            mime_type = "application/msword"
            sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
        else:
            file_type, mime_type, sha256_hash = validate_upload_file(filename, raw_bytes, settings.max_upload_bytes)
    except DocumentValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not allow_duplicate and hasattr(repo, "find_duplicate_document_by_hash"):
        dup = repo.find_duplicate_document_by_hash(sha256_hash)
        if dup:
            return {
                "document": repo.get_document_detail(dup["id"]),
                "extraction": {
                    "duplicate_reused": True,
                    "message": f"Identical file already stored under '{dup['title']}' ({dup['status']}). Reused with 0 extra storage or AI cost.",
                },
            }

    doc_category = normalize_category_slug(str(payload.get("detected_category") or "unclassified"))
    processing_source = str(payload.get("processing_source") or "local_mac")

    clean_desc = " ".join((description or payload.get("description") or "").split()) or None
    local_stu_recs = list(payload.get("student_records") or [])
    local_univ_recs = list(payload.get("universal_records") or [])
    local_search_qs = list(payload.get("search_questions") or [])
    local_warnings = list(payload.get("warnings") or [])
    local_summary = str(payload.get("summary_text") or f"Processed locally on MacBook ({file_type.upper()}).")
    local_mismatch = payload.get("mismatch_warning")
    local_scope = dict(payload.get("structured_payload") or {})

    enrich_local = _maybe_auto_enrich_universal_document(
        ai_engine=request.app.state.ai_engine,
        repo=repo,
        admin=admin,
        filename=filename,
        title=clean_title,
        description=clean_desc,
        doc_category=doc_category,
        requested_category="auto" if doc_category == "unclassified" else doc_category,
        raw_text=str(payload.get("raw_extracted_text") or ""),
        tables=list(payload.get("extracted_tables") or []),
        base_records=local_univ_recs,
        base_questions=local_search_qs,
        scope=local_scope,
        has_private_srn_records=bool(local_stu_recs),
        mismatch_warning=local_mismatch,
    )
    if enrich_local["enriched"]:
        doc_category = enrich_local["effective_category"]
        local_univ_recs = enrich_local["records"]
        local_search_qs = enrich_local["search_questions"]
        local_summary = enrich_local["summary_text"] or local_summary
        local_mismatch = enrich_local["mismatch_warning"]
        for ew in enrich_local["warnings"]:
            if ew and ew not in local_warnings:
                local_warnings.append(ew)

    doc_rec = repo.create_document_record(
        doc_category=doc_category,
        title=clean_title,
        original_filename=filename,
        mime_type=mime_type,
        file_size_bytes=len(raw_bytes),
        sha256_hash=sha256_hash,
        uploaded_by=admin.user_id,
        file_bytes=raw_bytes,
        file_format=file_type,
        processing_source=processing_source,
        description=clean_desc,
        department=payload.get("department"),
        semester=payload.get("semester"),
        section=payload.get("section"),
        academic_year=payload.get("academic_year"),
    )

    summary = repo.save_local_ingest_extraction(
        doc_id=doc_rec["id"],
        version_id=doc_rec["version_id"],
        doc_category=doc_category,
        classification_confidence="high" if enrich_local["enriched"] else str(payload.get("classification_confidence") or "high"),
        summary_text=local_summary,
        processing_source=processing_source,
        page_or_sheet_count=int(payload.get("page_or_sheet_count") or 1),
        extracted_chars=int(payload.get("extracted_chars") or 0),
        ocr_chars=int(payload.get("ocr_chars") or 0),
        ocr_confidence_avg=payload.get("ocr_confidence_avg"),
        unreadable_sections=list(payload.get("unreadable_sections") or []),
        extracted_tables=list(payload.get("extracted_tables") or []),
        raw_extracted_text=str(payload.get("raw_extracted_text") or ""),
        processing_duration_ms=int(payload.get("processing_duration_ms") or 0),
        warnings=local_warnings,
        timetable_entries=list(payload.get("timetable_entries") or []),
        exam_seating_entries=list(payload.get("exam_seating_entries") or []),
        academic_calendar_entries=list(payload.get("academic_calendar_entries") or []),
        universal_records=local_univ_recs,
        chunks=list(payload.get("chunks") or []),
        ocr_engine_used=payload.get("ocr_engine_used"),
        student_records=local_stu_recs,
        search_questions=local_search_qs,
        mismatch_warning=local_mismatch,
        structured_payload=local_scope,
        department=payload.get("department"),
        semester=payload.get("semester"),
        section=payload.get("section"),
        academic_year=payload.get("academic_year"),
        effective_date=payload.get("effective_date"),
    )

    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="INGEST_LOCAL_DOCUMENT",
        target_id=doc_rec["id"],
        details={
            "title": clean_title,
            "doc_category": doc_category,
            "file_format": file_type,
            "processing_source": processing_source,
            "entry_count": summary.get("entry_count", 0),
            "chunk_count": summary.get("chunk_count", 0),
        },
    )
    return {
        "document": repo.get_document_detail(doc_rec["id"]),
        "extraction": {
            **summary,
            "detected_category": doc_category,
            "extraction_mode": "hybrid_c1_auto_enrich" if enrich_local["enriched"] else processing_source,
            "processing_source": processing_source,
            "warnings": local_warnings,
            "gemini_recommendation": payload.get("gemini_recommendation"),
        },
    }


@router.post("/documents/{doc_id}/gemini-fallback")
def run_explicit_gemini_fallback(
    doc_id: str,
    request: Request,
    confirm: bool = Query(default=True),
    branch_hint: str | None = Query(default=None),
    semester_hint: int | None = Query(default=None),
    section_hint: str | None = Query(default=None),
    exam_name_hint: str | None = Query(default=None),
    doc_category: str | None = Query(default=None),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Explicitly invoke Cloud Gemini API for OCR/semantic structuring on admin approval only."""
    if not confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirm=true is required before running Cloud Gemini fallback.",
        )
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    raw_bytes = repo.storage.get_bytes(doc_id, storage_key=detail.get("storage_key"))
    parsed = prepare_document_for_extraction(
        filename=detail["original_filename"],
        data=raw_bytes,
        max_bytes=settings.max_upload_bytes,
    )
    ai_engine = request.app.state.ai_engine
    requested_cat = doc_category or (
        "auto" if detail["doc_category"] == "unclassified" else detail["doc_category"]
    )
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
        settings=settings,
        admin=admin,
        doc_id=doc_id,
        version_id=detail["version_id"],
        requested_category=requested_cat,
        title=detail["title"],
        filename=detail["original_filename"],
        parsed=parsed,
        raw_bytes=raw_bytes,
        branch_hint=branch_hint,
        semester_hint=semester_hint,
        section_hint=section_hint,
        exam_name_hint=exam_name_hint,
        allow_gemini_fallback=True,
        stored_tables=detail.get("extracted_tables"),
    )
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="RUN_GEMINI_FALLBACK",
        target_id=doc_id,
        details={"category": requested_cat, "mode": extraction.get("extraction_mode")},
    )
    return {"document": repo.get_document_detail(doc_id), "extraction": extraction}


@router.post("/documents/{doc_id}/reprocess")
def reprocess_document(
    doc_id: str,
    request: Request,
    branch_hint: str | None = Query(default=None),
    semester_hint: int | None = Query(default=None),
    section_hint: str | None = Query(default=None),
    exam_name_hint: str | None = Query(default=None),
    doc_category: str | None = Query(default=None),
    allow_gemini_fallback: bool = Query(default=False),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Re-run extraction on an existing stored document without re-uploading."""
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    raw_bytes = repo.storage.get_bytes(doc_id, storage_key=detail.get("storage_key"))
    parsed = prepare_document_for_extraction(
        filename=detail["original_filename"],
        data=raw_bytes,
        max_bytes=settings.max_upload_bytes,
    )
    ai_engine = request.app.state.ai_engine
    requested_cat = doc_category or (
        "auto" if detail["doc_category"] == "unclassified" else detail["doc_category"]
    )
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
        settings=settings,
        admin=admin,
        doc_id=doc_id,
        version_id=detail["version_id"],
        requested_category=requested_cat,
        title=detail["title"],
        filename=detail["original_filename"],
        parsed=parsed,
        raw_bytes=raw_bytes,
        branch_hint=branch_hint,
        semester_hint=semester_hint,
        section_hint=section_hint,
        exam_name_hint=exam_name_hint,
        allow_gemini_fallback=allow_gemini_fallback,
        stored_tables=detail.get("extracted_tables"),
    )
    return {"document": repo.get_document_detail(doc_id), "extraction": extraction}


@router.get("/documents/{doc_id}")
def get_document_detail(
    doc_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Fetch document metadata, extracted records, and chunk previews for Admin review."""
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return detail


@router.put("/documents/{doc_id}/review")
def save_document_review(
    doc_id: str,
    payload: ReviewUpdateRequest,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Save admin edits on extracted rows or category before publishing."""
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    repo.replace_draft_entries(
        doc_id=doc_id,
        doc_category=detail["doc_category"],
        version_id=detail["version_id"],
        timetable_entries=[e.model_dump() for e in payload.timetable_entries] if payload.timetable_entries is not None else None,
        exam_seating_entries=[e.model_dump() for e in payload.exam_seating_entries] if payload.exam_seating_entries is not None else None,
        universal_records=[e.model_dump() for e in payload.universal_records] if payload.universal_records is not None else None,
        new_doc_category=payload.doc_category,
        academic_calendar_entries=(
            [e.model_dump() for e in payload.academic_calendar_entries]
            if payload.academic_calendar_entries is not None
            else None
        ),
        student_records=[e.model_dump() for e in payload.student_records] if payload.student_records is not None else None,
        search_questions=[e.model_dump() for e in payload.search_questions] if payload.search_questions is not None else None,
        description=payload.description,
        department=payload.department,
        semester=payload.semester,
        section=payload.section,
        academic_year=payload.academic_year,
        effective_date=payload.effective_date.isoformat() if payload.effective_date else None,
    )
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="EDIT_EXTRACTED_DRAFT",
        target_id=doc_id,
    )
    return repo.get_document_detail(doc_id)


@router.post("/documents/{doc_id}/approve")
def approve_document(
    doc_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Formally mark reviewed extraction as Approved prior to or alongside publishing."""
    try:
        res = repo.approve_document(doc_id=doc_id, admin_user_id=admin.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="APPROVE_DOCUMENT",
        target_id=doc_id,
    )
    return {"approved": res, "document": repo.get_document_detail(doc_id)}


@router.post("/documents/{doc_id}/archive")
def archive_document(
    doc_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Archive a document safely so students no longer receive its records while keeping version history."""
    try:
        res = repo.archive_document(doc_id=doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    clear_qa_cache()
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="ARCHIVE_DOCUMENT",
        target_id=doc_id,
    )
    return {"archived": res, "document": repo.get_document_detail(doc_id)}


@router.post("/documents/{doc_id}/replace")
async def replace_document_with_new_version(
    doc_id: str,
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    doc_category: str = Form(default="auto"),
    allow_gemini_fallback: bool = Form(default=False),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Archive existing document safely and upload/extract its replacement cleanly."""
    old_doc = repo.get_document_detail(doc_id)
    if not old_doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    res = await upload_and_extract_document(
        request=request,
        file=file,
        doc_category=doc_category if doc_category != "auto" else (old_doc.get("doc_category") or "auto"),
        title=title or old_doc["title"],
        description=description if description is not None else old_doc.get("description"),
        branch_hint=old_doc.get("department"),
        semester_hint=old_doc.get("semester"),
        section_hint=old_doc.get("section"),
        academic_year_hint=old_doc.get("academic_year"),
        exam_name_hint=None,
        allow_duplicate=True,
        allow_gemini_fallback=allow_gemini_fallback,
        admin=admin,
        settings=settings,
        repo=repo,
    )
    repo.archive_document(doc_id)
    clear_qa_cache()
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="REPLACE_DOCUMENT",
        target_id=doc_id,
        details={"new_document_id": res["document"]["id"]},
    )
    return res


@router.post("/documents/{doc_id}/publish")
def publish_document(
    doc_id: str,
    payload: PublishDocumentRequest | None = None,
    replace_previous_exam: bool = Query(default=True),
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Publish reviewed document atomically so students receive live updated records."""
    body = payload or PublishDocumentRequest()
    try:
        res = repo.publish_document(
            doc_id=doc_id,
            admin_user_id=admin.user_id,
            override_branch=body.branch,
            override_semester=body.semester,
            override_section=body.section,
            override_exam_name=body.exam_name,
            replace_previous_exam=replace_previous_exam,
            override_category=body.doc_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    clear_qa_cache()
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="PUBLISH_DOCUMENT",
        target_id=doc_id,
        details=res,
    )
    return {"published": res, "document": repo.get_document_detail(doc_id)}


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, bool]:
    """Delete a document and its extracted records securely."""
    deleted = repo.delete_document(doc_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    clear_qa_cache()
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="DELETE_DOCUMENT",
        target_id=doc_id,
    )
    return {"deleted": True}


@router.get("/usage")
def get_ai_usage(
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Return Gemini API token usage and estimated INR/USD cost metrics."""
    return repo.get_usage_summary(settings.usd_to_inr_rate)


@router.get("/audit-logs")
def get_audit_logs(
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Return recent admin actions audit log."""
    return {"logs": repo.list_audit_logs()}


@router.get("/config")
def get_admin_config(
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, str]:
    """Return current configurable SRN regex pattern."""
    return {"srn_regex": repo.get_srn_regex(settings.srn_regex)}


@router.put("/config/srn-regex")
def update_srn_regex(
    payload: SrnRuleUpdate,
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, str]:
    """Validate and update the configurable SRN validation regex."""
    try:
        re.compile(payload.pattern)
    except re.error as exc:
        raise HTTPException(status_code=422, detail=f"Invalid regex: {exc}") from exc
    repo.update_srn_regex(payload.pattern)
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="UPDATE_SRN_REGEX",
        details={"pattern": payload.pattern},
    )
    return {"srn_regex": payload.pattern}
