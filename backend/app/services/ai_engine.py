"""Modular Google Gemini AI engine for structured extraction and grounded Q&A."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.config import Settings
from app.models import ExamSeatingExtractionResult, TimetableExtractionResult
from app.services.file_parser import ParsedDocumentContent

logger = logging.getLogger("saptha.ai")

# Per-1M token pricing (USD) verified for current Gemini models.
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-hydrogen": (1.50, 7.50),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Calculate estimated USD token cost for tracking and budget awareness."""
    in_rate, out_rate = MODEL_PRICING_USD_PER_1M.get(model, (0.30, 2.50))
    return round((input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate, 6)


def normalize_hhmm(raw: str | None) -> str | None:
    """Best-effort normalization of time strings like '9:30 AM' or '14.15' into 'HH:MM'."""
    if not raw:
        return None
    cleaned = raw.strip().upper().replace(".", ":")
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p", "%I %p"):
        try:
            from datetime import datetime as _dt
            return _dt.strptime(cleaned, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return None


@dataclass
class AIResult:
    """Wrapper returning model output alongside token telemetry."""

    data: Any
    model_used: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: int


class GeminiServiceError(RuntimeError):
    """Raised when Gemini extraction or Q&A fails cleanly after retries/fallbacks."""


class GeminiAIEngine:
    """Wrapper over google-genai with automatic fallback and usage accounting."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        """Lazily initialize Gemini API client from environment key."""
        if not self._settings.gemini_api_key.strip():
            raise GeminiServiceError("GEMINI_API_KEY is not configured on the backend.")
        if self._client is None:
            self._client = genai.Client(
                api_key=self._settings.gemini_api_key.strip(),
                vertexai=self._settings.gemini_use_vertexai,
            )
        return self._client

    def _call_with_fallback(
        self,
        primary_model: str,
        fallback_model: str,
        contents: Any,
        config: types.GenerateContentConfig,
    ) -> tuple[Any, str, int]:
        """Call Gemini model with one transient retry and automatic fallback on rate limits."""
        client = self._get_client()
        models_to_try = [primary_model]
        if fallback_model and fallback_model != primary_model:
            models_to_try.append(fallback_model)

        last_err: Exception | None = None
        for model_name in models_to_try:
            for attempt in range(2):
                started = time.perf_counter()
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=config,
                    )
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    return response, model_name, latency_ms
                except APIError as exc:
                    last_err = exc
                    logger.warning("Gemini APIError on %s (attempt %d): %s", model_name, attempt + 1, exc)
                    if getattr(exc, "code", None) in (429, 503) and attempt == 0:
                        time.sleep(1.2)
                        continue
                    break
                except Exception as exc:
                    last_err = exc
                    logger.warning("Unexpected Gemini error on %s: %s", model_name, exc)
                    break

        raise GeminiServiceError(f"Gemini API request failed: {last_err}")

    def _extract_tokens(self, response: Any) -> tuple[int, int]:
        """Read input and output token counts safely from Gemini response metadata."""
        usage = getattr(response, "usage_metadata", None)
        if not usage:
            return 0, 0
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        return in_tok, out_tok

    def extract_timetable(
        self,
        parsed: ParsedDocumentContent,
        branch_hint: str | None = None,
        semester_hint: int | None = None,
        section_hint: str | None = None,
    ) -> AIResult:
        """Extract structured timetable slots from PDF, Excel, or CSV content."""
        prompt = (
            "You are extracting an official university timetable for Sapthagiri NPS University (Bengaluru).\n"
            "Rules:\n"
            "1. Extract every class/lab slot accurately into structured entries.\n"
            "2. Convert all timings to 24-hour HH:MM format (e.g., 1:30 PM -> 13:30, 09:00 AM -> 09:00).\n"
            "3. day_of_week mapping: 0=Monday, 1=Tuesday, 2=Wednesday, 3=Thursday, 4=Friday, 5=Saturday, 6=Sunday.\n"
            "4. NEVER invent missing classrooms, subject names, or timings. If unclear/missing, set the field to null, set needs_review=true, confidence='low', and describe why in review_note.\n"
            "5. If a single document applies to one branch/semester/section, apply that branch/semester/section consistently to every entry. Normalize section codes to branch+2-digit format when visible (e.g. CSE01, CSEAI02, CIVIL02).\n"
            f"Admin Hints -> Branch: {branch_hint or 'Detect from doc'}, Semester: {semester_hint or 'Detect from doc'}, Section: {section_hint or 'Detect from doc'}.\n"
        )

        contents: list[Any] = [prompt]
        if parsed.raw_pdf_bytes is not None:
            contents.append(types.Part.from_bytes(data=parsed.raw_pdf_bytes, mime_type="application/pdf"))
            if parsed.text_representation:
                contents.append(f"Supplemental extracted PDF text:\n{parsed.text_representation[:15000]}")
        else:
            contents.append(f"Spreadsheet / CSV Table:\n{parsed.text_representation[:45000]}")

        config = types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=TimetableExtractionResult,
        )
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_extraction_model,
            self._settings.gemini_chat_model,
            contents,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        result_obj = response.parsed or TimetableExtractionResult.model_validate_json(response.text)
        return AIResult(
            data=result_obj,
            model_used=model_used,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=estimate_cost_usd(model_used, in_tok, out_tok),
            latency_ms=latency_ms,
        )

    def extract_exam_seating(
        self,
        parsed: ParsedDocumentContent,
        exam_name_hint: str | None = None,
    ) -> AIResult:
        """Extract structured SRN-to-seat records from PDF, Excel, or CSV content."""
        prompt = (
            "You are extracting an official university exam seating arrangement for Sapthagiri NPS University.\n"
            "Rules:\n"
            "1. Extract every student seating entry (or SRN range expanded if listed explicitly—if only an SRN range is shown without individual SRNs, flag needs_review=true and explain in review_note instead of guessing).\n"
            "2. Keep SRNs uppercase with no spaces (e.g., 25SUUBECS0210).\n"
            "3. Format exam_date as YYYY-MM-DD and start_time/end_time as 24-hour HH:MM when available; else null.\n"
            "4. NEVER invent room numbers or seat numbers. If missing/unreadable, set null and needs_review=true.\n"
            f"Admin Hint -> Exam Name: {exam_name_hint or 'Detect from doc'}.\n"
        )
        contents: list[Any] = [prompt]
        if parsed.raw_pdf_bytes is not None:
            contents.append(types.Part.from_bytes(data=parsed.raw_pdf_bytes, mime_type="application/pdf"))
            if parsed.text_representation:
                contents.append(f"Supplemental extracted PDF text:\n{parsed.text_representation[:15000]}")
        else:
            contents.append(f"Spreadsheet / CSV Table:\n{parsed.text_representation[:45000]}")

        config = types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=ExamSeatingExtractionResult,
        )
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_extraction_model,
            self._settings.gemini_chat_model,
            contents,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        result_obj = response.parsed or ExamSeatingExtractionResult.model_validate_json(response.text)
        return AIResult(
            data=result_obj,
            model_used=model_used,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=estimate_cost_usd(model_used, in_tok, out_tok),
            latency_ms=latency_ms,
        )

    def answer_student_question(
        self,
        question: str,
        student_profile: dict[str, Any],
        timetable_context: dict[str, Any],
        seating_context: dict[str, Any],
    ) -> AIResult:
        """Formulate a concise grounded answer using only verified student records + general knowledge label."""
        system_instruction = (
            "You are Saptha AI, the official university intelligence assistant for Sapthagiri NPS University, Bengaluru.\n"
            "Strict Response Rules:\n"
            "1. For timetable, classroom, faculty, and exam seating questions, rely ONLY on the VERIFIED UNIVERSITY DATA provided in context.\n"
            "2. NEVER invent classroom numbers, exam rooms, seat numbers, timings, or subjects.\n"
            "3. If university data is missing or empty, clearly state that the timetable or exam seating information is currently unavailable.\n"
            "4. When answering general study/academic concepts unrelated to personal schedules, label them clearly as General Academic Guidance (not from university records).\n"
            "5. Use 12-hour readable times (e.g., 10:00 AM - 11:00 AM) and keep answers concise, structured, and helpful.\n"
            "6. Mention the verified source document title when citing schedule or seating records.\n"
        )

        context_payload = {
            "student_profile": {
                "full_name": student_profile["full_name"],
                "branch": student_profile["branch"],
                "semester": student_profile["semester"],
                "section": student_profile["section"],
                "srn": student_profile["srn"],
            },
            "current_ist_time": timetable_context["ist_readable"],
            "today_day": timetable_context["today_day_name"],
            "timetable_summary": {
                "has_timetable": timetable_context["has_timetable"],
                "current_class": timetable_context["current_class"],
                "next_class": timetable_context["next_class"],
                "next_class_when": timetable_context["next_class_when"],
                "today_classes": timetable_context["today_classes"],
                "tomorrow_classes": timetable_context["tomorrow_classes"],
                "weekly_by_day": timetable_context["weekly_by_day"],
            },
            "exam_seating_summary": {
                "has_seating": seating_context["has_seating"],
                "upcoming_exams": seating_context["upcoming"],
                "all_seating_for_srn": seating_context["all_entries"],
            },
        }

        prompt = (
            f"VERIFIED UNIVERSITY DATA (JSON):\n{context_payload}\n\n"
            f"STUDENT QUESTION:\n{question}"
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.2,
            max_output_tokens=800,
        )
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_chat_model,
            self._settings.gemini_extraction_model,
            prompt,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        answer_text = (response.text or "").strip() or "I could not generate an answer right now. Please try again."
        return AIResult(
            data=answer_text,
            model_used=model_used,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=estimate_cost_usd(model_used, in_tok, out_tok),
            latency_ms=latency_ms,
        )
