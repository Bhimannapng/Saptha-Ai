"""Student profile setup and Ask Saptha AI endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.config import (
    BRANCH_OPTIONS,
    Settings,
    canonicalize_branch,
    canonicalize_section,
    get_sections_for_branch,
    get_settings,
    validate_and_normalize_srn,
)
from app.models import AskRequest, AskResponse, StudentProfileData, StudentProfileRequest
from app.security.auth import (
    AuthenticatedUser,
    get_current_user,
    get_repo,
    require_student_with_profile,
)
from app.services.ai_engine import GeminiServiceError
from app.services.chat_service import answer_question
from app.services.schedule_engine import compute_exam_seating_snapshot, compute_timetable_snapshot

router = APIRouter(prefix="/api/student", tags=["student"])

_VALID_BRANCH_CODES = {b["code"] for b in BRANCH_OPTIONS}


@router.get("/profile", response_model=StudentProfileData)
def read_student_profile(
    current: AuthenticatedUser = Depends(require_student_with_profile),
) -> StudentProfileData:
    """Return the authenticated student's saved profile."""
    return StudentProfileData(**current.profile)  # type: ignore[arg-type]


@router.put("/profile", response_model=StudentProfileData)
def upsert_student_profile(
    payload: StudentProfileRequest,
    current: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> StudentProfileData:
    """Validate and save forced student profile linked permanently to Firebase UID."""
    if current.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin accounts do not use student profile setup.",
        )

    branch = canonicalize_branch(payload.branch)
    if branch not in _VALID_BRANCH_CODES:
        raise HTTPException(
            status_code=422,
            detail="Please select a valid branch from the dropdown.",
        )

    section = canonicalize_section(payload.section, branch=branch)
    valid_sections = get_sections_for_branch(branch)
    if section not in valid_sections:
        raise HTTPException(
            status_code=422,
            detail=f"Please select a valid section for {branch} ({valid_sections[0]}–{valid_sections[-1]}).",
        )

    srn_regex = repo.get_srn_regex(settings.srn_regex)
    try:
        normalized_srn, admission_year = validate_and_normalize_srn(payload.srn, srn_regex)
        saved = repo.save_student_profile(
            user_id=current.user_id,
            full_name=payload.full_name,
            branch=branch,
            semester=payload.semester,
            section=section,
            srn=normalized_srn,
            admission_year=admission_year,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return StudentProfileData(**saved)


@router.post("/ask", response_model=AskResponse)
def ask_saptha_ai(
    payload: AskRequest,
    request: Request,
    current: AuthenticatedUser = Depends(require_student_with_profile),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> AskResponse:
    """Answer a student question grounded in their profile, timetable, and exam seating."""
    ai_engine = request.app.state.ai_engine
    try:
        return answer_question(
            question=payload.question.strip(),
            user_id=current.user_id,
            profile=current.profile,  # type: ignore[arg-type]
            repo=repo,
            ai_engine=ai_engine,
            settings=settings,
        )
    except GeminiServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Saptha AI's language model is temporarily unavailable. Please try again in a moment.",
        ) from exc


@router.get("/timetable")
def get_my_timetable(
    current: AuthenticatedUser = Depends(require_student_with_profile),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Return structured active timetable snapshot for the authenticated student."""
    prof = current.profile  # type: ignore[assignment]
    rows = repo.get_active_timetable_for_student(
        branch=prof["branch"],
        semester=int(prof["semester"]),
        section=prof["section"],
    )
    return compute_timetable_snapshot(rows, tz_name=settings.app_timezone)


@router.get("/exam-seating")
def get_my_exam_seating(
    current: AuthenticatedUser = Depends(require_student_with_profile),
    settings: Settings = Depends(get_settings),
    repo: Any = Depends(get_repo),
) -> dict[str, Any]:
    """Return structured active exam seating records matching the student's SRN."""
    prof = current.profile  # type: ignore[assignment]
    rows = repo.get_active_exam_seating_for_srn(prof["srn"])
    return compute_exam_seating_snapshot(rows, tz_name=settings.app_timezone)
