"""Zero-token deterministic fast path and Gemini-backed grounded Q&A service."""

from __future__ import annotations

import re
from typing import Any

from app.config import Settings
from app.models import AskResponse, SourceReference
from app.services.ai_engine import GeminiAIEngine
from app.services.schedule_engine import (
    DAY_NAMES,
    compute_exam_seating_snapshot,
    compute_timetable_snapshot,
    format_12h,
)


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


def _try_fast_path(
    question: str,
    profile: dict[str, Any],
    tt: dict[str, Any],
    exam: dict[str, Any],
) -> tuple[str, str, list[SourceReference]] | None:
    """Handle common schedule & seating questions directly from PostgreSQL with 0 AI tokens."""
    q = re.sub(r"[^\w\s]", " ", question.lower()).strip()
    q = re.sub(r"\s+", " ", q)

    tt_refs = [SourceReference(**s) for s in tt["sources"]]
    exam_refs = [SourceReference(**s) for s in exam["sources"]]

    is_exam_query = any(w in q for w in ("exam", "seat", "seating", "hall", "srn"))
    is_next_class = any(
        p in q for p in ("next class", "next lecture", "upcoming class", "current class", "class right now", "ongoing class")
    )
    is_today_tomorrow = (
        ("tomorrow" in q and any(w in q for w in ("class", "classroom", "room", "timetable", "schedule")))
        or q in ("today classes", "todays classes", "today schedule", "what is my timetable", "my timetable", "show timetable", "show my timetable")
    )

    # 1. Exam seating lookup (strictly SRN-based, never guessed)
    if is_exam_query and not is_next_class:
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
        for row in target_rows[:6]:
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
            seat = row.get("seat_number") or "Seat TBA"
            block = f" ({row['block_or_floor']})" if row.get("block_or_floor") else ""
            lines.append(f"- **{subj}** — {date_str} | {time_str} | **Room:** {room}{block} | **Seat:** {seat}")
        return "\n".join(lines), "university_records", exam_refs

    # 2. Current / next class query
    if is_next_class:
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · Sec {profile['section']}**.",
                "unavailable",
                [],
            )
        parts: list[str] = []
        if tt["current_class"]:
            cur = tt["current_class"]
            parts.append(
                _format_class_block(
                    cur,
                    f"Happening right now ({cur['minutes_remaining']} min remaining):",
                )
            )
        if tt["next_class"]:
            header = f"Your next class ({tt['next_class_when']}):"
            parts.append(_format_class_block(tt["next_class"], header))
        elif not tt["current_class"]:
            parts.append(
                f"No upcoming classes were found on the published schedule for **{profile['branch']} · Sem {profile['semester']} · Sec {profile['section']}**."
            )
        return "\n\n".join(parts), "university_records", tt_refs

    # 3. Tomorrow or full timetable view
    if is_today_tomorrow:
        if not tt["has_timetable"]:
            return (
                f"No published timetable is available yet for **{profile['branch']} · Sem {profile['semester']} · Sec {profile['section']}**.",
                "unavailable",
                [],
            )
        if "tomorrow" in q:
            rows = tt["tomorrow_classes"]
            dname = tt["tomorrow_day_name"]
            if not rows:
                return (
                    f"You have no classes scheduled for tomorrow (**{dname}**) on the published timetable.",
                    "university_records",
                    tt_refs,
                )
            lines = [f"**{dname}'s Classes** ({profile['branch']} · Sem {profile['semester']} · Sec {profile['section']}):"]
            for r in rows:
                room = r.get("classroom") or "Room TBA"
                lines.append(f"- {format_12h(r['start_time'])} – {format_12h(r['end_time'])}: **{r['subject_name']}** ({room})")
            return "\n".join(lines), "university_records", tt_refs

        if "timetable" in q or "schedule" in q:
            lines = [f"**Published Timetable — {profile['branch']} · Sem {profile['semester']} · Sec {profile['section']}**"]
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


def answer_question(
    question: str,
    user_id: str,
    profile: dict[str, Any],
    repo: Any,
    ai_engine: GeminiAIEngine,
    settings: Settings,
) -> AskResponse:
    """Answer a student's question using zero-token deterministic path first, then grounded Gemini."""
    tt_rows = repo.get_active_timetable_for_student(
        branch=profile["branch"],
        semester=int(profile["semester"]),
        section=profile["section"],
    )
    exam_rows = repo.get_active_exam_seating_for_srn(profile["srn"])

    tt_snapshot = compute_timetable_snapshot(tt_rows, tz_name=settings.app_timezone)
    exam_snapshot = compute_exam_seating_snapshot(exam_rows, tz_name=settings.app_timezone)

    fast = _try_fast_path(question, profile, tt_snapshot, exam_snapshot)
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

    ai_result = ai_engine.answer_student_question(
        question=question,
        student_profile=profile,
        timetable_context=tt_snapshot,
        seating_context=exam_snapshot,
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

    combined_refs = [SourceReference(**s) for s in (tt_snapshot["sources"] + exam_snapshot["sources"])]
    return AskResponse(
        answer=ai_result.data,
        source_type="hybrid" if combined_refs else "general_knowledge",
        used_ai=True,
        model_used=ai_result.model_used,
        references=combined_refs,
        ist_timestamp=tt_snapshot["ist_readable"],
    )
