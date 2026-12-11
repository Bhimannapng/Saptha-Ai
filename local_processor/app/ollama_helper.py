"""Optional, opt-in local Ollama helper for 8GB M1 MacBook (disabled by default)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import LocalSettings

logger = logging.getLogger("saptha.local.ollama")


def check_ollama_status(settings: LocalSettings) -> dict[str, Any]:
    """Report whether opt-in Ollama is enabled and whether the local model is installed (never auto-downloads)."""
    if not settings.local_ollama_enabled:
        return {
            "enabled": False,
            "available": False,
            "model": settings.local_ollama_model,
            "note": "Disabled by default to preserve 8GB M1 RAM. Set LOCAL_OLLAMA_ENABLED=true to enable qwen2.5:1.5b.",
        }
    try:
        r = httpx.get(f"{settings.local_ollama_url.rstrip('/')}/api/tags", timeout=1.5)
        r.raise_for_status()
        models = [m.get("name", "") for m in r.json().get("models", [])]
        model_ready = any(settings.local_ollama_model in name for name in models)
        return {
            "enabled": True,
            "available": model_ready,
            "model": settings.local_ollama_model,
            "installed_models": models,
        }
    except Exception:
        return {
            "enabled": True,
            "available": False,
            "model": settings.local_ollama_model,
            "note": "Ollama daemon is not running locally.",
        }


def try_ollama_classify_or_summarize(
    text_sample: str,
    filename: str,
    settings: LocalSettings,
) -> dict[str, Any] | None:
    """Optionally ask qwen2.5:1.5b (unloaded after 60s via keep_alive) ONLY if explicitly enabled."""
    if not settings.local_ollama_enabled:
        return None
    prompt = (
        f"Classify this Sapthagiri NPS University document '{filename}' into ONE of: "
        "timetable, exam_seating, exam_timetable, academic_calendar, university_notice, circular, "
        "subject_notes, question_bank, assignment, syllabus, attendance, faculty_info, rules, unclassified.\n"
        "Respond strictly in JSON: {\"category\": \"...\", \"summary\": \"1 sentence summary\"}.\n\n"
        f"Excerpt:\n{text_sample[:3500]}"
    )
    try:
        r = httpx.post(
            f"{settings.local_ollama_url.rstrip('/')}/api/generate",
            json={
                "model": settings.local_ollama_model,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "keep_alive": "60s",
                "options": {"temperature": 0.0, "num_ctx": 2048},
            },
            timeout=20.0,
        )
        r.raise_for_status()
        raw = r.json().get("response", "{}")
        import json

        parsed = json.loads(raw)
        return {
            "category": str(parsed.get("category") or "unclassified"),
            "summary": str(parsed.get("summary") or "").strip(),
            "model": settings.local_ollama_model,
        }
    except Exception as exc:
        logger.warning("Optional Ollama call skipped/failed: %s", type(exc).__name__)
        return None
