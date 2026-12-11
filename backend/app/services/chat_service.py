"""Zero-token deterministic fast path, domain guard, TTL cache, and grounded Gemini Q&A."""

from __future__ import annotations

from datetime import date
import re
import time
from typing import Any

from app.config import Settings, canonicalize_branch, canonicalize_section
from app.models import AskResponse, SourceReference
from app.services.ai_engine import GeminiAIEngine, normalize_hhmm
from app.services.domain_guard import OFF_TOPIC_POLITE_REPLY, evaluate_question_domain
from app.services.schedule_engine import (
    DAY_NAMES,
    compute_exam_seating_snapshot,
    compute_timetable_snapshot,
    find_class_at_time,
    format_12h,
    get_ist_now,
    resolve_requested_calendar_date,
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


_TYPO_SHORTHAND_MAP: tuple[tuple[str, str], ...] = (
    (r"\b(tommor|tomor|tomo|tmrw|tmr|tmw|tomrw|tommorow|tomorow|2moro|2mrw)\b", "tomorrow"),
    (r"\b(tdy|tday|2day|tody)\b", "today"),
    (r"\b(yest|yday|yestrday)\b", "yesterday"),
    (r"\b(seatng|seatin|seting|siting)\b", "seating"),
    (r"\b(timtable|time table|tmetable|ttable|timetabl|tt)\b", "timetable"),
    (r"\b(syllbus|sylabus|syallbus|syllabys)\b", "syllabus"),
    (r"\b(procter|proctar|proctorr|prctor)\b", "proctor"),
    (r"\b(holliday|holidyas|holidy|holday)\b", "holiday"),
    (r"\b(attndance|attendence|atendance|attnd)\b", "attendance"),
    (r"\b(fess|feess)\b", "fees"),
    (r"\bexms\b", "exams"),
    (r"\bexm\b", "exam"),
    (r"\bnxt\b", "next"),
    (r"\b(cls|clss)\b", "class"),
    (r"\b(claess|clases|classs)\b", "classes"),
    (r"\brm\b", "room"),
    (r"\bcalender\b", "calendar"),
    (r"\bschdule\b", "schedule"),
    (r"\bnotcie\b", "notice"),
    (r"\bciruclar\b", "circular"),
)


def _normalize_student_question(question: str) -> str:
    """Fix common student typos and chat shorthand cleanly before domain & fast-path checks."""
    text = re.sub(r"\s+", " ", (question or "").strip())
    for pat, repl in _TYPO_SHORTHAND_MAP:
        text = re.sub(pat, repl, text, flags=re.IGNORECASE)
    return text


def _expand_subject_nicknames(q_norm: str, tt_rows: list[dict[str, Any]]) -> str:
    """Append matching full subject names from the student's timetable for shorthand acronyms like 'DBMS' or 'OS'."""
    low = q_norm.lower()
    skip = {"and", "of", "for", "in", "with", "to", "the", "lab", "laboratory", "using"}
    extra_terms: list[str] = []
    seen_subjects: set[str] = set()
    for row in tt_rows:
        subj = str(row.get("subject_name") or "").strip()
        if not subj or subj.lower() in seen_subjects:
            continue
        seen_subjects.add(subj.lower())
        if subj.lower() in low:
            continue
        words = [w for w in re.findall(r"[a-z]+", subj.lower()) if w not in skip]
        if len(words) >= 2:
            acronym = "".join(w[0] for w in words)
            if len(acronym) >= 2 and re.search(rf"\b{re.escape(acronym)}\b", low):
                extra_terms.append(subj)
    if extra_terms:
        return f"{q_norm} ({' '.join(extra_terms[:3])})"
    return q_norm


def _detect_doc_category_hints(q_norm: str, catalog: dict[str, Any] | None = None) -> list[str]:
    """Identify likely university document categories from baseline signals AND live published catalog topics."""
    low = q_norm.lower()
    hints: list[str] = []
    if any(k in low for k in ("proctor", "mentor", "mentee", "pwm", "advisor")):
        hints.extend(["proctor_directory", "faculty_info"])
    if any(k in low for k in ("faculty", "professor", "teacher", "sir", "madam", "hod", "cabin", "office")):
        hints.extend(["faculty_info", "proctor_directory"])
    if any(k in low for k in ("fee", "fees", "tuition", "dues", "pending", "scholarship", "challan", "receipt", "fine", "hostel")):
        hints.extend(["fee_rules", "notice", "circular"])
    if any(k in low for k in ("holiday", "holidays", "working day", "vacation", "calendar", "commencement", "reopening", "last working")):
        hints.extend(["academic_calendar", "notice"])
    if any(k in low for k in ("exam", "exams", "ia", "cie", "see", "hall ticket", "revaluation", "backlog", "seat", "seating")):
        hints.extend(["exam_document", "exam_seating", "exam_timetable", "notice"])
    if any(k in low for k in ("syllabus", "module", "unit", "credits")):
        hints.append("syllabus")
    if any(k in low for k in ("notice", "circular", "rules", "ordinance", "regulation", "bonafide")):
        hints.extend(["notice", "circular", "rules"])
    if any(k in low for k in ("notes", "question bank", "assignment", "submission", "important questions")):
        hints.extend(["subject_notes", "question_bank", "assignment"])

    # Auto-learn category boosts dynamically from ANY published category/title/search cues in Neon DB
    cat_docs = (catalog or {}).get("category_docs") or {}
    if cat_docs:
        skip_toks = {
            "what", "when", "where", "which", "whom", "whose", "will", "have", "does",
            "show", "tell", "give", "about", "today", "tomorrow", "yesterday", "please",
            "from", "with", "this", "that", "your", "their", "details", "info", "list",
        }
        q_tokens = [t for t in re.findall(r"[a-z0-9]{3,}", low) if t not in skip_toks]
        for cat_slug, text_blob in cat_docs.items():
            cat_words = f"{cat_slug.replace('_', ' ')} {text_blob}".lower()
            if any(re.search(rf"\b{re.escape(tok)}\b", cat_words) for tok in q_tokens):
                hints.append(cat_slug)

    return list(dict.fromkeys(hints))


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

    has_non_seating_topic = any(
        w in q for w in ("fee", "fees", "dues", "pending", "challan", "scholarship", "hostel", "attendance", "marks", "cgpa", "sgpa", "proctor", "mentor")
    )
    is_seating_query = any(w in q for w in ("seat", "seating", "hall ticket")) or (
        "srn" in q and not has_non_seating_topic
    ) or (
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

    # 1. Exam seating lookup (strictly SRN-based, date-filtered, never guessed)
    if is_seating_query and not is_next_class:
        if not exam["has_seating"]:
            return (
                f"Exam seating information is currently unavailable for your SRN (`{profile['srn']}`). "
                "Please check back after the university exam seating sheet is published.",
                "unavailable",
                [],
            )
        date_req = resolve_requested_calendar_date(q)
        if date_req is not None:
            target_date, target_label = date_req
            target_iso = target_date.isoformat()
            target_rows = list(exam.get("by_date", {}).get(target_iso, []))
        else:
            target_label = ""
            target_iso = ""
            target_rows = list(exam["upcoming"] or exam["all_entries"])

        # Narrow by named subject/code if query mentions one present in seating rows
        query_words = {w for w in re.findall(r"[a-z0-9]{3,}", q) if w not in {"exam", "exams", "seat", "seating", "room", "hall", "where", "today", "tomorrow", "yesterday", "what", "which", "this", "next", "with", "from"}}
        if target_rows and query_words:
            subj_filtered = [
                r
                for r in target_rows
                if any(
                    w in f"{r.get('subject_name') or ''} {r.get('subject_code') or ''} {r.get('exam_name') or ''}".lower()
                    for w in query_words
                )
            ]
            if subj_filtered:
                target_rows = subj_filtered

        if date_req is not None and not target_rows:
            msg = f"No exam seating is scheduled for **{target_label}** (`{target_iso}`) for your SRN (`{profile['srn']}`)."
            other_dates = sorted(
                {str(r.get("exam_date")) for r in exam.get("upcoming", []) if r.get("exam_date") and str(r.get("exam_date")) != target_iso}
            )
            if other_dates:
                msg += f"\n\nYour upcoming scheduled exam date(s) on file: {', '.join(other_dates[:3])}."
            return msg, "university_records", exam_refs

        header_suffix = f" ({target_label})" if date_req is not None else ""
        lines = [f"Here is the verified exam seating for **{profile['full_name']}** (`{profile['srn']}`){header_suffix}:"]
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


def _try_private_student_records_fast_path(
    q_norm: str,
    profile: dict[str, Any],
    student_rows: list[dict[str, Any]],
) -> tuple[str, str, list[SourceReference]] | None:
    """Answer strictly SRN-locked personal student records (fees, attendance, marks, or ANY new SRN sheet) from student_records."""
    if not student_rows:
        return None
    low = q_norm.lower()
    is_policy_only = any(w in low for w in ("rule", "rules", "policy", "guideline", "guidelines", "eligibility")) and "my " not in low and "pending" not in low
    if is_policy_only:
        return None

    matched = _filter_matching_student_records(q_norm, student_rows)
    if not matched and _is_overview_personal_records_query(q_norm):
        matched = student_rows
    if not matched:
        return None

    q_focus_toks = {
        t for t in re.findall(r"[a-z0-9]{2,}", q_norm.lower()) if t not in _GENERIC_QUERY_STOPWORDS
    }
    lines = [f"Verified personal record(s) for **{profile['full_name']}** (`{profile['srn']}`):"]
    refs: list[SourceReference] = []
    seen_doc: set[str] = set()
    for r in matched[:6]:
        cat = str(r.get("record_category") or "student_record").replace("_", " ").title()
        parts: list[str] = []
        if r.get("title"):
            parts.append(str(r["title"]))
        if r.get("status_value"):
            parts.append(f"**Status:** {r['status_value']}")
        if r.get("amount_or_metric"):
            parts.append(f"**Amount / Metric:** {r['amount_or_metric']}")
        if r.get("as_of_date"):
            parts.append(f"**As of:** {r['as_of_date']}")
        details = r.get("data") or r.get("details") or {}
        extra_pairs: list[tuple[str, str, int]] = []
        if isinstance(details, dict):
            for k, v in details.items():
                if v in (None, "", "None") or k.lower() in {"srn", "usn"}:
                    continue
                k_clean = k.replace("_", " ").strip()
                k_disp = k_clean.upper() if len(k_clean) <= 5 and k_clean.isalpha() else k_clean.title()
                v_str = str(v).strip()
                kv_low = f"{k_clean} {v_str}".lower()
                # Prioritize asked fields (e.g. SGPA, 25CS304, Result) right at the top
                priority = 1 if any(qt in kv_low for qt in q_focus_toks) else 0
                extra_pairs.append((k_disp, v_str, priority))
        extra_pairs.sort(key=lambda item: item[2], reverse=True)
        formatted_fields = [
            f"**{k_d}:** {v_s}" if pri else f"{k_d}: {v_s}"
            for k_d, v_s, pri in extra_pairs[:30]
        ]

        header_line = f"- **{cat}** — " + (" · ".join(parts) if parts else "Record on file")
        if len(formatted_fields) >= 5:
            lines.append(header_line)
            lines.append("  " + " | ".join(formatted_fields))
        else:
            if formatted_fields:
                header_line += " · " + " | ".join(formatted_fields)
            lines.append(header_line)
        did = str(r.get("document_id") or "")
        if did and did not in seen_doc:
            seen_doc.add(did)
            loc_parts = []
            if r.get("source_sheet"):
                loc_parts.append(f"Sheet {r['source_sheet']}")
            if r.get("source_row"):
                loc_parts.append(f"Row {r['source_row']}")
            refs.append(
                SourceReference(
                    document_id=did,
                    title=r.get("document_title") or "Student Record Sheet",
                    doc_category=str(r.get("doc_category") or "fee_rules"),
                    version_number=int(r.get("version_number") or 1),
                    source_location=", ".join(loc_parts) if loc_parts else None,
                )
            )
    return "\n".join(lines), "university_records", refs


_RULE_QUERY_STOPWORDS: frozenset[str] = frozenset({
    "what", "when", "where", "which", "whom", "whose", "who", "how", "much", "many",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did", "can",
    "could", "would", "should", "will", "the", "a", "an", "my", "our", "your", "me",
    "in", "on", "at", "for", "of", "to", "by", "with", "from", "about", "and", "or",
    "this", "that", "these", "those", "tell", "show", "give", "find", "check", "get",
    "please", "hey", "hi", "hello", "university", "college", "snpsu", "saptha",
    "detail", "details", "info", "information", "record", "records", "leave", "leaves",
    "say", "says", "held", "having", "have", "has", "does",
})

_RULE_INTENT_NOISE: frozenset[str] = frozenset({
    "teaches", "teach", "teaching", "taking", "lecture", "class", "classes", "subject",
    "subjects", "course", "courses", "time", "timing", "timings", "schedule", "date",
    "dates", "location", "code", "contact", "phone", "number", "email", "mail", "room",
    "classroom", "office", "cabin",
})

_INTERNAL_CARD_KEYS: frozenset[str] = frozenset({
    "extraction_method", "entities", "raw_fields", "attribute", "value", "fact", "heading",
})


def _stem_rule_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and not tok.endswith(("sses", "ches", "shes")):
        return tok[:-1] if tok.endswith("ees") else tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us")):
        return tok[:-1]
    return tok


def _detect_rule_intent(q_low: str) -> str:
    if re.search(r"\b(contact|phone|mobile|email|mail|call|reach)\b", q_low):
        return "contact"
    if re.search(r"\b(where|classroom|room|hall|lab|cabin|office|location|block|floor|boarding)\b", q_low):
        return "where"
    if re.search(r"\b(how much|amount|fee|fees|cost|fine|deposit|price|charges|rs|inr)\b", q_low):
        return "how_much"
    if re.search(r"\b(subject code|course code|code)\b", q_low):
        return "code"
    if re.search(r"\b(who|teaches|teach|faculty|teacher|professor|lecturer|advisor|proctor)\b", q_low):
        return "who"
    if re.search(r"\b(when|time|timing|schedule|leave|leaves|pickup|start|end|deadline|last date|refund)\b", q_low):
        return "when"
    if re.search(r"\b(rule|rules|instruction|instructions|guideline|guidelines)\b", q_low):
        return "rules"
    return "lookup"


def _fields_from_universal_record(r: dict[str, Any]) -> list[dict[str, str]]:
    det = r.get("details") if isinstance(r.get("details"), dict) else {}
    fields: list[dict[str, str]] = []
    if det.get("attribute") is not None and det.get("value") is not None and str(det.get("value")).strip():
        return [{"label": str(det["attribute"]).strip(), "value": str(det["value"]).strip()}]
    if det.get("fact") and not any(k not in _INTERNAL_CARD_KEYS for k in det.keys()):
        return [{"label": "Fact", "value": str(det["fact"]).strip()}]
    for k, v in det.items():
        if str(k) in _INTERNAL_CARD_KEYS or v is None or isinstance(v, (dict, list)):
            continue
        sv = " ".join(str(v).split()).strip()
        if not sv:
            continue
        label = str(k).replace("_", " ").title() if "_" in str(k) else str(k).strip()
        fields.append({"label": label, "value": sv})
    return fields


def _section_matches_profile(raw_sec: Any, raw_branch: Any, stu_branch: str, stu_sec: str, stu_srn: str, hay_upper: str) -> tuple[bool, int]:
    """Ensure section/branch scoped cards never leak another section or branch."""
    if stu_srn and stu_srn in hay_upper:
        return True, 3
    if raw_sec:
        assigned_norm = re.sub(r"[^A-Z0-9]", "", canonicalize_section(str(raw_sec), branch=str(raw_branch or stu_branch)).upper())
        stu_sec_norm = re.sub(r"[^A-Z0-9]", "", canonicalize_section(stu_sec, branch=stu_branch).upper())
        if assigned_norm and stu_sec_norm:
            if stu_sec_norm == assigned_norm or stu_sec_norm in assigned_norm:
                return True, 2
            return False, -1
    if raw_branch and stu_branch:
        if canonicalize_branch(str(raw_branch)).lower() != canonicalize_branch(stu_branch).lower():
            return False, -1
        return True, 1
    return True, 0


def _try_universal_structured_fast_path(
    q_norm: str,
    profile: dict[str, Any],
    universal_ctx: dict[str, Any],
    tz_name: str,
) -> tuple[str, str, list[SourceReference]] | None:
    """Generic Academic Calendar date calculator + Unified Universal Auto Rule Card Engine (0 AI tokens)."""
    q_low = q_norm.lower()
    records = universal_ctx.get("records", [])

    def _ref_from_values(
        doc_id: str,
        doc_title: str,
        doc_cat: str,
        ver_num: int = 1,
        source_sheet: str | None = None,
        source_page: int | None = None,
        source_row: int | None = None,
    ) -> SourceReference:
        loc_parts = []
        if source_sheet:
            loc_parts.append(f"Sheet {source_sheet}")
        if source_page:
            loc_parts.append(f"Page {source_page}")
        if source_row:
            loc_parts.append(f"Row {source_row}")
        return SourceReference(
            document_id=doc_id,
            title=doc_title,
            doc_category=doc_cat,
            version_number=ver_num,
            source_location=", ".join(loc_parts) if loc_parts else None,
        )

    # 1. Generic Academic Calendar Date Calculator (IST today / tomorrow / holiday queries)
    cal_recs = [r for r in records if r.get("record_type") == "academic_calendar"]
    if cal_recs and any(
        k in q_low
        for k in (
            "academic calendar",
            "holiday",
            "holidays",
            "working day",
            "commencement",
            "semester start",
            "last working day",
            "vacation",
            "reopening",
        )
    ):
        date_req = resolve_requested_calendar_date(q_norm, tz_name=tz_name)
        cal_refs: list[SourceReference] = []
        seen_doc: set[str] = set()
        for r in cal_recs:
            did = str(r.get("document_id") or "")
            if did and did not in seen_doc:
                seen_doc.add(did)
                cal_refs.append(
                    _ref_from_values(
                        did,
                        r.get("document_title") or "Academic Calendar",
                        str(r.get("record_type") or "academic_calendar"),
                        int(r.get("version_number") or 1),
                        r.get("source_sheet"),
                        r.get("source_page"),
                        r.get("source_row"),
                    )
                )

        if date_req is not None:
            target_iso = date_req[0].isoformat()
            on_date = [r for r in cal_recs if str(r.get("event_date") or "") == target_iso]
            if on_date:
                lines = [f"**Academic Calendar Event on {date_req[1]}** (`{target_iso}`):"]
                for r in on_date[:5]:
                    det = r.get("details") or {}
                    ev_type = str(det.get("event_type") or "academic").upper() if isinstance(det, dict) else "ACADEMIC"
                    lines.append(f"- **{target_iso}** [{ev_type}] — {r.get('title')}")
                return "\n".join(lines), "university_records", cal_refs
            if any(r.get("event_date") for r in cal_recs):
                lines = [
                    f"No holiday or special academic calendar event is listed for **{date_req[1]}** (`{target_iso}`) on the published calendar."
                ]
                for r in cal_recs[:4]:
                    dt = r.get("event_date") or "Date TBA"
                    lines.append(f"- Nearby/Published Event: **{dt}** — {r.get('title')}")
                return "\n".join(lines), "university_records", cal_refs

        lines = [f"**Published Academic Calendar Events** ({profile['branch']} · Sem {profile['semester']}):"]
        for r in cal_recs[:10]:
            dt = r.get("event_date") or "Date TBA"
            det = r.get("details") or {}
            ev_type = str(det.get("event_type") or "academic").upper() if isinstance(det, dict) else "ACADEMIC"
            lines.append(f"- **{dt}** [{ev_type}] — {r.get('title')}")
        return "\n".join(lines), "university_records", cal_refs

    # 2. Unified Universal Auto Rule Card Engine (replaces all hardcoded per-topic formatters)
    is_open_ended = bool(
        re.search(
            r"\b(summarize|summary|explain|compare|difference|overview|describe|elaborate|prepare|tips|why)\b",
            q_low,
        )
        or "how do i" in q_low
    )
    if is_open_ended or universal_ctx.get("conflicts"):
        return None

    raw_q_toks = [t for t in re.findall(r"[a-z0-9]{2,}", q_low) if t not in _RULE_QUERY_STOPWORDS]
    focus_toks = [t for t in raw_q_toks if t not in _RULE_INTENT_NOISE] or raw_q_toks
    if not focus_toks:
        return None
    focus_stems = {_stem_rule_token(t) for t in focus_toks}
    q_intent = _detect_rule_intent(q_low)

    stu_branch = str(profile.get("branch") or "")
    stu_sec = str(profile.get("section") or "")
    stu_srn = str(profile.get("srn") or "").upper()
    records_by_id = {str(r.get("id")): r for r in records if r.get("id")}

    # Collect normalized candidates from indexed Rule Cards + live structured records
    candidates: list[dict[str, Any]] = []
    seen_card_keys: set[str] = set()

    for h in universal_ctx.get("search_hits") or []:
        spec = h.get("rule_spec") if isinstance(h.get("rule_spec"), dict) else {}
        eng = str(spec.get("engine") or "")
        hint_t = str(h.get("answer_hint_type") or "")
        if eng in ("timetable_clock", "exam_seating", "private_srn_locker") or hint_t in ("student_record", "exam_seating"):
            continue
        doc_cat = str(h.get("doc_category") or spec.get("record_type") or "")
        if doc_cat in ("syllabus", "subject_notes", "question_bank") and not spec.get("fields"):
            continue
        rid = str(h.get("target_record_id") or "")
        live_rec = records_by_id.get(rid) if rid else None
        if not spec and not live_rec:
            continue

        # Always overlay freshest live record values when target_record_id exists
        if live_rec is not None:
            det = live_rec.get("details") if isinstance(live_rec.get("details"), dict) else {}
            fields = _fields_from_universal_record(live_rec)
            card_title = str(live_rec.get("title") or spec.get("record_title") or h.get("document_title") or "University Record").strip()
            rec_type = str(live_rec.get("record_type") or doc_cat or "general")
            summary = str(live_rec.get("summary_text") or spec.get("summary") or "").strip()
            raw_sec = det.get("assigned_sections") or det.get("assigned_section") or live_rec.get("section") or h.get("section")
            raw_br = det.get("department") or live_rec.get("branch") or h.get("branch")
            ev_date = live_rec.get("event_date") or spec.get("event_date")
            doc_id = str(live_rec.get("document_id") or h.get("document_id") or "")
            doc_title = str(live_rec.get("document_title") or h.get("document_title") or "University Document")
            ver_num = int(live_rec.get("version_number") or h.get("version_number") or 1)
            src_sheet = live_rec.get("source_sheet")
            src_page = live_rec.get("source_page")
            src_row = live_rec.get("source_row")
        else:
            fields = list(spec.get("fields") or [])
            if not fields and not spec.get("schedule_slots") and not spec.get("faculty") and not spec.get("classrooms"):
                continue
            card_title = str(spec.get("record_title") or spec.get("subject_name") or h.get("document_title") or "University Record").strip()
            rec_type = str(spec.get("record_type") or doc_cat or "general")
            summary = str(spec.get("summary") or "").strip()
            raw_sec = spec.get("section") or h.get("section")
            raw_br = spec.get("branch") or h.get("branch")
            ev_date = spec.get("event_date")
            doc_id = str(h.get("document_id") or "")
            doc_title = str(spec.get("doc_title") or h.get("document_title") or "University Document")
            ver_num = int(h.get("version_number") or 1)
            src_sheet = None
            src_page = None
            src_row = None

        hay_str = " ".join([
            card_title,
            doc_title,
            summary,
            rec_type.replace("_", " "),
            str(h.get("question_text") or ""),
            str(h.get("keywords_text") or ""),
            " ".join(str(x) for x in (spec.get("entity_terms") or [])),
            " ".join(f"{f.get('label', '')} {f.get('value', '')}" for f in fields),
            str(spec.get("subject_name") or ""),
            str(spec.get("subject_code") or ""),
            str(spec.get("faculty") or ""),
            str(spec.get("classrooms") or ""),
        ])
        sec_ok, sec_bonus = _section_matches_profile(raw_sec, raw_br, stu_branch, stu_sec, stu_srn, hay_str.upper())
        if not sec_ok:
            continue

        cand_key = rid or f"{doc_id}:{rec_type}:{card_title.lower()}:{spec.get('sub_intent') or ''}"
        if cand_key in seen_card_keys:
            continue
        seen_card_keys.add(cand_key)

        candidates.append({
            "card_key": rid or f"{doc_id}:{rec_type}:{card_title.lower()}",
            "rec_type": rec_type,
            "card_title": card_title,
            "doc_id": doc_id,
            "doc_title": doc_title,
            "ver_num": ver_num,
            "doc_cat": doc_cat or rec_type,
            "fields": fields,
            "summary": summary,
            "event_date": str(ev_date) if ev_date else None,
            "spec": spec,
            "hay_low": hay_str.lower(),
            "sec_bonus": sec_bonus,
            "hit_score": float(h.get("score") or 0.0),
            "src_sheet": src_sheet,
            "src_page": src_page,
            "src_row": src_row,
        })

    # Backward-compatible live records fallback when an older published record lacked rule_spec
    for r in records:
        rid = str(r.get("id") or "")
        rtype = str(r.get("record_type") or "")
        dcat = str(r.get("doc_category") or rtype or "")
        if rtype == "academic_calendar" or dcat in ("syllabus", "subject_notes", "question_bank"):
            continue
        if rid and rid in seen_card_keys:
            continue
        fields = _fields_from_universal_record(r)
        if not fields and not r.get("summary_text"):
            continue
        det = r.get("details") if isinstance(r.get("details"), dict) else {}
        card_title = str(r.get("title") or "Record").strip()
        hay_str = f"{card_title} {r.get('summary_text') or ''} {r.get('document_title') or ''} {rtype.replace('_', ' ')} {det}"
        raw_sec = det.get("assigned_sections") or det.get("assigned_section") or r.get("section")
        raw_br = det.get("department") or r.get("branch")
        sec_ok, sec_bonus = _section_matches_profile(raw_sec, raw_br, stu_branch, stu_sec, stu_srn, hay_str.upper())
        if not sec_ok:
            continue
        seen_card_keys.add(rid or card_title.lower())
        candidates.append({
            "card_key": rid or card_title.lower(),
            "rec_type": rtype,
            "card_title": card_title,
            "doc_id": str(r.get("document_id") or ""),
            "doc_title": str(r.get("document_title") or "University Document"),
            "ver_num": int(r.get("version_number") or 1),
            "doc_cat": dcat,
            "fields": fields,
            "summary": str(r.get("summary_text") or "").strip(),
            "event_date": str(r.get("event_date") or "") or None,
            "spec": {"intent": _detect_rule_intent(hay_str.lower())},
            "hay_low": hay_str.lower(),
            "sec_bonus": sec_bonus,
            "hit_score": 0.0,
            "src_sheet": r.get("source_sheet"),
            "src_page": r.get("source_page"),
            "src_row": r.get("source_row"),
        })

    scored_cards: list[tuple[float, int, dict[str, Any]]] = []
    for c in candidates:
        spec = c["spec"]
        if c["rec_type"] == "timetable_subject":
            if q_intent == "who" and not spec.get("faculty"):
                continue
            if q_intent == "where" and not spec.get("classrooms"):
                continue
            if q_intent == "when" and not spec.get("schedule_slots"):
                continue
            if q_intent == "code" and not spec.get("subject_code"):
                continue
        hay_toks = set(re.findall(r"[a-z0-9]{2,}", c["hay_low"]))
        hay_stems = {_stem_rule_token(t) for t in hay_toks}
        matched = sum(1 for st in focus_stems if st in hay_stems)
        cov = matched / max(1, len(focus_stems))
        # Strict precision guard: every 1-token focus query must match cleanly; multi-token needs >= 65% coverage
        if len(focus_stems) == 1 and matched < 1:
            continue
        if len(focus_stems) >= 2 and (matched == 0 or cov < 0.65):
            continue
        intent_bonus = 0.0
        if spec.get("sub_intent") == q_intent:
            intent_bonus = 1.6
        elif spec.get("intent") == q_intent:
            intent_bonus = 0.9
        # Give higher weight to record/title entity matches so unrelated noise words never outrank
        core_low = " ".join([
            c["card_title"],
            str(spec.get("subject_name") or ""),
            " ".join(str(x) for x in (spec.get("entity_terms") or [])),
            " ".join(f"{f.get('label', '')} {f.get('value', '')}" for f in c["fields"]),
        ]).lower()
        core_stems = {_stem_rule_token(t) for t in re.findall(r"[a-z0-9]{2,}", core_low)}
        core_hits = sum(1 for st in focus_stems if st in core_stems)
        title_stems = {
            _stem_rule_token(t)
            for t in re.findall(r"[a-z0-9]{2,}", f"{c['card_title']} {spec.get('subject_name') or ''}".lower())
            if t not in _RULE_QUERY_STOPWORDS
        }
        exact_title_bonus = (0.8 if (title_stems and focus_stems == title_stems) else 0.0) + (
            (sum(1 for st in focus_stems if st in title_stems) / max(1, len(title_stems))) * 0.5 if title_stems else 0.0
        )
        total_score = (
            matched * 2.2
            + core_hits * 1.4
            + c["sec_bonus"] * 1.2
            + intent_bonus
            + exact_title_bonus
            + min(c["hit_score"], 4.0) * 0.35
        )
        scored_cards.append((total_score, core_hits, c))

    if not scored_cards:
        return None

    scored_cards.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top_score, _, top_card = scored_cards[0]

    # Deduplicate same underlying entity (e.g. a timetable subject's 'when' & 'who' cards share card_key)
    selected: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    min_keep = top_score - (0.6 if len(top_card["fields"]) >= 2 or top_card["rec_type"] == "timetable_subject" else 1.2)
    for sc, _ch, c in scored_cards:
        if sc < max(2.2, min_keep):
            continue
        if c["card_key"] in used_keys:
            continue
        used_keys.add(c["card_key"])
        selected.append(c)
        if len(selected) >= 5:
            break

    if not selected:
        return None

    # Format Choice A clean verified response card uniformly across ALL document types
    refs_out: list[SourceReference] = []
    seen_refs: set[str] = set()
    lines: list[str] = []

    def _add_ref(card: dict[str, Any]) -> None:
        did = card["doc_id"]
        if did and did not in seen_refs:
            seen_refs.add(did)
            refs_out.append(
                _ref_from_values(
                    did,
                    card["doc_title"],
                    card["doc_cat"],
                    card["ver_num"],
                    card["src_sheet"],
                    card["src_page"],
                    card["src_row"],
                )
            )

    if len(selected) == 1 and selected[0]["rec_type"] == "timetable_subject":
        c = selected[0]
        sp = c["spec"]
        subj = sp.get("subject_name") or c["card_title"]
        code = f" ({sp['subject_code']})" if sp.get("subject_code") else ""
        sec_disp = sp.get("section") or stu_sec
        fac = sp.get("faculty")
        rms = sp.get("classrooms")
        slots = list(sp.get("schedule_slots") or [])
        if q_intent == "who" and fac:
            lines.append(f"**{subj}**{code} for **{sec_disp}** is taught by **{fac}**.")
        elif q_intent == "where" and rms:
            lines.append(f"**{subj}**{code} for **{sec_disp}** is held in **{rms}**.")
        elif q_intent == "code" and sp.get("subject_code"):
            lines.append(f"The course code for **{subj}** ({sec_disp}) is **{sp['subject_code']}**.")
        else:
            lines.append(f"**{subj}**{code} Schedule ({sec_disp}):")
        if fac and q_intent != "who":
            lines.append(f"- **Faculty:** {fac}")
        if rms and q_intent != "where":
            lines.append(f"- **Classroom:** {rms}")
        elif rms and q_intent == "who":
            lines.append(f"- **Classroom:** {rms}")
        if slots:
            lines.append(f"- **Class Timings:** {', '.join(slots[:8])}")
        _add_ref(c)
        return "\n".join(lines), "university_records", refs_out

    lines = [f"Here is the verified information from published university records ({profile['branch']} · {profile['section']}):"]
    for c in selected:
        date_note = f" *(Date: {c['event_date']})*" if c.get("event_date") else ""
        flds = [f for f in c["fields"] if f.get("value")]
        if len(flds) == 1 and flds[0]["label"] != "Fact":
            lines.append(f"- **{flds[0]['label']}:** {flds[0]['value']}{date_note}")
        elif len(flds) == 1 and flds[0]["label"] == "Fact":
            lines.append(f"- {flds[0]['value']}{date_note}")
        elif flds:
            lines.append(f"**{c['card_title']}**{date_note} *({c['doc_title']})*")
            for f in flds[:10]:
                lines.append(f"- **{f['label']}:** {f['value']}")
        elif c["summary"]:
            lines.append(f"- **{c['card_title']}**{date_note} — {c['summary']}")
        else:
            lines.append(f"- **{c['card_title']}**{date_note}")
        _add_ref(c)

    return "\n".join(lines), "university_records", refs_out


_GENERIC_QUERY_STOPWORDS = {
    "what", "when", "where", "which", "whom", "whose", "will", "with", "from", "have",
    "this", "that", "they", "them", "your", "mine", "show", "tell", "give", "find",
    "check", "look", "know", "about", "today", "tomorrow", "yesterday", "please",
    "help", "need", "want", "details", "detail", "info", "information", "record",
    "records", "status", "student", "university", "college", "snpsu", "saptha",
    "hey", "sem", "semester", "current", "latest", "here", "much", "many",
}

_PERSONAL_TOPIC_STOPWORDS = _GENERIC_QUERY_STOPWORDS | {
    "number", "contact", "phone", "mobile", "email", "coordinator", "event",
    "notice", "circular", "workshop", "session", "date", "time", "venue",
    "location", "room", "name", "office", "cabin",
}

_PERSONAL_TOPIC_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("fee", "fees", "dues", "due", "pending", "balance", "challan", "tuition", "payment", "paid", "fine", "fines", "arrears", "arrear", "receipt"),
        ("fee", "fees", "dues", "due", "pending", "balance", "challan", "tuition", "payment", "paid", "fine", "arrear", "amount", "receipt"),
    ),
    (
        ("attendance", "attended", "absent", "shortage", "present", "bunk"),
        ("att", "attendance", "attended", "absent", "shortage", "present", "held", "classes"),
    ),
    (
        ("mark", "marks", "result", "results", "grade", "grades", "sgpa", "cgpa", "score", "scores", "backlog", "backlogs", "percentage", "transcript", "marksheet", "cie"),
        ("mark", "result", "grade", "sgpa", "cgpa", "score", "backlog", "pass", "fail", "cie", "ia1", "ia2", "transcript", "performance", "credit", "semester"),
    ),
    (
        ("proctor", "mentor", "advisor", "counsellor", "counselor", "guide"),
        ("proctor", "mentor", "advisor", "counsellor", "counselor"),
    ),
    (
        ("hostel", "mess", "warden", "roommate", "boarding"),
        ("hostel", "mess", "warden", "boarding"),
    ),
    (
        ("scholarship", "ssp", "nsp", "stipend", "concession", "waiver"),
        ("scholarship", "ssp", "nsp", "stipend", "concession", "waiver"),
    ),
    (
        ("bus pass", "bus", "transport", "route", "library", "book", "bonafide", "id card", "certificate"),
        ("bus", "transport", "route", "library", "book", "bonafide", "id card", "certificate"),
    ),
)


