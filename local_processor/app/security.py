"""Dual authentication (Firebase Admin token + ephemeral Pairing Token) and Chrome PNA origin guard."""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from app.config import LocalSettings, get_local_settings

logger = logging.getLogger("saptha.local.security")
_GOOGLE_REQUEST = google_requests.Request()


@dataclass
class LocalAdminIdentity:
    """Verified admin identity authenticated via Firebase token + local pairing secret."""

    uid: str
    email: str


def verify_firebase_admin_token(token: str, settings: LocalSettings) -> LocalAdminIdentity:
    """Cryptographically verify Firebase ID token and enforce backend admin email allowlist."""
    claims = google_id_token.verify_firebase_token(
        token,
        _GOOGLE_REQUEST,
        audience=settings.firebase_project_id,
    )
    expected_issuer = f"https://securetoken.google.com/{settings.firebase_project_id}"
    if claims.get("iss") != expected_issuer:
        raise ValueError("Invalid token issuer.")

    email = (claims.get("email") or "").strip().lower()
    email_verified = bool(claims.get("email_verified", False))
    uid = claims.get("uid") or claims.get("sub")
    if not uid or not email_verified or email not in settings.admin_emails:
        raise PermissionError("Account is not an authorised Saptha AI administrator.")
    return LocalAdminIdentity(uid=str(uid), email=email)


def require_local_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    x_local_pairing_token: str | None = Header(default=None),
    origin: str | None = Header(default=None),
    settings: LocalSettings = Depends(get_local_settings),
) -> LocalAdminIdentity:
    """Enforce origin allowlist, session pairing secret, and Firebase admin verification."""
    # Reject cross-origin requests from unapproved origins explicitly on server side too
    if origin and origin not in settings.cors_origins:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Origin '{origin}' is not authorised to access the Saptha Local Processor.",
        )

    active_pairing = getattr(request.app.state, "pairing_token", "")
    if not active_pairing or not x_local_pairing_token or not hmac.compare_digest(
        x_local_pairing_token.strip(), active_pairing
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Local Processor pairing token. Copy the current token from your Mac terminal.",
        )

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Firebase Admin Bearer token.",
        )
    jwt_token = authorization.split(" ", 1)[1].strip()
    try:
        return verify_firebase_admin_token(jwt_token, settings)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Local Firebase token verification failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Firebase Admin token. Refresh or sign in again.",
        ) from exc
