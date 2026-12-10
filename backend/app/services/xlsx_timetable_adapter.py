"""Deterministic Excel (.xlsx / .xls) and CSV timetable extraction engine."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
import xlrd

from app.config import canonicalize_branch, canonicalize_section
from app.services.ai_engine import normalize_hhmm


DAY_TOKEN_MAP: dict[str, int] = {
    "MON": 0,
    "MONDAY": 0,
    "TUE": 1,
    "TUES": 1,
    "TUESDAY": 1,
    "WED": 2,
    "WEDNESDAY": 2,
    "THU": 3,
    "THUR": 3,
    "THURS": 3,
    "THURSDAY": 3,
    "FRI": 4,
    "FRIDAY": 4,
    "SAT": 5,
    "SATURDAY": 5,
    "SUN": 6,
    "SUNDAY": 6,
}

ROMAN_SEMESTER_MAP: dict[str, int] = {
    "I": 1,
    "II": 2,
    "III": 3,
    "IV": 4,
    "V": 5,
    "VI": 6,
    "VII": 7,
    "VIII": 8,
}

SPECIAL_ACTIVITY_NAMES: dict[str, tuple[str, str | None]] = {
    "LIBRARY": ("Library", "Library"),
    "LIB": ("Library", "Library"),
    "SPORTS": ("Sports", None),
    "PT": ("Physical Training / Sports", None),
    "COUNSELLING": ("Counselling", None),
    "MENTORING": ("Mentoring", None),
    "FREE": ("Free Hour", None),
}


@dataclass
class WorkbookGrid:
    """Unified sheet grid representation supporting both .xlsx and .xls workbooks."""

    title: str
    rows: list[list[str]]
    merged_spans: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    covered_cells: set[tuple[int, int]] = field(default_factory=set)


@dataclass
class DeterministicExtractionResult:
    """Output returned by deterministic spreadsheet timetable adapter."""

    handled: bool
    entries: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sheets_inspected: int = 0
    sections_detected: list[str] = field(default_factory=list)


def _clean_cell(val: object) -> str:
    if val is None:
        return ""
    text = str(val).replace("\r\n", " ").replace("\n", " / ").strip()
    return " ".join(text.split())


def _col_to_excel(row_1based: int, col_1based: int, end_row: int | None = None, end_col: int | None = None) -> str:
    start_ref = f"{get_column_letter(col_1based)}{row_1based}"
    if end_col and end_row and (end_col != col_1based or end_row != row_1based):
        return f"{start_ref}:{get_column_letter(end_col)}{end_row}"
    return start_ref


def _parse_college_time_token(raw: str, assume_daytime: bool = True) -> str | None:
    """Parse a single time token, treating bare hours 1..7 as PM for Indian college schedules."""
    s = raw.strip().upper().replace(".", ":")
    if not s:
        return None
    has_ampm = "AM" in s or "PM" in s
    if has_ampm:
        return normalize_hhmm(s)
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?$", s)
    if not m:
        return normalize_hhmm(s)
    hour = int(m.group(1))
    minute = int(m.group(2))
    if hour > 23 or minute > 59:
        return None
    if assume_daytime and 1 <= hour <= 7:
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def _parse_time_range(header: str) -> tuple[str, str] | None:
    """Parse header strings like '9:00 to 10:00', '11.00 - 11.15', or '2:15 PM - 3:10 PM'."""
    if not header:
        return None
    cleaned = re.sub(r"\s+", " ", header.strip())
    parts = re.split(r"\s*(?:to|–|—|-)\s*", cleaned, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) != 2:
        return None
    start = _parse_college_time_token(parts[0], assume_daytime=True)
    end = _parse_college_time_token(parts[1], assume_daytime=True)
    if not start or not end:
        return None
    return start, end


def _parse_semester_token(raw: str) -> int | None:
    """Parse 'Semester : III', 'Sem 3', or '3' into integer 1-8."""
    m = re.search(r"sem(?:ester)?\s*[:\-]?\s*([ivx]+|\d)\b", raw, flags=re.IGNORECASE)
    if not m:
        return None
    tok = m.group(1).upper()
    if tok.isdigit():
        val = int(tok)
        return val if 1 <= val <= 8 else None
    return ROMAN_SEMESTER_MAP.get(tok)


def _load_xlsx_grids(data: bytes) -> list[WorkbookGrid]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    grids: list[WorkbookGrid] = []
    for ws in wb.worksheets:
        max_r = ws.max_row or 0
        max_c = ws.max_column or 0
        if max_r == 0 or max_c == 0:
            continue
        rows = [
            [_clean_cell(ws.cell(r, c).value) for c in range(1, max_c + 1)]
            for r in range(1, max_r + 1)
        ]
        merged_spans: dict[tuple[int, int], tuple[int, int]] = {}
        covered: set[tuple[int, int]] = set()
        for m in ws.merged_cells.ranges:
            merged_spans[(m.min_row - 1, m.min_col - 1)] = (m.max_row - 1, m.max_col - 1)
            for rr in range(m.min_row - 1, m.max_row):
                for cc in range(m.min_col - 1, m.max_col):
                    if (rr, cc) != (m.min_row - 1, m.min_col - 1):
                        covered.add((rr, cc))
        grids.append(WorkbookGrid(title=ws.title, rows=rows, merged_spans=merged_spans, covered_cells=covered))
    return grids


def _load_xls_grids(data: bytes) -> list[WorkbookGrid]:
    wb = xlrd.open_workbook(file_contents=data, formatting_info=False)
    grids: list[WorkbookGrid] = []
    for sheet in wb.sheets():
        if sheet.nrows == 0 or sheet.ncols == 0:
            continue
        rows = [
            [_clean_cell(sheet.cell_value(r, c)) for c in range(sheet.ncols)]
            for r in range(sheet.nrows)
        ]
        merged_spans: dict[tuple[int, int], tuple[int, int]] = {}
        covered: set[tuple[int, int]] = set()
        for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", []):
            merged_spans[(rlo, clo)] = (rhi - 1, chi - 1)
            for rr in range(rlo, rhi):
                for cc in range(clo, chi):
                    if (rr, cc) != (rlo, clo):
                        covered.add((rr, cc))
        grids.append(WorkbookGrid(title=sheet.name, rows=rows, merged_spans=merged_spans, covered_cells=covered))
    return grids


def _extract_block_metadata(
    grid: WorkbookGrid,
    start_row: int,
    header_row: int,
    branch_hint: str | None,
    semester_hint: int | None,
    section_hint: str | None,
) -> dict[str, Any]:
    """Scan lines above a Day/Time header row to infer department, semester, section, and year."""
    branch = canonicalize_branch(branch_hint) if branch_hint else ""
    semester = semester_hint
    section = canonicalize_section(section_hint, branch=branch) if section_hint else ""
    academic_term: str | None = None
    default_room: str | None = None

    for r in range(start_row, header_row):
        row = grid.rows[r]
        joined = " ".join(c for c in row if c)
        if not joined:
            continue

        for c_idx, cell in enumerate(row):
            if not cell:
                continue
            low = cell.lower()
            if "department of" in low:
                dept_part = re.split(r"department of", cell, flags=re.IGNORECASE, maxsplit=1)[1].strip()
                inferred = canonicalize_branch(dept_part)
                if inferred:
                    branch = inferred
            if not academic_term and "academic year" in low:
                for nxt in row[c_idx + 1 :]:
                    if nxt and re.search(r"\d{4}", nxt):
                        academic_term = nxt
                        break
            sem_parsed = _parse_semester_token(cell)
            if sem_parsed:
                semester = sem_parsed
            sec_m = re.search(r"section\s*[:\-]\s*([A-Za-z0-9\-_]+)", cell, flags=re.IGNORECASE)
            if sec_m:
                raw_sec = sec_m.group(1).strip()
                sem_lead = re.match(r"^([1-8])([A-Za-z]{2,}\d{1,3})$", raw_sec)
                if sem_lead and not semester:
                    semester = int(sem_lead.group(1))
                if not branch:
                    alpha_part = re.sub(r"^\d+([A-Za-z]+)\d+$", r"\1", raw_sec)
                    branch = canonicalize_branch(alpha_part) or branch
                section = canonicalize_section(raw_sec, branch=branch)
            if "class room" in low or "classroom" in low:
                for nxt in row[c_idx + 1 :]:
                    if nxt and not re.search(r"^(class|section|semester)", nxt, flags=re.IGNORECASE):
                        default_room = nxt
                        break

    if not branch and section:
        prefix = re.sub(r"\d+$", "", section)
        branch = canonicalize_branch(prefix) or "CSE"
    return {
        "branch": branch or "UNSPECIFIED",
        "semester": semester or 1,
        "section": section or "CSE01",
        "academic_term": academic_term,
        "default_room": default_room,
    }


def _parse_course_allocation_table(grid: WorkbookGrid, start_row: int, limit_row: int) -> dict[str, dict[str, str]]:
    """Extract Course Code, Course Name, Short Code, and Faculty mapping below a timetable grid."""
    courses: dict[str, dict[str, str]] = {}
    header_found = False
    code_col = 1
    name_col = 2
    short_col = 5
    faculty_col = 6

    for r in range(start_row, min(limit_row, len(grid.rows))):
        row = grid.rows[r]
        joined_low = " ".join(row).lower()
        if "school of" in joined_low or "day/time" in joined_low:
            break
        if "sl. no" in joined_low or ("course code" in joined_low and "short code" in joined_low):
            header_found = True
            for idx, val in enumerate(row):
                v_low = val.lower()
                if "course code" in v_low:
                    code_col = idx
                elif "course name" in v_low:
                    name_col = idx
                elif "short code" in v_low or v_low == "short":
                    short_col = idx
                elif "faculty" in v_low and "id" not in v_low:
                    faculty_col = idx
            continue

        if not header_found:
            continue
        if not any(row):
            continue

        short_raw = row[short_col].strip() if short_col < len(row) else ""
        course_name = row[name_col].strip() if name_col < len(row) else ""
        course_code = row[code_col].strip() if code_col < len(row) else ""
        faculty = row[faculty_col].strip() if faculty_col < len(row) else ""
        if short_raw and course_name:
            key = re.sub(r"\s+", "", short_raw).upper()
            courses[key] = {
                "course_code": course_code,
                "course_name": course_name,
                "faculty": faculty,
                "short_code": key,
            }
    return courses


def _lookup_course(short_token: str, course_map: dict[str, dict[str, str]]) -> dict[str, str] | None:
    """Resolve short code cleanly, handling common minor lab/subject abbreviations."""
    tok = re.sub(r"[^A-Z0-9]", "", short_token.upper())
    if not tok:
        return None
    if tok in course_map:
        return course_map[tok]
    # Handle minor lab typos like DBML -> DBMSL or DBL -> DBMSL
    if tok.endswith("L"):
        for candidate_key, val in course_map.items():
            if candidate_key.startswith(tok[:3]) and candidate_key.endswith("L"):
                return val
    return None


def _parse_slot_cell(
    raw_cell: str,
    allocation_room: str | None,
    course_map: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Parse a period/lab cell into normalized subject, code, room, faculty, and review flag."""
    text = " ".join(raw_cell.split()).strip()
    upper_clean = re.sub(r"[^A-Z0-9]", "", text.upper())

    if upper_clean in SPECIAL_ACTIVITY_NAMES:
        subj_name, fixed_room = SPECIAL_ACTIVITY_NAMES[upper_clean]
        return {
            "subject_name": subj_name,
            "subject_code": None,
            "classroom": fixed_room,
            "faculty": None,
            "confidence": "high",
            "needs_review": False,
            "review_note": None,
        }

    # Check if split lab / multiple segments separated by '/' where batch tags B1/B2 appear
    is_batch_lab = bool(re.search(r"\bB[12]\b", text, flags=re.IGNORECASE)) or (
        "/" in text and "(" in text and ")" in text
    )
    if is_batch_lab:
        # Handle combined same-subject labs like "DBMSL (B1 / B2)A523" vs split labs "OOPL (B1)A305 / DSL (B2)A910"
        same_subj_match = re.match(
            r"^([A-Za-z0-9&._-]+)\s*\(\s*(B\d(?:\s*/\s*B\d)+)\s*\)\s*([A-Za-z0-9\-/]+)?$",
            text,
            flags=re.IGNORECASE,
        )
        if same_subj_match:
            short = same_subj_match.group(1)
            batches = same_subj_match.group(2).replace(" ", "")
            room = (same_subj_match.group(3) or "").strip() or allocation_room
            course = _lookup_course(short, course_map)
            subj_label = f"{course['course_name']} Lab ({batches})" if course else f"{short} ({batches})"
            return {
                "subject_name": subj_label,
                "subject_code": course["course_code"] if course and course["course_code"] else None,
                "classroom": room,
                "faculty": course["faculty"] if course and course["faculty"] else None,
                "confidence": "high" if room else "medium",
                "needs_review": room is None,
                "review_note": None if room else f"Room missing for lab '{text}'",
            }

        parts = [p.strip() for p in text.split("/") if p.strip()]
        # Merge trailing batch-only fragment e.g. "DBML (B1 A309 / B2 A825)"
        if len(parts) == 2 and re.match(r"^B\d\b", parts[1], flags=re.IGNORECASE):
            m_lead = re.match(r"^([A-Za-z0-9]+)\s*\((.+)\)$", text)
            if m_lead:
                short = m_lead.group(1)
                room_details = m_lead.group(2).strip()
                course = _lookup_course(short, course_map)
                subj_label = f"{course['course_name']} Lab ({room_details})" if course else text
                return {
                    "subject_name": subj_label,
                    "subject_code": course["course_code"] if course and course["course_code"] else None,
                    "classroom": room_details,
                    "faculty": course["faculty"] if course and course["faculty"] else None,
                    "confidence": "high",
                    "needs_review": False,
                    "review_note": None,
                }

        resolved_names: list[str] = []
        resolved_codes: list[str] = []
        resolved_rooms: list[str] = []
        resolved_faculty: list[str] = []
        for part in parts:
            pm = re.match(r"^([A-Za-z0-9&._-]+)\s*\(([^)]+)\)\s*([A-Za-z0-9\-]+)?$", part)
            if pm:
                short, batch_tag, rm = pm.groups()
                course = _lookup_course(short, course_map)
                cname = f"{course['course_name']} Lab" if course else short
                resolved_names.append(f"{cname} ({batch_tag.strip()})")
                if course and course["course_code"] and course["course_code"] not in resolved_codes:
                    resolved_codes.append(course["course_code"])
                if rm:
                    resolved_rooms.append(f"{batch_tag.strip()}: {rm.strip()}")
                if course and course["faculty"] and course["faculty"] not in resolved_faculty:
                    resolved_faculty.append(course["faculty"])
            else:
                resolved_names.append(part)

        return {
            "subject_name": " / ".join(resolved_names) or text,
            "subject_code": ", ".join(resolved_codes) if resolved_codes else None,
            "classroom": ", ".join(resolved_rooms) if resolved_rooms else allocation_room,
            "faculty": " | ".join(resolved_faculty) if resolved_faculty else None,
            "confidence": "high" if (resolved_rooms or allocation_room) else "medium",
            "needs_review": not bool(resolved_rooms or allocation_room),
            "review_note": None if (resolved_rooms or allocation_room) else f"Check room assignment for '{text}'",
        }

    # Case 2: Standard subject with optional parenthesized classroom, e.g. CN(A603) or DBMS(A604)
    paren_match = re.match(r"^([A-Za-z0-9&._\-\s]+?)\s*\(([^)]+)\)$", text)
    if paren_match:
        short = paren_match.group(1).strip()
        room = paren_match.group(2).strip()
        course = _lookup_course(short, course_map)
        return {
            "subject_name": course["course_name"] if course else short,
            "subject_code": course["course_code"] if course and course["course_code"] else None,
            "classroom": room,
            "faculty": course["faculty"] if course and course["faculty"] else None,
            "confidence": "high",
            "needs_review": False,
            "review_note": None,
        }

    # Case 3: Plain short code e.g. PSM, COA, PWM
    course = _lookup_course(text, course_map)
    if course:
        multi_room = bool(allocation_room and "/" in allocation_room)
        needs_rev = allocation_room is None or multi_room
        note = None
        if allocation_room is None:
            note = f"Classroom missing for '{text}'"
        elif multi_room:
            note = f"Row Allocation lists multiple classrooms ({allocation_room}); confirm exact room"
        return {
            "subject_name": course["course_name"],
            "subject_code": course["course_code"] or None,
            "classroom": allocation_room,
            "faculty": course["faculty"] or None,
            "confidence": "high" if not needs_rev else "medium",
            "needs_review": needs_rev,
            "review_note": note,
        }

    # Unmapped token — preserve verbatim and flag for review rather than guessing
    return {
        "subject_name": text,
        "subject_code": None,
        "classroom": allocation_room,
        "faculty": None,
        "confidence": "medium" if allocation_room else "low",
        "needs_review": True,
        "review_note": f"Unmapped code '{text}' (not in Course Allocation table); verify subject/room.",
    }