def _is_overview_personal_records_query(question: str) -> bool:
    """Return True only when the student explicitly asks for a full overview of personal records."""
    q_low = question.lower()
    return any(
        phrase in q_low
        for phrase in (
            "all my record",
            "all personal record",
            "all my personal",
            "my personal record",
            "my student record",
            "personal records",
            "student records",
            "everything about me",
        )
    )


def _filter_matching_student_records(
    question: str,
    student_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter SRN-locked private rows by topic group or dynamic column/title token overlap (no unrelated fallback)."""
    if not student_rows:
        return []
    q_low = question.lower()
    q_tokens = [
        tok for tok in re.findall(r"[a-z0-9]{3,}", q_low) if tok not in _PERSONAL_TOPIC_STOPWORDS
    ]
    matched: list[dict[str, Any]] = []
    for row in student_rows:
        data_keys = " ".join(str(k) for k in (row.get("data") or {}).keys()) if isinstance(row.get("data"), dict) else ""
        hay = (
            f"{row.get('record_category') or ''} "
            f"{row.get('title') or ''} "
            f"{row.get('document_title') or ''} "
            f"{data_keys}"
        ).lower()
        hay_tokens = set(re.findall(r"[a-z0-9]{3,}", hay))

        # 1) Table-driven topic group matching (generalized across unseen titles/categories)
        topic_hit = any(
            any(re.search(rf"\b{re.escape(qc)}\b", q_low) for qc in q_cues)
            and any(rc in hay for rc in r_cues)
            for q_cues, r_cues in _PERSONAL_TOPIC_GROUPS
        )
        # 2) Dynamic token overlap on category/title/column headers for any future document type
        token_hit = any(
            tok in hay_tokens or (len(tok) >= 5 and any(ht.startswith(tok[:4]) for ht in hay_tokens))
            for tok in q_tokens
        )
        if topic_hit or token_hit:
            matched.append(row)
    return matched


def _build_cache_key(
    profile: dict[str, Any],
    universal_ctx: dict[str, Any],
    question: str,
    today_iso: str,
) -> str:
    doc_sig = ",".join(
        f"{c.get('document_id')}:v{c.get('version_number')}"
        for c in universal_ctx.get("sources", [])
    )
    norm_q = re.sub(r"\s+", " ", question.lower().strip())
    is_time_sensitive = bool(
        re.search(
            r"\b(today|tomorrow|yesterday|next|now|current|upcoming|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            norm_q,
        )
    )
    date_part = f"|date:{today_iso}" if is_time_sensitive else ""
    srn_part = f"|srn:{profile['srn']}" if universal_ctx.get("student_records") else ""
    return f"{profile['branch']}|S{profile['semester']}|{profile['section']}{date_part}{srn_part}|{doc_sig}|{norm_q}"


def answer_question(
    question: str,
    user_id: str,
    profile: dict[str, Any],
    repo: Any,
    ai_engine: GeminiAIEngine,
    settings: Settings,
) -> AskResponse:
    """Answer a student's question: normalize -> pre-DB domain guard -> deterministic fast paths -> hybrid search -> Gemini."""
    ist_now = get_ist_now(settings.app_timezone)
    today_iso = ist_now.date().isoformat()
    ist_readable = ist_now.strftime("%A, %d %b %Y, %I:%M %p IST")
    q_norm = _normalize_student_question(question)

    # Layer 0: Instant zero-DB greeting fast exit
    quick_guard = evaluate_question_domain(q_norm)
    if quick_guard.category == "greeting" and quick_guard.reply:
        return AskResponse(
            answer=quick_guard.reply,
            source_type="university_records",
            used_ai=False,
            model_used=None,
            references=[],
            ist_timestamp=ist_readable,
        )

    # Auto-learn published university keywords & search cues (plus student's own subjects) before rejecting off-topic queries
    catalog = repo.get_published_search_catalog() if hasattr(repo, "get_published_search_catalog") else {"titles": [], "cues": []}
    tt_rows = repo.get_active_timetable_for_student(
        branch=profile["branch"],
        semester=int(profile["semester"]),
        section=profile["section"],
    )
    known_subjects = {r["subject_name"] for r in tt_rows if r.get("subject_name")} | {
        r["subject_code"] for r in tt_rows if r.get("subject_code")
    }
    guard = evaluate_question_domain(
        q_norm,
        known_subjects=known_subjects,
        known_doc_titles=catalog.get("titles", []),
        known_search_cues=catalog.get("question_cues", catalog.get("cues", [])),
    )
    if guard.category == "off_topic":
        return AskResponse(
            answer=guard.reply or OFF_TOPIC_POLITE_REPLY,
            source_type="unavailable",
            used_ai=False,
            model_used=None,
            references=[],
            ist_timestamp=ist_readable,
        )

    exam_rows = repo.get_active_exam_seating_for_srn(profile["srn"])
    student_private_rows = (
        repo.get_active_student_records_for_srn(profile["srn"])
        if hasattr(repo, "get_active_student_records_for_srn")
        else []
    )
    tt_snapshot = compute_timetable_snapshot(tt_rows, tz_name=settings.app_timezone)
    exam_snapshot = compute_exam_seating_snapshot(exam_rows, tz_name=settings.app_timezone)

    # Layer 2 & 3 Fast Paths: Timetable, IST-Date Exam Seating, and SRN-locked Private Student Records
    fast = _try_fast_path(q_norm, profile, tt_rows, tt_snapshot, exam_snapshot)
    if fast is None:
        fast = _try_private_student_records_fast_path(q_norm, profile, student_private_rows)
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

    # Layer 4: Multi-signal Neon search (question index + pg_trgm + FTS + auto-learned category/scope boost)
    search_query = _expand_subject_nicknames(q_norm, tt_rows)
    doc_category_hints = set(_detect_doc_category_hints(q_norm, catalog=catalog))
    universal_ctx: dict[str, Any] = {"records": [], "chunks": [], "search_hits": [], "sources": [], "conflicts": []}
    if hasattr(repo, "search_universal_context"):
        try:
            universal_ctx = repo.search_universal_context(
                query=search_query,
                branch=profile["branch"],
                semester=int(profile["semester"]),
                section=profile["section"],
                doc_category_hints=doc_category_hints,
            )
        except TypeError:
            universal_ctx = repo.search_universal_context(
                query=search_query,
                branch=profile["branch"],
                semester=int(profile["semester"]),
                section=profile["section"],
            )
    matched_private = _filter_matching_student_records(q_norm, student_private_rows)
    if matched_private:
        universal_ctx["student_records"] = matched_private

    univ_fast = _try_universal_structured_fast_path(q_norm, profile, universal_ctx, settings.app_timezone)
    if univ_fast is not None:
        answer_text, source_type, refs = univ_fast
        return AskResponse(
            answer=answer_text,
            source_type=source_type,  # type: ignore[arg-type]
            used_ai=False,
            model_used=None,
            references=refs,
            ist_timestamp=tt_snapshot["ist_readable"],
        )

    # Honest unavailable message when student asks for specific university/personal facts not found in published DB
    q_low = q_norm.lower()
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
            "proctor",
            "mentor",
            "fee",
            "fees",
            "dues",
            "pending",
            "scholarship",
            "hostel",
            "syllabus",
            "result",
            "results",
            "marks",
            "sgpa",
            "cgpa",
            "backlog",
            "library",
            "fine",
            "bus pass",
            "bus",
            "route",
            "bonafide",
            "id card",
            "certificate",
            "deadline",
            "last date",
            "due date",
            "rule",
            "rules",
            "guidelines",
            "caution",
            "deposit",
        )
    )
    tt_relevant = bool(tt_rows) and any(
        w in q_low
        for w in (
            "timetable",
            "time table",
            "class",
            "classes",
            "period",
            "subject",
            "faculty",
            "teacher",
            "teach",
            "teaches",
            "professor",
            "classroom",
            "room",
            "lab",
            "schedule",
            "today",
            "tomorrow",
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
        )
    )
    exam_relevant = bool(exam_rows) and any(
        w in q_low for w in ("exam", "ia ", "ia-", "ia1", "ia2", "ia3", "internal", "seating", "seat", "hall", "invigilator")
    )
    if (
        asks_for_doc_facts
        and not universal_ctx.get("chunks")
        and not universal_ctx.get("records")
        and not universal_ctx.get("student_records")
        and not tt_relevant
        and not exam_relevant
    ):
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

    # Safe IST-date & SRN-aware TTL cache lookup
    cache_key = _build_cache_key(profile, universal_ctx, q_norm, today_iso=today_iso)
    now_ts = time.monotonic()
    cached = _AI_RESPONSE_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1].model_copy(update={"ist_timestamp": tt_snapshot["ist_readable"]})

    ai_result = ai_engine.answer_student_question(
        question=q_norm,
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
