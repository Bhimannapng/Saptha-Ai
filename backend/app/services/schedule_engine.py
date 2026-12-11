"""Deterministic Asia/Kolkata timetable and exam seating resolution engine."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import re
from typing import Any
from zoneinfo import ZoneInfo


DAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]


def _parse_hhmm(value: str) -> time:
    """Parse HH:MM or HH:MM:SS into a Python time object."""
    parts = value.strip().split(":")
    return time(hour=int(parts[0]), minute=int(parts[1]))


def format_12h(value: str | None) -> str:
    """Convert 24-hour '14:15' string into readable '02:15 PM'."""
    if not value:
        return "Time TBA"
    t = _parse_hhmm(value)
    return datetime.combine(date.today(), t).strftime("%I:%M %p").lstrip("0")


def get_ist_now(tz_name: str = "Asia/Kolkata", now_override: datetime | None = None) -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata."""
    tz = ZoneInfo(tz_name)
    if now_override is not None:
        return now_override.astimezone(tz) if now_override.tzinfo else now_override.replace(tzinfo=tz)
    return datetime.now(tz)


def compute_timetable_snapshot(
    entries: list[dict[str, Any]],
    tz_name: str = "Asia/Kolkata",
    now_override: datetime | None = None,
) -> dict[str, Any]:
    """Deterministically compute ongoing class, next class, today's classes, and next working day's class."""
    now = get_ist_now(tz_name, now_override)
    today_dow = now.weekday()  # 0=Mon .. 6=Sun
    now_time = now.time().replace(second=0, microsecond=0)

    if not entries:
        return {
            "has_timetable": False,
            "ist_iso": now.isoformat(),
            "ist_readable": now.strftime("%A, %d %b %Y, %I:%M %p IST"),
            "today_day_name": DAY_NAMES[today_dow],
            "current_class": None,
            "next_class": None,
            "next_class_when": None,
            "today_classes": [],
            "tomorrow_classes": [],
            "weekly_by_day": {},
            "sources": [],
        }

    by_day: dict[int, list[dict[str, Any]]] = {d: [] for d in range(7)}
    sources_map: dict[str, dict[str, Any]] = {}
    for row in entries:
        d = int(row["day_of_week"])
        by_day.setdefault(d, []).append(row)
        doc_id = str(row.get("document_id") or "")
        if doc_id and doc_id not in sources_map:
            sources_map[doc_id] = {
                "document_id": doc_id,
                "title": row.get("document_title") or "University Timetable",
                "doc_category": "timetable",
                "version_number": int(row.get("version_number") or 1),
            }

    for d in by_day:
        by_day[d].sort(key=lambda r: _parse_hhmm(r["start_time"]))

    today_classes = by_day.get(today_dow, [])
    tomorrow_dow = (today_dow + 1) % 7
    tomorrow_classes = by_day.get(tomorrow_dow, [])

    current_class: dict[str, Any] | None = None
    next_class: dict[str, Any] | None = None
    next_class_when: str | None = None

    for cls in today_classes:
        st = _parse_hhmm(cls["start_time"])
        et = _parse_hhmm(cls["end_time"])
        if st <= now_time < et and current_class is None:
            remaining = (datetime.combine(now.date(), et) - datetime.combine(now.date(), now_time)).seconds // 60
            current_class = {**cls, "minutes_remaining": remaining}
        elif st > now_time and next_class is None:
            next_class = cls
            next_class_when = "Later today"

    # If no remaining classes today, look ahead up to 7 days for the next scheduled class.
    if next_class is None:
        for offset in range(1, 8):
            candidate_dow = (today_dow + offset) % 7
            day_list = by_day.get(candidate_dow, [])
            if day_list:
                next_class = day_list[0]
                if offset == 1:
                    next_class_when = f"Tomorrow ({DAY_NAMES[candidate_dow]})"
                else:
                    target_date = (now + timedelta(days=offset)).strftime("%d %b")
                    next_class_when = f"{DAY_NAMES[candidate_dow]}, {target_date}"
                break

    weekly_named = {DAY_NAMES[d]: rows for d, rows in by_day.items() if rows}

    return {
        "has_timetable": True,
        "ist_iso": now.isoformat(),
        "ist_readable": now.strftime("%A, %d %b %Y, %I:%M %p IST"),
        "today_dow": today_dow,
        "today_day_name": DAY_NAMES[today_dow],
        "is_sunday_or_empty_today": len(today_classes) == 0,
        "current_class": current_class,
        "next_class": next_class,
        "next_class_when": next_class_when,
        "today_classes": today_classes,
        "tomorrow_classes": tomorrow_classes,
        "tomorrow_dow": tomorrow_dow,
        "tomorrow_day_name": DAY_NAMES[tomorrow_dow],
        "weekly_by_day": weekly_named,
        "sources": list(sources_map.values()),
    }


