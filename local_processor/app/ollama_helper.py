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


def try_ollama_infer_exam_layout(
    banner_text: str,
    sample_rows: list[list[Any]],
    settings: LocalSettings,
) -> dict[str, Any] | None:
    """Optionally ask opt-in qwen2.5:1.5b ONLY for a compact column index JSON map (~300 tokens)."""
    if not settings.local_ollama_enabled:
        return None
    import json

    prompt = (
        "Identify the column index layout (0-based integers or null) and exam banner metadata from these sample table rows.\n"
        "Respond strictly in JSON matching keys: header_row_index, srn_col, room_col, seat_col, name_col, "
        "count_col, section_col, date_col, time_col, subject_col, subject_code_col, block_col, "
        "exam_name, exam_date (YYYY-MM-DD or null), start_time (HH:MM or null), end_time (HH:MM or null), "
        "subject_name, subject_code.\n\n"
        f"Banner text:\n{banner_text[:1200]}\n\nSample rows:\n{json.dumps(sample_rows[:12], default=str)[:2000]}"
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
            timeout=25.0,
        )
        r.raise_for_status()
        parsed = json.loads(r.json().get("response", "{}"))
        if isinstance(parsed, dict):
            return parsed
        return None
    except Exception as exc:
        logger.warning("Optional Ollama layout inference skipped/failed: %s", type(exc).__name__)
        return None