def _extract_snpsu_stacked_grid(
    grid: WorkbookGrid,
    branch_hint: str | None,
    semester_hint: int | None,
    section_hint: str | None,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Extract one or more stacked SNPSU timetable blocks from a single worksheet grid."""
    day_header_rows: list[int] = []
    for r_idx, row in enumerate(grid.rows):
        first_cell = (row[0] if row else "").strip().lower()
        if re.match(r"^day\s*/?\s*time", first_cell) or (
            first_cell == "day" and any(_parse_time_range(c) for c in row[1:])
        ):
            day_header_rows.append(r_idx)

    if not day_header_rows:
        return [], [], []

    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    sections_seen: list[str] = []

    for b_idx, hdr_row_idx in enumerate(day_header_rows):
        block_start = 0 if b_idx == 0 else day_header_rows[b_idx - 1] + 6
        next_hdr_row = day_header_rows[b_idx + 1] if b_idx + 1 < len(day_header_rows) else len(grid.rows)

        meta = _extract_block_metadata(
            grid,
            start_row=max(0, block_start),
            header_row=hdr_row_idx,
            branch_hint=branch_hint,
            semester_hint=semester_hint,
            section_hint=section_hint,
        )
        if meta["section"] not in sections_seen:
            sections_seen.append(meta["section"])

        hdr_row = grid.rows[hdr_row_idx]
        time_cols: dict[int, tuple[str, str]] = {}
        allocation_col: int | None = None
        for c_idx, cell in enumerate(hdr_row):
            if c_idx == 0:
                continue
            low = cell.lower()
            if "allocation" in low or low == "room":
                allocation_col = c_idx
                continue
            tr = _parse_time_range(cell)
            if tr:
                time_cols[c_idx] = tr

        if not time_cols:
            warnings.append(f"Sheet '{grid.title}' row {hdr_row_idx + 1}: no readable time columns.")
            continue

        # Identify day rows immediately following header_row
        day_rows: list[tuple[int, int]] = []
        r = hdr_row_idx + 1
        while r < next_hdr_row:
            c0 = (grid.rows[r][0] if grid.rows[r] else "").strip().upper()
            if c0 in DAY_TOKEN_MAP:
                day_rows.append((r, DAY_TOKEN_MAP[c0]))
                r += 1
            elif day_rows:
                break
            else:
                r += 1

        if not day_rows:
            continue

        course_table_start = day_rows[-1][0] + 1
        course_map = _parse_course_allocation_table(grid, course_table_start, next_hdr_row)
        max_time_col = max(time_cols.keys())

        for row_idx, day_num in day_rows:
            row = grid.rows[row_idx]
            alloc_val = (
                row[allocation_col].strip()
                if allocation_col is not None and allocation_col < len(row) and row[allocation_col].strip()
                else meta["default_room"]
            )

            col_idx = 1
            while col_idx <= max_time_col:
                if col_idx == allocation_col or col_idx not in time_cols:
                    col_idx += 1
                    continue
                if (row_idx, col_idx) in grid.covered_cells:
                    col_idx += 1
                    continue

                raw_val = row[col_idx] if col_idx < len(row) else ""
                span = grid.merged_spans.get((row_idx, col_idx))
                end_col = span[1] if span else col_idx
                end_row = span[0] if span else row_idx

                if not raw_val:
                    col_idx = end_col + 1
                    continue

                # Skip break columns like Tea Break / Lunch Break
                low_val = raw_val.lower()
                if "break" in low_val or "recess" in low_val:
                    col_idx = end_col + 1
                    continue

                # Determine exact merged start and end times
                start_t = time_cols[col_idx][0]
                effective_end_col = max(
                    [c for c in range(col_idx, end_col + 1) if c in time_cols],
                    default=col_idx,
                )
                end_t = time_cols[effective_end_col][1]

                parsed_slot = _parse_slot_cell(raw_val, alloc_val, course_map)
                source_cell = _col_to_excel(row_idx + 1, col_idx + 1, end_row + 1, end_col + 1)
                entries.append(
                    {
                        "academic_term": meta["academic_term"],
                        "branch": meta["branch"],
                        "semester": meta["semester"],
                        "section": meta["section"],
                        "day_of_week": day_num,
                        "subject_name": parsed_slot["subject_name"],
                        "subject_code": parsed_slot["subject_code"],
                        "start_time": start_t,
                        "end_time": end_t,
                        "classroom": parsed_slot["classroom"],
                        "faculty": parsed_slot["faculty"],
                        "source_sheet": grid.title,
                        "source_row": row_idx + 1,
                        "source_cell": source_cell,
                        "confidence": parsed_slot["confidence"],
                        "needs_review": parsed_slot["needs_review"],
                        "review_note": parsed_slot["review_note"],
                    }
                )
                col_idx = end_col + 1

    return entries, warnings, sections_seen


def _extract_flat_tabular_timetable(
    grid: WorkbookGrid,
    branch_hint: str | None,
    semester_hint: int | None,
    section_hint: str | None,
) -> list[dict[str, Any]]:
    """Fallback deterministic parser for simple flat column-based Excel/CSV timetables."""
    if len(grid.rows) < 2:
        return []
    header = [c.lower() for c in grid.rows[0]]
    day_col = next((i for i, h in enumerate(header) if h in ("day", "weekday", "day_of_week")), None)
    subj_col = next((i for i, h in enumerate(header) if "subject" in h or "course" in h), None)
    start_col = next((i for i, h in enumerate(header) if "start" in h), None)
    end_col = next((i for i, h in enumerate(header) if "end" in h), None)
    if day_col is None or subj_col is None or start_col is None or end_col is None:
        return []

    branch_col = next((i for i, h in enumerate(header) if "branch" in h or "dept" in h), None)
    sem_col = next((i for i, h in enumerate(header) if "sem" in h), None)
    sec_col = next((i for i, h in enumerate(header) if "sec" in h), None)
    room_col = next((i for i, h in enumerate(header) if "room" in h or "lab" in h or "alloc" in h), None)
    faculty_col = next((i for i, h in enumerate(header) if "faculty" in h or "teacher" in h), None)
    code_col = next((i for i, h in enumerate(header) if "code" in h), None)

    entries: list[dict[str, Any]] = []
    for r_idx, row in enumerate(grid.rows[1:], start=2):
        day_raw = (row[day_col] if day_col < len(row) else "").strip().upper()
        day_num = DAY_TOKEN_MAP.get(day_raw)
        if day_num is None and day_raw.isdigit() and 0 <= int(day_raw) <= 6:
            day_num = int(day_raw)
        subj = (row[subj_col] if subj_col < len(row) else "").strip()
        start_t = _parse_college_time_token(row[start_col] if start_col < len(row) else "")
        end_t = _parse_college_time_token(row[end_col] if end_col < len(row) else "")
        if day_num is None or not subj or not start_t or not end_t:
            continue
        raw_branch = (row[branch_col] if branch_col is not None and branch_col < len(row) else "") or branch_hint or "UNSPECIFIED"
        branch = canonicalize_branch(raw_branch)
        sem_val = semester_hint or 1
        if sem_col is not None and sem_col < len(row) and row[sem_col].strip().isdigit():
            sem_val = int(row[sem_col].strip())
        raw_sec = (row[sec_col] if sec_col is not None and sec_col < len(row) else "") or section_hint or "01"
        section = canonicalize_section(raw_sec, branch=branch)
        entries.append(
            {
                "academic_term": None,
                "branch": branch,
                "semester": sem_val,
                "section": section,
                "day_of_week": day_num,
                "subject_name": subj,
                "subject_code": (row[code_col] if code_col is not None and code_col < len(row) else "") or None,
                "start_time": start_t,
                "end_time": end_t,
                "classroom": (row[room_col] if room_col is not None and room_col < len(row) else "") or None,
                "faculty": (row[faculty_col] if faculty_col is not None and faculty_col < len(row) else "") or None,
                "source_sheet": grid.title,
                "source_row": r_idx,
                "source_cell": _col_to_excel(r_idx, subj_col + 1),
                "confidence": "high",
                "needs_review": False,
                "review_note": None,
            }
        )
    return entries


def extract_timetable_deterministically(
    file_type: str,
    data: bytes,
    branch_hint: str | None = None,
    semester_hint: int | None = None,
    section_hint: str | None = None,
) -> DeterministicExtractionResult:
    """Deterministically extract timetable entries from .xlsx, .xls, or .csv with zero Gemini calls."""
    if file_type not in ("xlsx", "xls", "csv"):
        return DeterministicExtractionResult(handled=False)

    if file_type == "xlsx":
        grids = _load_xlsx_grids(data)
    elif file_type == "xls":
        grids = _load_xls_grids(data)
    else:
        decoded = data.decode("utf-8-sig", errors="replace")
        csv_rows = [[_clean_cell(c) for c in r] for r in csv.reader(io.StringIO(decoded)) if any(_clean_cell(c) for c in r)]
        grids = [WorkbookGrid(title="CSV", rows=csv_rows)]

    all_entries: list[dict[str, Any]] = []
    all_warnings: list[str] = []
    all_sections: list[str] = []

    for grid in grids:
        stacked, warns, secs = _extract_snpsu_stacked_grid(grid, branch_hint, semester_hint, section_hint)
        if stacked:
            all_entries.extend(stacked)
            all_warnings.extend(warns)
            for s in secs:
                if s not in all_sections:
                    all_sections.append(s)
            continue

        flat = _extract_flat_tabular_timetable(grid, branch_hint, semester_hint, section_hint)
        if flat:
            all_entries.extend(flat)
            for item in flat:
                if item["section"] not in all_sections:
                    all_sections.append(item["section"])

    if not all_entries:
        return DeterministicExtractionResult(handled=False, sheets_inspected=len(grids))

    # Count ambiguities and summarize warnings concisely
    flagged_notes = [e["review_note"] for e in all_entries if e.get("needs_review") and e.get("review_note")]
    if flagged_notes:
        unique_notes = list(dict.fromkeys(flagged_notes))
        all_warnings.append(
            f"{len(flagged_notes)} slot(s) flagged for admin verification (e.g., {'; '.join(unique_notes[:3])})."
        )

    return DeterministicExtractionResult(
        handled=True,
        entries=all_entries,
        warnings=list(dict.fromkeys(all_warnings)),
        sheets_inspected=len(grids),
        sections_detected=all_sections,
    )