def find_class_at_time(
    entries: list[dict[str, Any]],
    target_dow: int,
    target_hhmm: str,
) -> dict[str, Any] | None:
    """Find a scheduled class containing target_hhmm on target_dow (start <= t < end)."""
    target_t = _parse_hhmm(target_hhmm)
    day_rows = [r for r in entries if int(r["day_of_week"]) == target_dow]
    day_rows.sort(key=lambda r: _parse_hhmm(r["start_time"]))
    for row in day_rows:
        st = _parse_hhmm(row["start_time"])
        et = _parse_hhmm(row["end_time"])
        if st <= target_t < et:
            return row
    return None


def compute_exam_seating_snapshot(
    entries: list[dict[str, Any]],
    tz_name: str = "Asia/Kolkata",
    now_override: datetime | None = None,
) -> dict[str, Any]:
    """Filter and organize verified exam seating entries for the student's SRN."""
    now = get_ist_now(tz_name, now_override)
    today_date = now.date()
    tomorrow_date = today_date + timedelta(days=1)

    sources_map: dict[str, dict[str, Any]] = {}
    today_exams: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    tomorrow_exams: list[dict[str, Any]] = []
    past_or_undated: list[dict[str, Any]] = []
    by_date: dict[str, list[dict[str, Any]]] = {}

    for row in entries:
        doc_id = str(row.get("document_id") or "")
        if doc_id and doc_id not in sources_map:
            sources_map[doc_id] = {
                "document_id": doc_id,
                "title": row.get("document_title") or "Exam Seating Arrangement",
                "doc_category": "exam_seating",
                "version_number": int(row.get("version_number") or 1),
            }
        raw_date = row.get("exam_date")
        if raw_date:
            d = date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
            by_date.setdefault(d.isoformat(), []).append(row)
            if d == today_date:
                today_exams.append(row)
            if d == tomorrow_date:
                tomorrow_exams.append(row)
            if d >= today_date:
                upcoming.append(row)
            else:
                past_or_undated.append(row)
        else:
            past_or_undated.append(row)

    return {
        "has_seating": len(entries) > 0,
        "ist_readable": now.strftime("%A, %d %b %Y, %I:%M %p IST"),
        "today_date": today_date.isoformat(),
        "tomorrow_date": tomorrow_date.isoformat(),
        "today": today_exams,
        "upcoming": upcoming,
        "tomorrow": tomorrow_exams,
        "by_date": by_date,
        "all_entries": entries,
        "past_only": len(entries) > 0 and len(upcoming) == 0 and any(r.get("exam_date") for r in entries),
        "sources": list(sources_map.values()),
    }


_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_WEEKDAY_MAP: dict[str, int] = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}


def resolve_requested_calendar_date(
    question: str,
    tz_name: str = "Asia/Kolkata",
    now_override: datetime | None = None,
) -> tuple[date, str] | None:
    """Resolve explicit or relative calendar date references in IST."""
    q = re.sub(r"\s+", " ", (question or "").lower()).strip()
    today_date = get_ist_now(tz_name, now_override).date()

    if re.search(r"\btoday\b", q):
        return today_date, f"Today ({today_date.strftime('%d %b %Y')})"
    if re.search(r"\btomorrow\b", q):
        tmrw = today_date + timedelta(days=1)
        return tmrw, f"Tomorrow ({tmrw.strftime('%d %b %Y')})"
    if re.search(r"\byesterday\b", q):
        yest = today_date - timedelta(days=1)
        return yest, f"Yesterday ({yest.strftime('%d %b %Y')})"

    m_iso = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", q)
    if m_iso:
        try:
            d = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return d, d.strftime("%d %b %Y")
        except ValueError:
            pass

    m_dmy = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](20\d{2})\b", q)
    if m_dmy:
        try:
            d = date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
            return d, d.strftime("%d %b %Y")
        except ValueError:
            pass

    month_pat = "|".join(_MONTH_MAP.keys())
    m_dm = re.search(rf"\b(\d{{1,2}})\s+({month_pat})(?:\s+(20\d{{2}}))?\b", q)
    if m_dm:
        try:
            yr = int(m_dm.group(3)) if m_dm.group(3) else today_date.year
            d = date(yr, _MONTH_MAP[m_dm.group(2)], int(m_dm.group(1)))
            return d, d.strftime("%d %b %Y")
        except ValueError:
            pass

    m_md = re.search(rf"\b({month_pat})\s+(\d{{1,2}})(?:\s*,?\s*(20\d{{2}}))?\b", q)
    if m_md:
        try:
            yr = int(m_md.group(3)) if m_md.group(3) else today_date.year
            d = date(yr, _MONTH_MAP[m_md.group(1)], int(m_md.group(2)))
            return d, d.strftime("%d %b %Y")
        except ValueError:
            pass

    for token, target_dow in _WEEKDAY_MAP.items():
        if re.search(rf"\b{token}\b", q):
            delta = (target_dow - today_date.weekday()) % 7
            resolved = today_date + timedelta(days=delta)
            return resolved, resolved.strftime("%A, %d %b %Y")

    return None
