"""Health check endpoint including database status and IST timestamp."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.config import get_settings
from app.services.schedule_engine import get_ist_now

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health_check(request: Request) -> dict:
    """Report backend status, DB connectivity, and current Asia/Kolkata time."""
    settings = get_settings()
    ist_now = get_ist_now(settings.app_timezone)
    db_ok = False
    db_mgr = getattr(request.app.state, "db", None)
    if db_mgr is not None:
        try:
            db_ok = db_mgr.ping()
        except Exception:
            db_ok = False
    elif getattr(request.app.state, "repo", None) is not None:
        db_ok = True
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "disconnected",
        "timezone": settings.app_timezone,
        "ist_time": ist_now.isoformat(),
    }
