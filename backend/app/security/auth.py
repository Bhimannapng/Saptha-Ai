"""Firebase ID token verification and strict server-side Role-Based Access Control."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from app.config import Settings, get_settings

logger = logging.getLogger("saptha.auth")
_GOOGLE_REQUEST = google_requests.Request()


@dataclass
class AuthenticatedUser:
    """Verified identity extracted strictly from a Firebase ID token and DB record."""

    user_id: str
    firebase_uid: str
    email: str
    email_verified: bool
    role: str
    profile: dict[str, Any] | None = None


def verify_firebase_id_token(id_token: str, settings: Settings) -> dict[str, Any]:
    """Verify Firebase JWT signature, project audience, issuer, and expiry via Google public certs."""
    claims = google_id_token.verify_firebase_token(
        id_token,
        _GOOGLE_REQUEST,
        audience=settings.firebase_project_id,
    )
    expected_issuer = f"https://securetoken.google.com/{settings.firebase_project_id}"
    if claims.get("iss") != expected_issuer:
        raise ValueError("Invalid Firebase token issuer.")
    # Normalize `uid` field to match Firebase Admin decoded payload convention.
    if "uid" not in claims and claims.get("sub"):
        claims["uid"] = claims["sub"]
    return claims


def get_repo(request: Request) -> Any:
    """Dependency retrieving the active repository from FastAPI app state."""
    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not connected yet. Configure DATABASE_URL to enable Saptha AI persistence.",
        )
    return repo


def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser:
    """Verify Bearer Firebase ID token and resolve user role from backend allowlist."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Missing Bearer token.",
        )

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Empty token.",
        )

    try:
        decoded = verify_firebase_id_token(token, settings)
    except ValueError as exc:
        msg = str(exc).lower()
        detail = (
            "Your login session has expired. Please sign in again."
            if "expired" in msg
            else "Invalid authentication token."
        )
        logger.warning("Firebase ID token verification failed: %s", exc)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail) from exc
    except Exception as exc:
        logger.warning("Firebase token verification error: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc

    repo = get_repo(request)
    firebase_uid = decoded.get("uid") or decoded.get("sub")
    email = (decoded.get("email") or "").strip().lower()
    email_verified = bool(decoded.get("email_verified", False))

    if not firebase_uid or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google account did not provide a valid UID and email.",
        )

    # Role is strictly determined server-side from verified email + allowlist.
    is_admin = email_verified and (email in settings.admin_emails)
    role = "admin" if is_admin else "student"

    db_user = repo.upsert_user(firebase_uid=firebase_uid, email=email, role=role)
    profile = repo.get_student_profile(db_user["id"]) if role == "student" else None

    return AuthenticatedUser(
        user_id=db_user["id"],
        firebase_uid=firebase_uid,
        email=email,
        email_verified=email_verified,
        role=role,
        profile=profile,
    )


def require_student_with_profile(
    current: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """Ensure caller is an authenticated student who has completed forced profile setup."""
    if current.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This endpoint is for student accounts. Use the Admin Dashboard or sign in as a student.",
        )
    if not current.profile:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please complete your student profile setup before accessing Saptha AI.",
        )
    return current


def require_admin(
    current: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser:
    """Enforce backend admin access strictly against verified email allowlist."""
    if not current.email_verified or current.email.lower() not in settings.admin_emails or current.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. This Google account is not authorised for Saptha AI Admin access.",
        )
    return current
