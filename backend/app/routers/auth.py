"""Authentication verification and role/profile bootstrap endpoint."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.config import (
    BRANCH_OPTIONS,
    SECTION_OPTIONS,
    SECTIONS_BY_BRANCH,
    SEMESTER_OPTIONS,
    UNIVERSAL_DOC_CATEGORIES,
    Settings,
    get_settings,
)
from app.models import AuthMeResponse, StudentProfileData, UserResponse
from app.security.auth import AuthenticatedUser, get_current_user, get_repo

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me", response_model=AuthMeResponse)
def get_me(
    mode: Literal["student", "admin"] | None = Query(default=None),
    current: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo=Depends(get_repo),
) -> AuthMeResponse:
    """Return verified identity, role, profile status, and branch/semester/section catalog."""
    if mode == "admin" and current.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Only the authorised Saptha AI administrator account can access Admin Login.",
        )

    srn_regex = repo.get_srn_regex(settings.srn_regex)
    profile_obj = StudentProfileData(**current.profile) if current.profile else None

    return AuthMeResponse(
        user=UserResponse(
            id=current.user_id,
            firebase_uid=current.firebase_uid,
            email=current.email,
            role=current.role,  # type: ignore[arg-type]
            profile_completed=bool(current.profile),
        ),
        profile=profile_obj,
        catalog={
            "branches": BRANCH_OPTIONS,
            "semesters": SEMESTER_OPTIONS,
            "sections": SECTION_OPTIONS,
            "sections_by_branch": SECTIONS_BY_BRANCH,
            "doc_categories": UNIVERSAL_DOC_CATEGORIES,
            "srn_regex": srn_regex,
            "srn_example": "25SUUBECS0210",
        },
    )
