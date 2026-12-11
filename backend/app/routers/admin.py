"""Admin-only endpoints for universal document ingestion, review, publishing, usage, and audit logs."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel

from app.config import Settings, UNIVERSAL_DOC_CATEGORIES, get_settings
from app.models import PublishDocumentRequest, ReviewUpdateRequest
from app.security.auth import AuthenticatedUser, get_repo, require_admin
from app.services.ai_engine import GeminiServiceError, normalize_hhmm
from app.services.chat_service import clear_qa_cache
from app.services.classifier import classify_document_deterministically
from app.services.deterministic_records import (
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
from app.services.xlsx_timetable_adapter import extract_timetable_deterministically

router = APIRouter(prefix="/api/admin", tags=["admin"])

_VALID_CATEGORY_CODES = {c["code"] for c in UNIVERSAL_DOC_CATEGORIES} | {"auto"}


class SrnRuleUpdate(BaseModel):
    """Admin payload to update configurable SRN regex rule."""

    pattern: str


def _chunks_to_dicts(chunks: list[ChunkRecord]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(c) for c in chunks]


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

        # 2. Analysing & Classifying (deterministic rules first; AI fallback only on explicit Admin opt-in)
        repo.set_document_status(doc_id, "classifying", None)
        decision = classify_document_deterministically(
            filename=filename,
            title=title,
            text_sample=parsed.text_representation,
            requested_category=requested_category,
        )
        effective_category = decision.category
        cls_confidence = decision.confidence
        precomputed_universal_ai = None

        if requested_category == "auto" and decision.needs_ai_classification:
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
                    reason_msg="Category could not be confidently identified locally. Assign category/process on MacBook M1 or click 'Run Cloud Gemini Fallback' for AI classification.",
                    model_name=settings.gemini_extraction_model,
                )
            repo.set_document_status(doc_id, "analysing", None)
            precomputed_universal_ai = ai_engine.classify_and_structure_document(
                filename=filename,
                title=title,
                text_preview=parsed.text_representation,
                hint_category=None,
            )
            effective_category = precomputed_universal_ai.data.detected_category
            cls_confidence = "medium"
            total_in_tok += precomputed_universal_ai.input_tokens
            total_out_tok += precomputed_universal_ai.output_tokens
            total_cost += precomputed_universal_ai.estimated_cost_usd
            used_models.append(precomputed_universal_ai.model_used)

        repo.update_document_classification(doc_id, effective_category, cls_confidence)

        # 3. Structuring & Validating Records (Deterministic first; Gemini ONLY when allow_gemini_fallback=True)
        repo.set_document_status(doc_id, "structuring", None)
        chunk_dicts = _chunks_to_dicts(parsed.chunks)

        if effective_category == "timetable":
            det = extract_timetable_deterministically(
                file_type=parsed.file_type,
                data=raw_bytes,
                branch_hint=branch_hint,
                semester_hint=semester_hint,
                section_hint=section_hint,
            )
            if det.handled and det.entries:
                repo.set_document_status(doc_id, "validating_records", None)
                summary = repo.save_timetable_extraction(
                    doc_id=doc_id,
                    version_id=version_id,
                    model_used=used_models[-1] if used_models else "deterministic_openpyxl",
                    input_tokens=total_in_tok,
                    output_tokens=total_out_tok,
                    estimated_cost_usd=total_cost,
                    warnings=det.warnings,
                    entries=det.entries,
                    fallback_semester=semester_hint or 1,
                    chunks=chunk_dicts,
                    summary_text=(
                        f"Deterministically extracted {len(det.entries)} slots across "
                        f"{len(det.sections_detected)} section(s) from {det.sheets_inspected} worksheet(s)."
                    ),
                )
                return {
                    **summary,
                    "detected_category": effective_category,
                    "extraction_mode": "deterministic",
                    "sheets_inspected": det.sheets_inspected,
                    "sections_detected": det.sections_detected,
                    "model_used": "deterministic_openpyxl",
                    "warnings": det.warnings,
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
            summary = repo.save_timetable_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=ai_res.model_used,
                input_tokens=total_in_tok + ai_res.input_tokens,
                output_tokens=total_out_tok + ai_res.output_tokens,
                estimated_cost_usd=total_cost + ai_res.estimated_cost_usd,
                warnings=extracted.warnings,
                entries=entries,
                fallback_semester=semester_hint or 1,
                chunks=chunk_dicts,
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
                        summary_text=f"Mapped layout via {layout_ai.model_used} (~{layout_ai.input_tokens} in / {layout_ai.output_tokens} out tokens) and extracted {len(mapped_ex)} seating record(s).",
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
            u_recs = build_deterministic_universal_records(
                doc_category=effective_category,
                title=title,
                chunks=chunk_dicts,
                branch_hint=branch_hint,
                semester_hint=semester_hint,
                section_hint=section_hint,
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
                extracted_tables=[],
                raw_extracted_text=parsed.text_representation or "",
                processing_duration_ms=0,
                warnings=[],
                timetable_entries=[],
                exam_seating_entries=[],
                academic_calendar_entries=cal_entries,
                universal_records=u_recs,
                chunks=chunk_dicts,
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
                "warnings": [],
                "gemini_recommendation": {
                    "recommended": False,
                    "reason": "Extracted locally in cloud parser without Gemini tokens. Optional Cloud Gemini Fallback remains available if needed.",
                    **cost_info,
                },
            }

        # General Universal Documents (notices, circulars, syllabi, notes, assignments, etc.)
        if not allow_gemini_fallback and precomputed_universal_ai is None:
            u_recs = build_deterministic_universal_records(
                doc_category=effective_category,
                title=title,
                chunks=chunk_dicts,
                branch_hint=branch_hint,
                semester_hint=semester_hint,
                section_hint=section_hint,
            )
            repo.set_document_status(doc_id, "validating_records", None)
            summary = repo.save_universal_extraction(
                doc_id=doc_id,
                version_id=version_id,
                doc_category=effective_category,
                classification_confidence=cls_confidence,
                summary_text=f"Deterministically extracted {len(chunk_dicts)} searchable section(s) from {filename} with 0 AI tokens.",
                model_used="deterministic_cloud_parser",
                input_tokens=total_in_tok,
                output_tokens=total_out_tok,
                estimated_cost_usd=total_cost,
                warnings=[],
                records=u_recs,
                chunks=chunk_dicts,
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
                "warnings": [],
                "gemini_recommendation": {
                    "recommended": False,
                    "reason": "Readable document extracted deterministically (0 AI tokens). Optional Cloud Gemini Fallback is available for deeper semantic structuring.",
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
            warnings=analyzed.warnings,
            records=records,
            chunks=chunk_dicts,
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
    branch_hint: str | None = Form(default=None),
    semester_hint: int | None = Form(default=None),
    section_hint: str | None = Form(default=None),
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
    if doc_category not in _VALID_CATEGORY_CODES:
        raise HTTPException(status_code=422, detail=f"Invalid document category '{doc_category}'.")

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
    )
    return {"document": repo.get_document_detail(doc_rec["id"]), "extraction": extraction}


@router.post("/documents/ingest-local")
async def ingest_local_processed_document(
    file: UploadFile = File(...),
    extraction_json: str = Form(...),
    title: str = Form(...),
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

    valid_categories = {c["code"] for c in UNIVERSAL_DOC_CATEGORIES}
    doc_category = str(payload.get("detected_category") or "unclassified")
    if doc_category not in valid_categories:
        doc_category = "unclassified"
    processing_source = str(payload.get("processing_source") or "local_mac")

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
    )

    summary = repo.save_local_ingest_extraction(
        doc_id=doc_rec["id"],
        version_id=doc_rec["version_id"],
        doc_category=doc_category,
        classification_confidence=str(payload.get("classification_confidence") or "high"),
        summary_text=str(payload.get("summary_text") or f"Processed locally on MacBook ({file_type.upper()})."),
        processing_source=processing_source,
        page_or_sheet_count=int(payload.get("page_or_sheet_count") or 1),
        extracted_chars=int(payload.get("extracted_chars") or 0),
        ocr_chars=int(payload.get("ocr_chars") or 0),
        ocr_confidence_avg=payload.get("ocr_confidence_avg"),
        unreadable_sections=list(payload.get("unreadable_sections") or []),
        extracted_tables=list(payload.get("extracted_tables") or []),
        raw_extracted_text=str(payload.get("raw_extracted_text") or ""),
        processing_duration_ms=int(payload.get("processing_duration_ms") or 0),
        warnings=list(payload.get("warnings") or []),
        timetable_entries=list(payload.get("timetable_entries") or []),
        exam_seating_entries=list(payload.get("exam_seating_entries") or []),
        academic_calendar_entries=list(payload.get("academic_calendar_entries") or []),
        universal_records=list(payload.get("universal_records") or []),
        chunks=list(payload.get("chunks") or []),
        ocr_engine_used=payload.get("ocr_engine_used"),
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
            "extraction_mode": processing_source,
            "processing_source": processing_source,
            "warnings": list(payload.get("warnings") or []),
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
    )
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="EDIT_EXTRACTED_DRAFT",
        target_id=doc_id,
    )
    return repo.get_document_detail(doc_id)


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
