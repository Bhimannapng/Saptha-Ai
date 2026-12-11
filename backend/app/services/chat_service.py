"""Zero-token deterministic fast path, domain guard, TTL cache, and grounded Gemini Q&A."""

from __future__ import annotations

import re
import time
from typing import Any

from app.config import Settings
from app.models import AskResponse, SourceReference
from app.services.ai_engine import GeminiAIEngine, normalize_hhmm
from app.services.domain_guard import evaluate_question_domain
from app.services.schedule_engine import (
    DAY_NAMES,
    compute_exam_seating_snapshot,
    compute_timetable_snapshot,
    find_class_at_time,
    format_12h,
)


_DAY_NAME_LOOKUP: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

# Lightweight in-process cache for non-time-sensitive universal AI answers (5-minute TTL)
_AI_RESPONSE_CACHE: dict[str, tuple[float, AskResponse]] = {}
_CACHE_TTL_SECONDS = 300
_CACHE_MAX_ITEMS = 128


def clear_qa_cache() -> None:
    """Clear response cache whenever documents are published, updated, or deleted."""
    _AI_RESPONSE_CACHE.clear()


def _format_class_block(cls: dict[str, Any], header: str) -> str:
    """Format a single timetable slot into clean readable lines."""
    lines = [header, f"**Subject:** {cls['subject_name']}"]
    if cls.get("subject_code"):
        lines[-1] += f" (`{cls['subject_code']}`)"
    lines.append(f"**Time:** {format_12h(cls['start_time'])} – {format_12h(cls['end_time'])}")
    lines.append(f"**Classroom:** {cls.get('classroom') or 'Room not specified in timetable'}")
    if cls.get("faculty"):
        lines.append(f"**Faculty:** {cls['faculty']}")
    return "\n".join(lines)


def _extract_time_query(q: str) -> str | None:
    """Extract target 24-hour HH:MM if question asks about a specific clock time like 'at 11 AM' or '2:15 pm'."""
    m = re.search(r"\b(?:at|around|by|for)\s+(\d{1,2})(?::|\.)?(\d{2})?\s*(am|pm)?\b", q, flags=re.IGNORECASE)
    if not m:
        m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", q, flags=re.IGNORECASE)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    ampm = (m.group(3) or "").upper()
    if hour > 23 or minute > 59:
        return None
    if ampm:
        return normalize_hhmm(f"{hour}:{minute:02d} {ampm}")
    # Treat bare college hours 1..7 as afternoon PM
    if 1 <= hour <= 7:
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def _extract_requested_day(q: str, tt: dict[str, Any]) -> tuple[int, str] | None:
    """Identify target weekday index and label from question words."""
    if "tomorrow" in q:
        return int(tt.get("tomorrow_dow", 0)), str(tt.get("tomorrow_day_name", "Tomorrow"))
    if "today" in q:
        return int(tt.get("today_dow", 0)), f"Today ({tt.get('today_day_name', 'Today')})"
    for token, idx in _DAY_NAME_LOOKUP.items():
        if re.search(rf"\b{token}\b", q):
            return idx, DAY_NAMES[idx]
    return None


