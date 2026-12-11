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
from app.models import (
    ExamSeatingExtractionResult,
    TimetableExtractionResult,
    UniversalDocumentAnalysis,
)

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
    """Wrapper over google-genai with timeouts, automatic fallback, and usage/failure accounting."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: genai.Client | None = None
        self.failure_count: int = 0
        self.last_error_summary: str | None = None

    def is_configured(self) -> bool:
        """Return whether a Gemini API key is configured on the backend."""
        return bool(self._settings.gemini_api_key.strip())

    def _get_client(self) -> genai.Client:
        """Lazily initialize Gemini API client from environment key with explicit HTTP timeout."""
        if not self._settings.gemini_api_key.strip():
            raise GeminiServiceError("GEMINI_API_KEY is not configured on the backend.")
        if self._client is None:
            self._client = genai.Client(
                api_key=self._settings.gemini_api_key.strip(),
                vertexai=self._settings.gemini_use_vertexai,
                http_options=types.HttpOptions(timeout=self._settings.gemini_timeout_ms),
            )
        return self._client

    def _build_model_chain(self, primary_model: str, secondary_model: str | None = None) -> list[str]:
        """Build deduplicated ordered fallback chain capped at 3 models to avoid latency blowups."""
        candidates: list[str] = [primary_model]
        if secondary_model:
            candidates.append(secondary_model)
        for m in self._settings.gemini_fallback_models.split(","):
            m_clean = m.strip()
            if m_clean:
                candidates.append(m_clean)
        deduped: list[str] = []
        for c in candidates:
            if c and c not in deduped:
                deduped.append(c)
        return deduped[:3]

    def _call_with_fallback(
        self,
        primary_model: str,
        fallback_model: str,
        contents: Any,
        config: types.GenerateContentConfig,
    ) -> tuple[Any, str, int]:
        """Call Gemini model with strict timeout, one transient retry, and safe fallback."""
        client = self._get_client()
        models_to_try = self._build_model_chain(primary_model, fallback_model)

        last_err_code: str = "unavailable"
        for idx, model_name in enumerate(models_to_try):
            max_attempts = 2 if idx == 0 else 1
            for attempt in range(max_attempts):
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
                    code = getattr(exc, "code", None)
                    last_err_code = f"HTTP {code or 'APIError'}"
                    logger.warning("Gemini APIError on %s (attempt %d): code=%s", model_name, attempt + 1, code)
                    if code in (429, 503) and attempt == 0:
                        time.sleep(0.8)
                        continue
                    break
                except Exception as exc:
                    last_err_code = type(exc).__name__
                    logger.warning("Gemini request failed on %s: %s", model_name, type(exc).__name__)
                    break

        self.failure_count += 1
        self.last_error_summary = f"Gemini failed across models ({last_err_code})"
        raise GeminiServiceError(f"Gemini API request failed cleanly ({last_err_code}).")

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
        parsed: Any,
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
        raw_bytes = getattr(parsed, "raw_pdf_bytes", None) or getattr(parsed, "raw_media_bytes", None)
        if raw_bytes is not None:
            contents.append(types.Part.from_bytes(data=raw_bytes, mime_type=parsed.mime_type))
            if parsed.text_representation:
                contents.append(f"Supplemental extracted text:\n{parsed.text_representation[:15000]}")
        else:
            contents.append(f"Spreadsheet / Document Table:\n{parsed.text_representation[:45000]}")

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
        parsed: Any,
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
        raw_bytes = getattr(parsed, "raw_pdf_bytes", None) or getattr(parsed, "raw_media_bytes", None)
        if raw_bytes is not None:
            contents.append(types.Part.from_bytes(data=raw_bytes, mime_type=parsed.mime_type))
            if parsed.text_representation:
                contents.append(f"Supplemental extracted text:\n{parsed.text_representation[:15000]}")
        else:
            contents.append(f"Spreadsheet / Document Table:\n{parsed.text_representation[:45000]}")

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

    def ocr_image_or_pdf(self, data: bytes, mime_type: str, filename: str) -> AIResult:
        """Perform multimodal OCR via Gemini Vision ONLY on images or scanned PDFs with minimal text."""
        prompt = (
            f"Transcribe all readable text and markdown tables accurately from '{filename}' for "
            "Sapthagiri NPS University. Preserve headings, dates, SRNs, rooms, and table columns. "
            "Do NOT invent unreadable words; write [UNCLEAR] if blurry."
        )
        contents: list[Any] = [
            prompt,
            types.Part.from_bytes(data=data, mime_type=mime_type),
        ]
        config = types.GenerateContentConfig(temperature=0.0, max_output_tokens=2048)
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_extraction_model,
            self._settings.gemini_chat_model,
            contents,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        text = (response.text or "").strip()
        return AIResult(
            data=text,
            model_used=model_used,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=estimate_cost_usd(model_used, in_tok, out_tok),
            latency_ms=latency_ms,
        )

    def classify_and_structure_document(
        self,
        filename: str,
        title: str,
        text_preview: str,
        hint_category: str | None = None,
        description: str | None = None,
        compact: bool = False,
    ) -> AIResult:
        """Classify university document dynamically (creating custom slugs if unseen), extract structured facts, and generate search questions."""
        max_chars = 2600 if compact else 20000
        prompt = (
            "You are analysing a Sapthagiri NPS University document.\n"
            f"Filename: {filename}\n"
            f"Admin Title: {title}\n"
            f"Admin Description: {description or 'None'}\n"
            f"Suggested category: {hint_category or 'auto-detect'}\n\n"
            "Rules:\n"
            "1. Inspect the actual content first. Treat Title/Description as hints. Set title_matches_content=false and explain mismatch_reason ONLY if Title and actual contents clearly conflict.\n"
            "2. For detected_category: pick a matching standard category (timetable, exam_timetable, exam_document, academic_calendar, syllabus, question_bank, assignment, attendance, faculty_info, proctor_directory, fee_rules, university_notice, circular, rules, subject_notes) OR invent a concise 1-3 word snake_case slug (e.g. bus_schedule, hostel_rules, scholarship_policy, placement_drive, library_rules) when it is a new university topic. Avoid 'unclassified' whenever readable.\n"
            "3. Write a crisp 1-2 sentence subject_and_purpose summary.\n"
            "4. Extract concise structured records into records (preserve exact dates, rooms, timings, amounts, contacts, rules; NEVER invent missing values; set needs_review=true if ambiguous).\n"
            "5. Generate 6 to 15 natural student search questions in generated_search_questions that students would type to find facts in this document (e.g. 'What time does the Hebbal bus leave?', 'What are the hostel curfew timings?'). Base questions strictly on facts present in the excerpt.\n\n"
            f"DOCUMENT CONTENT:\n{(text_preview or '')[:max_chars]}"
        )
        config = types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=UniversalDocumentAnalysis,
        )
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_extraction_model,
            self._settings.gemini_chat_model,
            prompt,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        result_obj = response.parsed or UniversalDocumentAnalysis.model_validate_json(response.text)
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
        universal_context: dict[str, Any] | None = None,
    ) -> AIResult:
        """Formulate a concise grounded answer using verified university DB records and relevant chunks."""
        system_instruction = (
            "You are Saptha AI, the official university intelligence assistant for Sapthagiri NPS University, Bengaluru.\n"
            "Strict Response Rules:\n"
            "1. For university schedules, classes, exams, proctors, faculty contacts, fee rules, private SRN student records, notices, syllabi, calendars, or rules, rely ONLY on the VERIFIED UNIVERSITY DATA and RELEVANT DOCUMENT CHUNKS provided.\n"
            "2. NEVER invent classroom numbers, exam rooms, seat numbers, timings, dates, pending fee amounts, phone numbers, emails, or faculty names.\n"
            "3. If university data is missing for what the student asks, clearly say that the requested university record is unavailable.\n"
            "4. When answering general university-academic concepts not covered by uploaded documents, label them clearly as General Academic Guidance (not from university records).\n"
            "5. If conflicting active documents are noted, mention the conflict clearly with dates/versions rather than guessing.\n"
            "6. Put the direct answer first, use clear bullet points and 12-hour readable times (e.g., 10:00 AM - 11:00 AM), never omit asked fields from wide records, and cite document titles/locations when available.\n"
        )

        q_low = (question or "").lower()
        has_univ_evidence = bool(
            universal_context
            and (
                universal_context.get("records")
                or universal_context.get("chunks")
                or universal_context.get("student_records")
            )
        )
        wants_tt = (not has_univ_evidence) or any(
            k in q_low
            for k in (
                "timetable", "time table", "class", "classes", "lecture", "period",
                "lab", "schedule", "subject", "faculty", "teacher", "today", "tomorrow",
                "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
            )
        )
        wants_exam = (not has_univ_evidence) or any(
            k in q_low
            for k in ("exam", "seating", "seat", "hall", "room", "ia", "cie", "see", "invigilator")
        )

        context_payload: dict[str, Any] = {
            "student_profile": {
                "full_name": student_profile["full_name"],
                "branch": student_profile["branch"],
                "semester": student_profile["semester"],
                "section": student_profile["section"],
                "srn": student_profile["srn"],
            },
            "current_ist_time": timetable_context["ist_readable"],
            "today_day": timetable_context["today_day_name"],
        }
        if wants_tt:
            context_payload["timetable_summary"] = {
                "has_timetable": timetable_context["has_timetable"],
                "current_class": timetable_context["current_class"],
                "next_class": timetable_context["next_class"],
                "next_class_when": timetable_context["next_class_when"],
                "today_classes": timetable_context["today_classes"],
                "tomorrow_classes": timetable_context["tomorrow_classes"],
            }
        if wants_exam:
            context_payload["exam_seating_summary"] = {
                "has_seating": seating_context["has_seating"],
                "today_exams": seating_context.get("today", []),
                "upcoming_exams": seating_context["upcoming"],
                "all_seating_for_srn": seating_context["all_entries"],
            }
        if universal_context:
            if universal_context.get("student_records"):
                context_payload["student_private_records"] = universal_context["student_records"][:10]
            context_payload["relevant_university_records"] = universal_context.get("records", [])[:12]
            context_payload["relevant_document_chunks"] = universal_context.get("chunks", [])[:8]
            if universal_context.get("search_hits"):
                context_payload["relevant_search_questions"] = [
                    {
                        "question_text": h.get("question_text"),
                        "document_title": h.get("document_title"),
                        "target_record_id": h.get("target_record_id"),
                    }
                    for h in universal_context["search_hits"][:6]
                ]
            if universal_context.get("conflicts"):
                context_payload["detected_conflicts"] = universal_context["conflicts"]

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

    def infer_exam_seating_layout(
        self,
        banner_text: str,
        sample_rows: list[list[Any]],
    ) -> AIResult:
        """Send ONLY banner + <=12 sample rows (~300 tokens) to Gemini to infer column mapping JSON; zero row hallucination."""
        import json as _json
        from app.models import TableLayoutMap

        prompt = (
            "You are inspecting a Sapthagiri NPS University exam seating table.\n"
            "Identify ONLY the 0-based column index mapping and any header/banner metadata present.\n"
            "Do NOT transcribe SRN lists or invent values; return null for any missing column or field.\n"
            "Format dates as YYYY-MM-DD and times as 24-hour HH:MM.\n\n"
            f"BANNER / PAGE TOP TEXT:\n{banner_text[:1500]}\n\n"
            f"SAMPLE ROWS (0-indexed):\n{_json.dumps(sample_rows[:12], default=str)[:2500]}"
        )
        config = types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=500,
            response_mime_type="application/json",
            response_schema=TableLayoutMap,
        )
        response, model_used, latency_ms = self._call_with_fallback(
            self._settings.gemini_extraction_model,
            self._settings.gemini_chat_model,
            prompt,
            config,
        )
        in_tok, out_tok = self._extract_tokens(response)
        raw_json = (response.text or "{}").strip()
        layout = TableLayoutMap.model_validate_json(raw_json).model_dump()
        return AIResult(
            data=layout,
            model_used=model_used,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=estimate_cost_usd(model_used, in_tok, out_tok),
            latency_ms=latency_ms,
        )
