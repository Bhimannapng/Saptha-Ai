"""Admin-only endpoints for documents, extraction review, publishing, usage, and audit logs."""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.models import PublishDocumentRequest, ReviewUpdateRequest
from app.security.auth import AuthenticatedUser, get_repo, require_admin
from app.services.ai_engine import GeminiServiceError, normalize_hhmm
from app.services.file_parser import (
    DocumentParseError,
    DocumentValidationError,
    prepare_document_for_extraction,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class SrnRuleUpdate(BaseModel):
    """Admin payload to update configurable SRN regex rule."""

    pattern: str


def _run_extraction(
    repo: Any,
    ai_engine: Any,
    admin: AuthenticatedUser,
    doc_id: str,
    version_id: str,
    doc_category: str,
    parsed: Any,
    branch_hint: str | None,
    semester_hint: int | None,
    section_hint: str | None,
    exam_name_hint: str | None,
) -> dict[str, Any]:
    """Run Gemini structured extraction and store draft entries for admin review."""
    repo.set_document_status(doc_id, "processing", None)
    try:
        if doc_category == "timetable":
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
            summary = repo.save_timetable_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=ai_res.model_used,
                input_tokens=ai_res.input_tokens,
                output_tokens=ai_res.output_tokens,
                estimated_cost_usd=ai_res.estimated_cost_usd,
                warnings=extracted.warnings,
                entries=entries,
                fallback_semester=semester_hint or 1,
            )
        else:
            ai_res = ai_engine.extract_exam_seating(
                parsed=parsed,
                exam_name_hint=exam_name_hint,
            )
            extracted = ai_res.data
            entries = []
            for item in extracted.entries:
                d = item.model_dump()
                d["start_time"] = normalize_hhmm(d.get("start_time"))
                d["end_time"] = normalize_hhmm(d.get("end_time"))
                entries.append(d)
            summary = repo.save_exam_seating_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=ai_res.model_used,
                input_tokens=ai_res.input_tokens,
                output_tokens=ai_res.output_tokens,
                estimated_cost_usd=ai_res.estimated_cost_usd,
                warnings=extracted.warnings,
                entries=entries,
            )

        repo.log_ai_usage(
            user_id=admin.user_id,
            feature=f"extract_{doc_category}",
            model=ai_res.model_used,
            input_tokens=ai_res.input_tokens,
            output_tokens=ai_res.output_tokens,
            estimated_cost_usd=ai_res.estimated_cost_usd,
            latency_ms=ai_res.latency_ms,
        )
        return {
            **summary,
            "model_used": ai_res.model_used,
            "warnings": extracted.warnings,
        }
    except GeminiServiceError as exc:
        repo.set_document_status(doc_id, "failed", f"AI extraction error: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Document saved, but AI extraction failed: {exc}",
        ) from exc


@router.get("/documents")
def list_documents(
    category: Literal["timetable", "exam_seating"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: AuthenticatedUser = Depends(require_admin),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """List uploaded university documents with status and processing errors."""
    docs = repo.list_documents(doc_category=category, limit=limit, offset=offset)
    return {"documents": docs}


@router.post("/documents/upload")
async def upload_and_extract_document(
    request: Request,
    file: UploadFile = File(...),
    doc_category: Literal["timetable", "exam_seating"] = Form(...),
    title: str = Form(...),
    branch_hint: str | None = Form(default=None),
    semester_hint: int | None = Form(default=None),
    section_hint: str | None = Form(default=None),
    exam_name_hint: str | None = Form(default=None),
    admin: AuthenticatedUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Validate, securely store, and extract structured draft records from an uploaded file."""
    clean_title = " ".join((title or "").split())
    if len(clean_title) < 2:
        raise HTTPException(status_code=422, detail="Document title is required.")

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

    doc_rec = repo.create_document_record(
        doc_category=doc_category,
        title=clean_title,
        original_filename=file.filename or "upload",
        mime_type=parsed.mime_type,
        file_size_bytes=len(raw_bytes),
        sha256_hash=parsed.sha256_hash,
        uploaded_by=admin.user_id,
        file_bytes=raw_bytes,
    )
    repo.log_admin_action(
        admin_uid=admin.firebase_uid,
        admin_email=admin.email,
        action="UPLOAD_DOCUMENT",
        target_id=doc_rec["id"],
        details={"title": clean_title, "category": doc_category, "filename": file.filename},
    )

    ai_engine = request.app.state.ai_engine
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
        admin=admin,
        doc_id=doc_rec["id"],
        version_id=doc_rec["version_id"],
        doc_category=doc_category,
        parsed=parsed,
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
    extraction = _run_extraction(
        repo=repo,
        ai_engine=ai_engine,
        admin=admin,
        doc_id=doc_id,
        version_id=detail["version_id"],
        doc_category=detail["doc_category"],
        parsed=parsed,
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
    """Fetch document metadata and extracted entries for Admin review."""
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
    """Save admin edits on extracted timetable or exam seating rows before publishing."""
    detail = repo.get_document_detail(doc_id)
    if not detail:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    repo.replace_draft_entries(
        doc_id=doc_id,
        doc_category=detail["doc_category"],
        version_id=detail["version_id"],
        timetable_entries=[e.model_dump() for e in payload.timetable_entries] if payload.timetable_entries is not None else None,
        exam_seating_entries=[e.model_dump() for e in payload.exam_seating_entries] if payload.exam_seating_entries is not None else None,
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
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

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