def _try_fast_path(
    question: str,
    profile: dict[str, Any],
    tt_rows: list[dict[str, Any]],
    tt: dict[str, Any],
    exam: dict[str, Any],
) -> tuple[str, str, list[SourceReference]] | None:
    """Handle common schedule, faculty, time-slot & seating questions directly from DB with 0 AI tokens."""
    q_raw = question.lower().strip()
    q = re.sub(r"[^\w\s:.]", " ", q_raw).strip()
    q = re.sub(r"\s+", " ", q)

    tt_refs = [SourceReference(**s) for s in tt["sources"]]
    exam_refs = [SourceReference(**s) for s in exam["sources"]]

    is_seating_query = any(w in q for w in ("seat", "seating", "hall ticket", "srn")) or (
        "exam" in q and any(w in q for w in ("where", "room", "seat", "hall", "which"))
    )
    is_next_class = any(
        p in q
        for p in (
            "next class",
            "next lecture",
            "upcoming class",
            "current class",
            "class right now",
            "ongoing class",
            "next period",
        )
    )

    # 1. Exam seating lookup (strictly SRN-based, never guessed)
    if is_seating_query and not is_next_class:
        if not exam["has_seating"]:
            return (
                f"Exam seating information is currently unavailable for your SRN (`{profile['srn']}`). "
                "Please check back after the university exam seating sheet is published.",
                "unavailable",
                [],
            )
        target_rows = exam["tomorrow"] if "tomorrow" in q else (exam["upcoming"] or exam["all_entries"])
        if "tomorrow" in q and not target_rows:
            return (
                f"No exam seating is scheduled for tomorrow for your SRN (`{profile['srn']}`).",
                "university_records",
                exam_refs,
            )
        lines = [f"Here is the verified exam seating for **{profile['full_name']}** (`{profile['srn']}`):"]
        for row in target_rows[:8]:
            subj = row.get("subject_name") or row.get("exam_name") or "Exam"
            if row.get("subject_code"):
                subj += f" ({row['subject_code']})"
            date_str = row.get("exam_date") or "Date TBA"
            time_str = (
                f"{format_12h(row['start_time'])} – {format_12h(row['end_time'])}"
                if row.get("start_time") and row.get("end_time")
                else (format_12h(row["start_time"]) if row.get("start_time") else "Time TBA")
            )
            room = row.get("room_number") or "Room TBA"
            seat = row.get("seat_number")
            block = f" ({row['block_or_floor']})" if row.get("block_or_floor") else ""
            seat_part = f" | **Seat:** {seat}" if seat else " *(Room allotment)*"
            lines.append(f"- **{subj}** — {date_str} | {time_str} | **Room:** {room}{block}{seat_part}")
        return "\n".join(lines), "university_records", exam_refs

    # 2. Current / next class query
    if is_next_class:
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "unavailable",
                [],
            )
        parts: list[str] = []
        if tt["current_class"]:
            cur = tt["current_class"]
            parts.append(_format_class_block(cur, f"Happening right now ({cur['minutes_remaining']} min remaining):"))
        if tt["next_class"]:
            parts.append(_format_class_block(tt["next_class"], f"Your next class ({tt['next_class_when']}):"))
        elif not tt["current_class"]:
            parts.append(
                f"No upcoming classes were found on the published schedule for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**."
            )
        return "\n\n".join(parts), "university_records", tt_refs

    # 3. Specific time lookup e.g. "What subject do I have at 11 AM?" / "class at 2:15 pm tomorrow"
    target_hhmm = _extract_time_query(q)
    if target_hhmm and any(w in q for w in ("class", "subject", "lecture", "lab", "period", "room", "have", "schedule")):
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "unavailable",
                [],
            )
        day_info = _extract_requested_day(q, tt)
        target_dow, target_label = day_info if day_info else (int(tt.get("today_dow", 0)), f"Today ({tt['today_day_name']})")
        matched = find_class_at_time(tt_rows, target_dow, target_hhmm)
        readable_t = format_12h(target_hhmm)
        if matched:
            return (
                _format_class_block(matched, f"Scheduled on **{target_label}** at **{readable_t}**:"),
                "university_records",
                tt_refs,
            )
        return (
            f"You have no class scheduled at **{readable_t}** on **{target_label}** "
            f"(it may be a break, free period, or non-working day) for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
            "university_records",
            tt_refs,
        )

    # 4. First / last class today or tomorrow
    if any(p in q for p in ("first class", "1st class", "last class")) and any(
        w in q for w in ("today", "tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
    ):
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "unavailable",
                [],
            )
        day_info = _extract_requested_day(q, tt)
        target_dow, target_label = day_info if day_info else (int(tt.get("today_dow", 0)), f"Today ({tt['today_day_name']})")
        day_list = tt["weekly_by_day"].get(DAY_NAMES[target_dow], [])
        if not day_list:
            return (
                f"No classes are scheduled on **{target_label}** for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "university_records",
                tt_refs,
            )
        chosen = day_list[-1] if "last class" in q else day_list[0]
        kind_word = "Last class" if "last class" in q else "First class"
        return (
            _format_class_block(chosen, f"**{kind_word}** on **{target_label}**:"),
            "university_records",
            tt_refs,
        )

    # 5. Today / tomorrow / named weekday / complete timetable view
    explicit_day = _extract_requested_day(q, tt)
    wants_day_schedule = explicit_day is not None and any(
        w in q for w in ("class", "classes", "subject", "subjects", "classroom", "room", "timetable", "schedule", "have")
    )
    wants_full_timetable = any(
        p in q
        for p in (
            "my timetable",
            "complete timetable",
            "full timetable",
            "weekly timetable",
            "section timetable",
            "semester timetable",
            "show timetable",
            "what is my timetable",
            "show my timetable",
        )
    ) or ("timetable" in q and explicit_day is None and not is_seating_query)

    if wants_day_schedule and explicit_day is not None:
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "unavailable",
                [],
            )
        dow, label = explicit_day
        rows = tt["weekly_by_day"].get(DAY_NAMES[dow], [])
        if not rows:
            return (
                f"You have no classes scheduled on **{label}** on your published timetable.",
                "university_records",
                tt_refs,
            )
        lines = [f"**{label} Classes** ({profile['branch']} · Sem {profile['semester']} · {profile['section']}):"]
        for r in rows:
            room = r.get("classroom") or "Room TBA"
            fac = f" — {r['faculty']}" if r.get("faculty") else ""
            lines.append(f"- {format_12h(r['start_time'])} – {format_12h(r['end_time'])}: **{r['subject_name']}** ({room}){fac}")
        return "\n".join(lines), "university_records", tt_refs

    if wants_full_timetable:
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · {profile['section']}**.",
                "unavailable",
                [],
            )
        lines = [f"**Published Timetable — {profile['branch']} · Sem {profile['semester']} · {profile['section']}**"]
        for day_name in DAY_NAMES:
            rows = tt["weekly_by_day"].get(day_name)
            if not rows:
                continue
            lines.append(f"\n**{day_name}**")
            for r in rows:
                room = r.get("classroom") or "Room TBA"
                lines.append(f"- {format_12h(r['start_time'])} – {format_12h(r['end_time'])}: {r['subject_name']} ({room})")
        return "\n".join(lines), "university_records", tt_refs

    return None


