"""Admin-only endpoints for universal document ingestion, review, publishing, usage, and audit logs."""

from __future__ import annotations

import dataclasses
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
from app.services.file_parser import (
    ChunkRecord,
    DocumentParseError,
    DocumentValidationError,
    prepare_document_for_extraction,
)
from app.services.xlsx_timetable_adapter import extract_timetable_deterministically

router = APIRouter(prefix="/api/admin", tags=["admin"])

_VALID_CATEGORY_CODES = {c["code"] for c in UNIVERSAL_DOC_CATEGORIES} | {"auto"}


class SrnRuleUpdate(BaseModel):
    """Admin payload to update configurable SRN regex rule."""

    pattern: str


def _chunks_to_dicts(chunks: list[ChunkRecord]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(c) for c in chunks]


def _run_extraction(
    repo: Any,
    ai_engine: Any,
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
) -> dict[str, Any]:
    """Run deterministic-first Universal Document Intelligence pipeline and save draft for review."""
    total_in_tok = 0
    total_out_tok = 0
    total_cost = 0.0
    used_models: list[str] = []

    try:
        # 1. Extracting (+ Vision OCR only for images / scanned low-text PDFs)
        repo.set_document_status(doc_id, "extracting", None)
        if parsed.needs_ocr:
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

        # 2. Analysing & Classifying (deterministic rules first; AI fallback only when ambiguous)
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

        # 3. Structuring & Validating Records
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
                "extraction_mode": "gemini",
                "model_used": ai_res.model_used,
                "warnings": extracted.warnings,
            }

        # General Universal Documents (notices, circulars, calendars, syllabi, notes, assignments, etc.)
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
            "extraction_mode": "universal_hybrid",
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
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Validate, deduplicate, store securely, classify, and extract structured records."""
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
        },
    )

    ai_engine = request.app.state.ai_engine
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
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
    )
    return {"document": repo.get_document_detail(doc_rec["id"]), "extraction": extraction}


@router.post("/documents/{doc_id}/reprocess")
def reprocess_document(
    doc_id: str,
    request: Request,
    branch_hint: str | None = Query(default=None),
    semester_hint: int | None = Query(default=None),
    section_hint: str | None = Query(default=None),
    exam_name_hint: str | None = Query(default=None),
    doc_category: str | None = Query(default=None),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Re-run extraction on an existing stored document without re-uploading."""
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    raw_bytes = repo.storage.get_bytes(doc_id)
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