def _build_cache_key(profile: dict[str, Any], universal_ctx: dict[str, Any], question: str) -> str:
    doc_sig = ",".join(
        f"{c.get('document_id')}:v{c.get('version_number')}"
        for c in universal_ctx.get("sources", [])
    )
    norm_q = re.sub(r"\s+", " ", question.lower().strip())
    return f"{profile['branch']}|S{profile['semester']}|{profile['section']}|{doc_sig}|{norm_q}"


def answer_question(
    question: str,
    user_id: str,
    profile: dict[str, Any],
    repo: Any,
    ai_engine: GeminiAIEngine,
    settings: Settings,
) -> AskResponse:
    """Answer a student's question: domain guard -> deterministic DB fast path -> universal search -> Gemini."""
    tt_rows = repo.get_active_timetable_for_student(
        branch=profile["branch"],
        semester=int(profile["semester"]),
        section=profile["section"],
    )
    exam_rows = repo.get_active_exam_seating_for_srn(profile["srn"])

    tt_snapshot = compute_timetable_snapshot(tt_rows, tz_name=settings.app_timezone)
    exam_snapshot = compute_exam_seating_snapshot(exam_rows, tz_name=settings.app_timezone)

    known_subjects = {r["subject_name"] for r in tt_rows if r.get("subject_name")} | {
        r["subject_code"] for r in tt_rows if r.get("subject_code")
    }
    guard = evaluate_question_domain(question, known_subjects=known_subjects)
    if guard.category in ("greeting", "off_topic") and guard.reply:
        return AskResponse(
            answer=guard.reply,
            source_type="university_records" if guard.category == "greeting" else "unavailable",
            used_ai=False,
            model_used=None,
            references=[],
            ist_timestamp=tt_snapshot["ist_readable"],
        )

    fast = _try_fast_path(question, profile, tt_rows, tt_snapshot, exam_snapshot)
    if fast is not None:
        answer_text, source_type, refs = fast
        return AskResponse(
            answer=answer_text,
            source_type=source_type,  # type: ignore[arg-type]
            used_ai=False,
            model_used=None,
            references=refs,
            ist_timestamp=tt_snapshot["ist_readable"],
        )

    # Retrieve relevant chunks & structured JSONB records when repository supports universal search
    universal_ctx: dict[str, Any] = {"records": [], "chunks": [], "sources": [], "conflicts": []}
    if hasattr(repo, "search_universal_context"):
        universal_ctx = repo.search_universal_context(
            query=question,
            branch=profile["branch"],
            semester=int(profile["semester"]),
            section=profile["section"],
        )

    # Check deterministic Academic Calendar fast path before spending Gemini tokens
    q_low = question.lower()
    cal_recs = [r for r in universal_ctx.get("records", []) if r.get("record_type") == "academic_calendar"]
    if cal_recs and any(
        k in q_low
        for k in (
            "academic calendar",
            "holiday",
            "holidays",
            "commencement",
            "semester start",
            "last working day",
            "vacation",
            "reopening",
        )
    ):
        lines = [f"**Published Academic Calendar Events** ({profile['branch']} · Sem {profile['semester']}):"]
        cal_refs: list[SourceReference] = []
        seen_doc: set[str] = set()
        for r in cal_recs[:10]:
            dt = r.get("event_date") or "Date TBA"
            det = r.get("details") or {}
            ev_type = str(det.get("event_type") or "academic").upper() if isinstance(det, dict) else "ACADEMIC"
            lines.append(f"- **{dt}** [{ev_type}] — {r.get('title')}")
            did = str(r.get("document_id") or "")
            if did and did not in seen_doc:
                seen_doc.add(did)
                cal_refs.append(
                    SourceReference(
                        document_id=did,
                        title=r.get("document_title") or "Academic Calendar",
                        doc_category="academic_calendar",
                        version_number=int(r.get("version_number") or 1),
                        source_location=f"Row {r['source_row']}" if r.get("source_row") else None,
                    )
                )
        return AskResponse(
            answer="\n".join(lines),
            source_type="university_records",
            used_ai=False,
            model_used=None,
            references=cal_refs,
            ist_timestamp=tt_snapshot["ist_readable"],
        )

    # Check if student explicitly asks about uploaded university docs/schedules/holidays when DB has nothing matching
    asks_for_doc_facts = any(
        w in q_low
        for w in (
            "uploaded",
            "document",
            "notice",
            "circular",
            "holiday",
            "calendar",
            "exam",
            "seating",
            "assignment",
            "question bank",
            "attendance",
            "faculty",
            "syllabus",
        )
    )
    if asks_for_doc_facts and not universal_ctx["chunks"] and not universal_ctx["records"] and not tt_rows and not exam_rows:
        return AskResponse(
            answer=(
                "No published university documents or records match that request yet for "
                f"**{profile['branch']} · Sem {profile['semester']} · {profile['section']}**. "
                "Please check back once your administrator uploads and publishes the relevant document."
            ),
            source_type="unavailable",
            used_ai=False,
            model_used=None,
            references=[],
            ist_timestamp=tt_snapshot["ist_readable"],
        )

    # Safe TTL cache lookup for non-time-sensitive universal questions
    cache_key = _build_cache_key(profile, universal_ctx, question)
    now_ts = time.monotonic()
    cached = _AI_RESPONSE_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1].model_copy(update={"ist_timestamp": tt_snapshot["ist_readable"]})

    ai_result = ai_engine.answer_student_question(
        question=question,
        student_profile=profile,
        timetable_context=tt_snapshot,
        seating_context=exam_snapshot,
        universal_context=universal_ctx,
    )
    repo.log_ai_usage(
        user_id=user_id,
        feature="student_qa",
        model=ai_result.model_used,
        input_tokens=ai_result.input_tokens,
        output_tokens=ai_result.output_tokens,
        estimated_cost_usd=ai_result.estimated_cost_usd,
        latency_ms=ai_result.latency_ms,
    )

    seen_refs: dict[str, SourceReference] = {}
    for s in tt_snapshot["sources"] + exam_snapshot["sources"] + universal_ctx.get("sources", []):
        key = f"{s.get('document_id')}:{s.get('version_number')}:{s.get('source_location') or ''}"
        if key not in seen_refs:
            seen_refs[key] = SourceReference(**s)

    combined_refs = list(seen_refs.values())
    resp = AskResponse(
        answer=ai_result.data,
        source_type="hybrid" if combined_refs else "general_knowledge",
        used_ai=True,
        model_used=ai_result.model_used,
        references=combined_refs,
        ist_timestamp=tt_snapshot["ist_readable"],
    )
    if len(_AI_RESPONSE_CACHE) >= _CACHE_MAX_ITEMS:
        _AI_RESPONSE_CACHE.clear()
    _AI_RESPONSE_CACHE[cache_key] = (now_ts, resp)
    return resp
