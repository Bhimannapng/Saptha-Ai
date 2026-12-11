"""Deterministic local structured extractors for Timetables, Exam Seating, Academic Calendars, and Notices."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
import xlrd

from app.config import canonicalize_branch, canonicalize_section


DAY_TOKEN_MAP = {
    "MON": 0, "MONDAY": 0,
    "TUE": 1, "TUES": 1, "TUESDAY": 1,
    "WED": 2, "WEDNESDAY": 2,
    "THU": 3, "THUR": 3, "THURS": 3, "THURSDAY": 3,
    "FRI": 4, "FRIDAY": 4,
    "SAT": 5, "SATURDAY": 5,
    "SUN": 6, "SUNDAY": 6,
}

ROMAN_SEMESTER_MAP = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}

SPECIAL_ACTIVITY_NAMES = {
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
    """Unified sheet grid representation preserving visibility state and merge spans."""

    title: str
    rows: list[list[str]]
    is_hidden: bool = False
    merged_spans: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    covered_cells: set[tuple[int, int]] = field(default_factory=set)


@dataclass
class DeterministicTimetableOutput:
    handled: bool
    entries: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sheets_inspected: int = 0
    sections_detected: list[str] = field(default_factory=list)


def clean_cell(val: object) -> str:
    if val is None:
        return ""
    text = str(val).replace("\r\n", " ").replace("\n", " / ").strip()
    return " ".join(text.split())


def normalize_hhmm(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().upper().replace(".", ":")
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p", "%I %p"):
        try:
            return datetime.strptime(cleaned, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return None


def _parse_college_time_token(raw: str, assume_daytime: bool = True) -> str | None:
    s = raw.strip().upper().replace(".", ":")
    if not s:
        return None
    if "AM" in s or "PM" in s:
        return normalize_hhmm(s)
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?$", s)
    if not m:
        return normalize_hhmm(s)
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return None
    if assume_daytime and 1 <= hour <= 7:
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def _parse_time_range(header: str) -> tuple[str, str] | None:
    if not header:
        return None
    cleaned = re.sub(r"\s+", " ", header.strip())
    parts = re.split(r"\s*(?:to|–|—|-)\s*", cleaned, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) != 2:
        return None
    st = _parse_college_time_token(parts[0], True)
    et = _parse_college_time_token(parts[1], True)
    return (st, et) if (st and et) else None


def _parse_semester_token(raw: str) -> int | None:
    m = re.search(r"sem(?:ester)?\s*[:\-]?\s*([ivx]+|\d)\b", raw, flags=re.IGNORECASE)
    if not m:
        return None
    tok = m.group(1).upper()
    if tok.isdigit():
        val = int(tok)
        return val if 1 <= val <= 8 else None
    return ROMAN_SEMESTER_MAP.get(tok)


def load_spreadsheet_grids(file_type: str, data: bytes) -> list[WorkbookGrid]:
    """Load all sheets (including hidden worksheets) from .xlsx, .xls, or .csv cleanly."""
    grids: list[WorkbookGrid] = []
    if file_type == "xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        for ws in wb.worksheets:
            max_r, max_c = ws.max_row or 0, ws.max_column or 0
            if max_r == 0 or max_c == 0:
                continue
            rows = [[clean_cell(ws.cell(r, c).value) for c in range(1, max_c + 1)] for r in range(1, max_r + 1)]
            spans: dict[tuple[int, int], tuple[int, int]] = {}
            covered: set[tuple[int, int]] = set()
            for m in ws.merged_cells.ranges:
                spans[(m.min_row - 1, m.min_col - 1)] = (m.max_row - 1, m.max_col - 1)
                for rr in range(m.min_row - 1, m.max_row):
                    for cc in range(m.min_col - 1, m.max_col):
                        if (rr, cc) != (m.min_row - 1, m.min_col - 1):
                            covered.add((rr, cc))
            grids.append(
                WorkbookGrid(
                    title=ws.title,
                    rows=rows,
                    is_hidden=(ws.sheet_state != "visible"),
                    merged_spans=spans,
                    covered_cells=covered,
                )
            )
    elif file_type == "xls":
        wb = xlrd.open_workbook(file_contents=data)
        for sheet in wb.sheets():
            if sheet.nrows == 0 or sheet.ncols == 0:
                continue
            rows = [[clean_cell(sheet.cell_value(r, c)) for c in range(sheet.ncols)] for r in range(sheet.nrows)]
            spans = {}
            covered = set()
            for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", []):
                spans[(rlo, clo)] = (rhi - 1, chi - 1)
                for rr in range(rlo, rhi):
                    for cc in range(clo, chi):
                        if (rr, cc) != (rlo, clo):
                            covered.add((rr, cc))
            grids.append(
                WorkbookGrid(
                    title=sheet.name,
                    rows=rows,
                    is_hidden=bool(getattr(sheet, "visibility", 0) != 0),
                    merged_spans=spans,
                    covered_cells=covered,
                )
            )
    elif file_type == "csv":
        decoded = data.decode("utf-8-sig", errors="replace")
        rows = [[clean_cell(c) for c in r] for r in csv.reader(io.StringIO(decoded)) if any(clean_cell(c) for c in r)]
        if rows:
            grids.append(WorkbookGrid(title="CSV", rows=rows))
    return grids


def _excel_ref(r1: int, c1: int, r2: int | None = None, c2: int | None = None) -> str:
    start = f"{get_column_letter(c1)}{r1}"
    if r2 and c2 and (r2 != r1 or c2 != c1):
        return f"{start}:{get_column_letter(c2)}{r2}"
    return start


def _extract_block_meta(grid: WorkbookGrid, start_r: int, hdr_r: int, branch_hint: str | None, semester_hint: int | None, section_hint: str | None) -> dict[str, Any]:
    branch = canonicalize_branch(branch_hint) if branch_hint else ""
    semester = semester_hint
    section = canonicalize_section(section_hint, branch=branch) if section_hint else ""
    academic_term = None
    default_room = None
    for r in range(start_r, hdr_r):
        row = grid.rows[r]
        for c_idx, cell in enumerate(row):
            if not cell:
                continue
            low = cell.lower()
            if "department of" in low:
                dept = re.split(r"department of", cell, flags=re.IGNORECASE, maxsplit=1)[1].strip()
                inferred = canonicalize_branch(dept)
                if inferred:
                    branch = inferred
            if not academic_term and "academic year" in low:
                for nxt in row[c_idx + 1 :]:
                    if nxt and re.search(r"\d{4}", nxt):
                        academic_term = nxt
                        break
            sem_p = _parse_semester_token(cell)
            if sem_p:
                semester = sem_p
            sec_m = re.search(r"section\s*[:\-]\s*([A-Za-z0-9\-_]+)", cell, flags=re.IGNORECASE)
            if sec_m:
                raw_sec = sec_m.group(1).strip()
                lead = re.match(r"^([1-8])([A-Za-z]{2,}\d{1,3})$", raw_sec)
                if lead and not semester:
                    semester = int(lead.group(1))
                if not branch:
                    alpha = re.sub(r"^\d+([A-Za-z]+)\d+$", r"\1", raw_sec)
                    branch = canonicalize_branch(alpha) or branch
                section = canonicalize_section(raw_sec, branch=branch)
            if "class room" in low or "classroom" in low:
                for nxt in row[c_idx + 1 :]:
                    if nxt and not re.search(r"^(class|section|semester)", nxt, flags=re.IGNORECASE):
                        default_room = nxt
                        break
    if not branch and section:
        branch = canonicalize_branch(re.sub(r"\d+$", "", section)) or "CSE"
    return {"branch": branch or "UNSPECIFIED", "semester": semester or 1, "section": section or "CSE01", "academic_term": academic_term, "default_room": default_room}


def _parse_course_table(grid: WorkbookGrid, start_r: int, limit_r: int) -> dict[str, dict[str, str]]:
    courses: dict[str, dict[str, str]] = {}
    hdr_found = False
    code_c, name_c, short_c, fac_c = 1, 2, 5, 6
    for r in range(start_r, min(limit_r, len(grid.rows))):
        row = grid.rows[r]
        joined = " ".join(row).lower()
        if "school of" in joined or "day/time" in joined:
            break
        if "sl. no" in joined or ("course code" in joined and "short code" in joined):
            hdr_found = True
            for i, val in enumerate(row):
                v = val.lower()
                if "course code" in v:
                    code_c = i
                elif "course name" in v:
                    name_c = i
                elif "short code" in v or v == "short":
                    short_c = i
                elif "faculty" in v and "id" not in v:
                    fac_c = i
            continue
        if not hdr_found or not any(row):
            continue
        sr = row[short_c].strip() if short_c < len(row) else ""
        cn = row[name_c].strip() if name_c < len(row) else ""
        cc = row[code_c].strip() if code_c < len(row) else ""
        fc = row[fac_c].strip() if fac_c < len(row) else ""
        if sr and cn:
            key = re.sub(r"\s+", "", sr).upper()
            courses[key] = {"course_code": cc, "course_name": cn, "faculty": fc}
    return courses


def _lookup_course(short_tok: str, cmap: dict[str, dict[str, str]]) -> dict[str, str] | None:
    tok = re.sub(r"[^A-Z0-9]", "", short_tok.upper())
    if not tok:
        return None
    if tok in cmap:
        return cmap[tok]
    if tok.endswith("L"):
        for k, v in cmap.items():
            if k.startswith(tok[:3]) and k.endswith("L"):
                return v
    return None


def _parse_slot_cell(raw_cell: str, alloc_room: str | None, cmap: dict[str, dict[str, str]]) -> dict[str, Any]:
    text = " ".join(raw_cell.split()).strip()
    up = re.sub(r"[^A-Z0-9]", "", text.upper())
    if up in SPECIAL_ACTIVITY_NAMES:
        name, room = SPECIAL_ACTIVITY_NAMES[up]
        return {"subject_name": name, "subject_code": None, "classroom": room, "faculty": None, "confidence": "high", "needs_review": False, "review_note": None}

    is_batch = bool(re.search(r"\bB[12]\b", text, flags=re.IGNORECASE)) or ("/" in text and "(" in text and ")" in text)
    if is_batch:
        m_same = re.match(r"^([A-Za-z0-9&._-]+)\s*\(\s*(B\d(?:\s*/\s*B\d)+)\s*\)\s*([A-Za-z0-9\-/]+)?$", text, flags=re.IGNORECASE)
        if m_same:
            short, batches, rm = m_same.groups()
            rm_clean = (rm or "").strip() or alloc_room
            c = _lookup_course(short, cmap)
            return {
                "subject_name": f"{c['course_name']} Lab ({batches.replace(' ', '')})" if c else f"{short} ({batches.replace(' ', '')})",
                "subject_code": c["course_code"] if c and c["course_code"] else None,
                "classroom": rm_clean,
                "faculty": c["faculty"] if c and c["faculty"] else None,
                "confidence": "high" if rm_clean else "medium",
                "needs_review": rm_clean is None,
                "review_note": None if rm_clean else f"Room missing for lab '{text}'",
            }

        parts = [p.strip() for p in text.split("/") if p.strip()]
        if len(parts) == 2 and re.match(r"^B\d\b", parts[1], flags=re.IGNORECASE):
            m_lead = re.match(r"^([A-Za-z0-9]+)\s*\((.+)\)$", text)
            if m_lead:
                short, rm_det = m_lead.groups()
                c = _lookup_course(short, cmap)
                return {
                    "subject_name": f"{c['course_name']} Lab ({rm_det.strip()})" if c else text,
                    "subject_code": c["course_code"] if c and c["course_code"] else None,
                    "classroom": rm_det.strip(),
                    "faculty": c["faculty"] if c and c["faculty"] else None,
                    "confidence": "high",
                    "needs_review": False,
                    "review_note": None,
                }

        names, codes, rooms, facs = [], [], [], []
        for p in parts:
            pm = re.match(r"^([A-Za-z0-9&._-]+)\s*\(([^)]+)\)\s*([A-Za-z0-9\-]+)?$", p)
            if pm:
                short, btag, rm = pm.groups()
                c = _lookup_course(short, cmap)
                names.append(f"{c['course_name'] + ' Lab' if c else short} ({btag.strip()})")
                if c and c["course_code"] and c["course_code"] not in codes:
                    codes.append(c["course_code"])
                if rm:
                    rooms.append(f"{btag.strip()}: {rm.strip()}")
                if c and c["faculty"] and c["faculty"] not in facs:
                    facs.append(c["faculty"])
            else:
                names.append(p)
        return {
            "subject_name": " / ".join(names) or text,
            "subject_code": ", ".join(codes) if codes else None,
            "classroom": ", ".join(rooms) if rooms else alloc_room,
            "faculty": " | ".join(facs) if facs else None,
            "confidence": "high" if (rooms or alloc_room) else "medium",
            "needs_review": not bool(rooms or alloc_room),
            "review_note": None if (rooms or alloc_room) else f"Check room assignment for '{text}'",
        }

    pm = re.match(r"^([A-Za-z0-9&._\-\s]+?)\s*\(([^)]+)\)$", text)
    if pm:
        short, room = pm.group(1).strip(), pm.group(2).strip()
        c = _lookup_course(short, cmap)
        return {"subject_name": c["course_name"] if c else short, "subject_code": c["course_code"] if c and c["course_code"] else None, "classroom": room, "faculty": c["faculty"] if c and c["faculty"] else None, "confidence": "high", "needs_review": False, "review_note": None}

    c = _lookup_course(text, cmap)
    if c:
        multi = bool(alloc_room and "/" in alloc_room)
        needs = alloc_room is None or multi
        note = f"Classroom missing for '{text}'" if alloc_room is None else (f"Multiple rooms in Row Allocation ({alloc_room}); verify exact classroom" if multi else None)
        return {"subject_name": c["course_name"], "subject_code": c["course_code"] or None, "classroom": alloc_room, "faculty": c["faculty"] or None, "confidence": "high" if not needs else "medium", "needs_review": needs, "review_note": note}

    return {"subject_name": text, "subject_code": None, "classroom": alloc_room, "faculty": None, "confidence": "medium" if alloc_room else "low", "needs_review": True, "review_note": f"Unmapped code '{text}'; verify subject/room."}


def extract_timetable_from_grids(
    grids: list[WorkbookGrid],
    branch_hint: str | None = None,
    semester_hint: int | None = None,
    section_hint: str | None = None,
) -> DeterministicTimetableOutput:
    """Extract timetable slots across all grids (stacked SNPSU or flat tables)."""
    all_entries: list[dict[str, Any]] = []
    all_warnings: list[str] = []
    sections: list[str] = []

    for grid in grids:
        if grid.is_hidden:
            all_warnings.append(f"Hidden worksheet '{grid.title}' was inspected; verify whether hidden sheets should be published.")
        day_hdr_rows = [
            idx for idx, row in enumerate(grid.rows)
            if row and (re.match(r"^day\s*/?\s*time", row[0].strip().lower()) or (row[0].strip().lower() == "day" and any(_parse_time_range(c) for c in row[1:])))
        ]
        if day_hdr_rows:
            for b_i, h_r in enumerate(day_hdr_rows):
                b_start = 0 if b_i == 0 else day_hdr_rows[b_i - 1] + 6
                next_r = day_hdr_rows[b_i + 1] if b_i + 1 < len(day_hdr_rows) else len(grid.rows)
                meta = _extract_block_meta(grid, max(0, b_start), h_r, branch_hint, semester_hint, section_hint)
                if meta["section"] not in sections:
                    sections.append(meta["section"])
                time_cols: dict[int, tuple[str, str]] = {}
                alloc_col: int | None = None
                for ci, cell in enumerate(grid.rows[h_r]):
                    if ci == 0:
                        continue
                    low = cell.lower()
                    if "allocation" in low or low == "room":
                        alloc_col = ci
                        continue
                    tr = _parse_time_range(cell)
                    if tr:
                        time_cols[ci] = tr
                if not time_cols:
                    continue
                day_rows: list[tuple[int, int]] = []
                rr = h_r + 1
                while rr < next_r:
                    c0 = (grid.rows[rr][0] if grid.rows[rr] else "").strip().upper()
                    if c0 in DAY_TOKEN_MAP:
                        day_rows.append((rr, DAY_TOKEN_MAP[c0]))
                        rr += 1
                    elif day_rows:
                        break
                    else:
                        rr += 1
                if not day_rows:
                    continue
                cmap = _parse_course_table(grid, day_rows[-1][0] + 1, next_r)
                max_tc = max(time_cols.keys())
                for row_i, dnum in day_rows:
                    row = grid.rows[row_i]
                    alloc = row[alloc_col].strip() if alloc_col is not None and alloc_col < len(row) and row[alloc_col].strip() else meta["default_room"]
                    ci = 1
                    while ci <= max_tc:
                        if ci == alloc_col or ci not in time_cols or (row_i, ci) in grid.covered_cells:
                            ci += 1
                            continue
                        val = row[ci] if ci < len(row) else ""
                        sp = grid.merged_spans.get((row_i, ci))
                        ec = sp[1] if sp else ci
                        er = sp[0] if sp else row_i
                        if not val or "break" in val.lower() or "recess" in val.lower():
                            ci = ec + 1
                            continue
                        st = time_cols[ci][0]
                        eff_ec = max([c for c in range(ci, ec + 1) if c in time_cols], default=ci)
                        et = time_cols[eff_ec][1]
                        slot = _parse_slot_cell(val, alloc, cmap)
                        all_entries.append({
                            "academic_term": meta["academic_term"],
                            "branch": meta["branch"],
                            "semester": meta["semester"],
                            "section": meta["section"],
                            "day_of_week": dnum,
                            **slot,
                            "start_time": st,
                            "end_time": et,
                            "source_sheet": grid.title,
                            "source_row": row_i + 1,
                            "source_cell": _excel_ref(row_i + 1, ci + 1, er + 1, ec + 1),
                        })
                        ci = ec + 1
            continue

        # Flat header timetable sheet
        if len(grid.rows) >= 2:
            hdr = [c.lower() for c in grid.rows[0]]
            d_c = next((i for i, h in enumerate(hdr) if h in ("day", "weekday", "day_of_week")), None)
            s_c = next((i for i, h in enumerate(hdr) if "subject" in h or "course" in h), None)
            st_c = next((i for i, h in enumerate(hdr) if "start" in h), None)
            et_c = next((i for i, h in enumerate(hdr) if "end" in h), None)
            if None not in (d_c, s_c, st_c, et_c):
                b_c = next((i for i, h in enumerate(hdr) if "branch" in h or "dept" in h), None)
                sem_c = next((i for i, h in enumerate(hdr) if "sem" in h), None)
                sec_c = next((i for i, h in enumerate(hdr) if "sec" in h), None)
                rm_c = next((i for i, h in enumerate(hdr) if "room" in h or "lab" in h), None)
                fac_c = next((i for i, h in enumerate(hdr) if "faculty" in h or "teacher" in h), None)
                cd_c = next((i for i, h in enumerate(hdr) if "code" in h), None)
                for r_idx, row in enumerate(grid.rows[1:], start=2):
                    d_raw = (row[d_c] if d_c < len(row) else "").strip().upper()  # type: ignore[index]
                    d_num = DAY_TOKEN_MAP.get(d_raw)
                    subj = (row[s_c] if s_c < len(row) else "").strip()  # type: ignore[index]
                    st = _parse_college_time_token(row[st_c] if st_c < len(row) else "")  # type: ignore[index]
                    et = _parse_college_time_token(row[et_c] if et_c < len(row) else "")  # type: ignore[index]
                    if d_num is None or not subj or not st or not et:
                        continue
                    br = canonicalize_branch((row[b_c] if b_c is not None and b_c < len(row) else "") or branch_hint or "UNSPECIFIED")
                    sm = semester_hint or 1
                    if sem_c is not None and sem_c < len(row) and row[sem_c].strip().isdigit():
                        sm = int(row[sem_c].strip())
                    sc = canonicalize_section((row[sec_c] if sec_c is not None and sec_c < len(row) else "") or section_hint or "01", branch=br)
                    if sc not in sections:
                        sections.append(sc)
                    all_entries.append({
                        "academic_term": None,
                        "branch": br,
                        "semester": sm,
                        "section": sc,
                        "day_of_week": d_num,
                        "subject_name": subj,
                        "subject_code": (row[cd_c] if cd_c is not None and cd_c < len(row) else "") or None,
                        "start_time": st,
                        "end_time": et,
                        "classroom": (row[rm_c] if rm_c is not None and rm_c < len(row) else "") or None,
                        "faculty": (row[fac_c] if fac_c is not None and fac_c < len(row) else "") or None,
                        "source_sheet": grid.title,
                        "source_row": r_idx,
                        "source_cell": _excel_ref(r_idx, s_c + 1),  # type: ignore[operator]
                        "confidence": "high",
                        "needs_review": False,
                        "review_note": None,
                    })

    flagged = [e for e in all_entries if e.get("needs_review")]
    if flagged:
        all_warnings.append(f"{len(flagged)} slot(s) flagged for admin verification due to missing/multi-room allocations.")

    return DeterministicTimetableOutput(
        handled=len(all_entries) > 0,
        entries=all_entries,
        warnings=list(dict.fromkeys(all_warnings)),
        sheets_inspected=len(grids),
        sections_detected=sections,
    )


_SRN_STRICT_PAT = re.compile(r"\b\d{2}SUU[A-Z]{2,8}\d{3,4}\b", flags=re.IGNORECASE)
_SRN_TYPO_PAT = re.compile(r"\b\d{2}[0-9A-Z]{1}UU[A-Z]{2,8}\d{3,4}\b", flags=re.IGNORECASE)
_SRN_RANGE_PAT = re.compile(
    r"\b(\d{2}[0-9A-Z]{1}UU[A-Z]{2,8})(\d{3,4})\s*(?:-|–|—|\bto\b)\s*(\d{2}[0-9A-Z]{1}UU[A-Z]{2,8})(\d{3,4})\b",
    flags=re.IGNORECASE,
)
_SUBJECT_CODE_PAT = re.compile(r"\b(\d{2}[A-Z]{2,6}\d{2,4}[A-Z]?)\b")
_ROOM_CELL_PAT = re.compile(
    r"^(?:[A-Z]{1,4}[- ]?\d{2,4}[A-Z]?|(?:ROOM|LH|HALL|LAB|CR|AUDITORIUM)[- ]*[A-Z0-9-]+)$",
    flags=re.IGNORECASE,
)
_SECTION_CELL_PAT = re.compile(r"^(?:\d{1,2})?[A-Z]{2,6}\d{1,2}$", flags=re.IGNORECASE)
_COUNT_CELL_PAT = re.compile(r"^\d{1,3}$")
_EXAM_TITLE_PAT = re.compile(
    r"\b(?:[IVX]{1,4}\s*[-–]?\s*)?(?:IA\s*[-–]?\s*[IVX0-9]+|SEE|CIE|INTERNAL\s+ASSESSMENT(?:\s*[-–]?\s*[IVX0-9]+)?|MID\s*[-–]?\s*TERM|SEMESTER\s+EXAM(?:INATION)?)\b",
    flags=re.IGNORECASE,
)
_TIME_RANGE_PAT = re.compile(
    r"(\d{1,2}[:.]\d{2}\s*(?:AM|PM)?)\s*(?:-|–|—|\bto\b)\s*(\d{1,2}[:.]\d{2}\s*(?:AM|PM)?)",
    flags=re.IGNORECASE,
)
_BANNER_SKIP_PAT = re.compile(
    r"^(?:sapthagiri|school\s+of|department\s+of|seating\s+arrangement|room\s+allotment|room\s+wise|page\s+\d+|date\s*:|time\s*:)",
    flags=re.IGNORECASE,
)


def _extract_exam_banner_metadata(
    banner_rows: list[list[Any]],
    page_text: str = "",
    exam_name_hint: str | None = None,
) -> dict[str, Any]:
    """Extract global/page exam metadata (date, start/end times, subject, exam title) from banner rows and page text."""
    meta: dict[str, Any] = {
        "exam_name": None,
        "exam_date": None,
        "start_time": None,
        "end_time": None,
        "subject_name": None,
        "subject_code": None,
    }

    lines: list[str] = []
    # Pair vertically stacked banner cells (e.g. subject code directly above subject name).
    col_cells: dict[int, list[str]] = {}
    for row in banner_rows:
        row_parts: list[str] = []
        for c_idx, cell in enumerate(row):
            cleaned = re.sub(r"\s+", " ", str(cell or "")).strip()
            if cleaned:
                row_parts.append(cleaned)
                col_cells.setdefault(c_idx, []).append(cleaned)
        if row_parts:
            lines.append(" | ".join(row_parts))

    if page_text:
        for line in page_text.splitlines()[:25]:
            cleaned = re.sub(r"\s+", " ", line).strip()
            if cleaned:
                lines.append(cleaned)

    combined_text = "\n".join(lines)

    # 1. Exam title (e.g. "III - IA-II", "IA-1", "SEE")
    for line in lines:
        for part in [p.strip() for p in line.split("|")]:
            m_exam = _EXAM_TITLE_PAT.search(part)
            if m_exam and not re.search(r"\b(?:school|department|seating)\b", part, flags=re.IGNORECASE):
                meta["exam_name"] = part[:100] if len(part) <= 45 else m_exam.group(0).strip()
                break
        if meta["exam_name"]:
            break
    if not meta["exam_name"] and exam_name_hint:
        meta["exam_name"] = exam_name_hint

    # 2. Exam date
    m_date_lbl = re.search(
        r"\bDate\s*[:\-]?\s*([0-9]{1,4}[-/.][0-9A-Za-z]{1,9}[-/.][0-9]{2,4}|[0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{2,4})",
        combined_text,
        flags=re.IGNORECASE,
    )
    if m_date_lbl:
        meta["exam_date"] = _parse_date_to_iso(m_date_lbl.group(1))
    if not meta["exam_date"]:
        for m_dt in re.finditer(r"\b\d{1,4}[-/]\d{1,2}[-/]\d{2,4}\b", combined_text):
            iso = _parse_date_to_iso(m_dt.group(0))
            if iso:
                meta["exam_date"] = iso
                break

    # 3. Start and end times (e.g. "Time: 2:00 PM - 3:30 PM")
    m_time_lbl = re.search(
        r"\bTime\s*[:\-]?\s*(\d{1,2}[:.]\d{2}\s*(?:AM|PM)?)\s*(?:-|–|—|\bto\b)\s*(\d{1,2}[:.]\d{2}\s*(?:AM|PM)?)",
        combined_text,
        flags=re.IGNORECASE,
    )
    m_time = m_time_lbl or _TIME_RANGE_PAT.search(combined_text)
    if m_time:
        raw_start, raw_end = m_time.group(1).strip(), m_time.group(2).strip()
        ampm_tail = re.search(r"\b(AM|PM)\b", raw_end, flags=re.IGNORECASE)
        if ampm_tail and not re.search(r"\b(AM|PM)\b", raw_start, flags=re.IGNORECASE):
            s_hr_m = re.match(r"(\d{1,2})", raw_start)
            if s_hr_m:
                s_hr = int(s_hr_m.group(1))
                if ampm_tail.group(1).upper() == "PM" and 1 <= s_hr <= 7:
                    raw_start = f"{raw_start} PM"
                elif s_hr < 12:
                    raw_start = f"{raw_start} {ampm_tail.group(1)}"
        meta["start_time"] = _parse_college_time_token(raw_start)
        meta["end_time"] = _parse_college_time_token(raw_end)

    # 4. Subject code + adjacent/labeled subject name
    for _c_idx, cell_stack in col_cells.items():
        for i, val in enumerate(cell_stack):
            m_code = _SUBJECT_CODE_PAT.search(val)
            if m_code and "SUU" not in val.upper() and not _SRN_STRICT_PAT.search(val):
                meta["subject_code"] = m_code.group(1).upper()
                rem = re.sub(r"^.*?" + re.escape(m_code.group(1)) + r"\s*[-:–]?\s*", "", val).strip()
                if rem and len(rem) >= 3 and not _BANNER_SKIP_PAT.search(rem):
                    meta["subject_name"] = rem[:140]
                elif i + 1 < len(cell_stack):
                    below = cell_stack[i + 1]
                    if (
                        len(below) >= 3
                        and not _BANNER_SKIP_PAT.search(below)
                        and not _TIME_RANGE_PAT.search(below)
                        and not _SUBJECT_CODE_PAT.search(below)
                    ):
                        meta["subject_name"] = below[:140]
                break
        if meta["subject_code"]:
            break

    if not meta["subject_code"]:
        for m_c in _SUBJECT_CODE_PAT.finditer(combined_text):
            tok = m_c.group(1).upper()
            if "SUU" not in tok:
                meta["subject_code"] = tok
                break

    if not meta["subject_name"]:
        m_subj_lbl = re.search(
            r"\b(?:Subject|Course)(?:\s+Name)?\s*[:\-]\s*([^\n|]{3,100})",
            combined_text,
            flags=re.IGNORECASE,
        )
        if m_subj_lbl:
            cand = m_subj_lbl.group(1).strip()
            if meta["subject_code"]:
                cand = cand.replace(meta["subject_code"], "").strip(" -:")
            if len(cand) >= 3:
                meta["subject_name"] = cand[:140]

    return meta


def _detect_seating_header(row: list[Any]) -> dict[str, int] | None:
    """Detect whether a table row is an exam seating header and map column indices dynamically."""
    joined = " ".join(str(c or "") for c in row)
    if _SRN_STRICT_PAT.search(joined) or _SRN_TYPO_PAT.search(joined):
        return None

    col_map: dict[str, int] = {}
    for i, cell in enumerate(row):
        h = re.sub(r"\s+", " ", str(cell or "").lower()).strip()
        if not h:
            continue
        if any(k in h for k in ("srn", "usn", "reg no", "reg.no", "registration", "roll no", "roll number")):
            col_map.setdefault("srn", i)
        elif "name" in h and "exam" not in h and "subject" not in h and "course" not in h and "faculty" not in h:
            col_map.setdefault("name", i)
        elif any(k in h for k in ("room", "hall", "venue", "lab")):
            col_map.setdefault("room", i)
        elif any(k in h for k in ("seat", "bench", "desk")):
            col_map.setdefault("seat", i)
        elif any(k in h for k in ("block", "floor", "building", "wing")):
            col_map.setdefault("block", i)
        elif any(k in h for k in ("count", "total", "strength", "qty", "no. of")):
            col_map.setdefault("count", i)
        elif any(k in h for k in ("section", "sec", "batch", "branch")):
            col_map.setdefault("section", i)
        elif "date" in h:
            col_map.setdefault("date", i)
        elif ("subject" in h or "course" in h or "paper" in h) and "code" in h:
            col_map.setdefault("subject_code", i)
        elif "subject" in h or "course" in h or "paper" in h:
            col_map.setdefault("subject", i)
        elif any(k in h for k in ("time", "timing", "slot", "session")):
            col_map.setdefault("time", i)
        elif "exam" in h:
            col_map.setdefault("exam", i)

    if len(col_map) >= 2 and ("srn" in col_map or "room" in col_map or "seat" in col_map):
        return col_map
    return None


def _infer_col_map_from_rows(
    rows: list[list[Any]],
    user_srn_pat: re.Pattern[str] | None = None,
) -> dict[str, int]:
    """Infer column semantics by cell content for headerless continuation pages or unusual sheets."""
    sample = rows[:8]
    if not sample:
        return {}
    max_cols = max((len(r) for r in sample), default=0)
    scores: dict[int, dict[str, int]] = {
        c: {"srn": 0, "room": 0, "count": 0, "section": 0, "date": 0, "time": 0, "non_empty": 0}
        for c in range(max_cols)
    }

    for r in sample:
        for c in range(len(r)):
            val = re.sub(r"\s+", " ", str(r[c] or "")).strip()
            if not val:
                continue
            scores[c]["non_empty"] += 1
            if _SRN_STRICT_PAT.search(val) or _SRN_TYPO_PAT.search(val) or (user_srn_pat and user_srn_pat.search(val)):
                scores[c]["srn"] += 1
            elif _COUNT_CELL_PAT.match(val):
                scores[c]["count"] += 1
            elif _ROOM_CELL_PAT.match(val):
                scores[c]["room"] += 1
            elif _SECTION_CELL_PAT.match(val):
                scores[c]["section"] += 1
            elif _parse_date_to_iso(val):
                scores[c]["date"] += 1
            elif _TIME_RANGE_PAT.search(val):
                scores[c]["time"] += 1

    inferred: dict[str, int] = {}
    for role in ("srn", "room", "count", "section", "date", "time"):
        best_col = None
        best_hits = 0
        for c, st in scores.items():
            if c in inferred.values():
                continue
            ne = st["non_empty"]
            if ne > 0 and st[role] > best_hits and st[role] >= max(1, (ne + 1) // 2):
                best_col = c
                best_hits = st[role]
        if best_col is not None:
            inferred[role] = best_col
    return inferred


def _collect_cell_srns(
    cell_text: str,
    user_srn_pat: re.Pattern[str] | None,
    exclude_codes: set[str] | None = None,
    allow_generic_ids: bool = False,
) -> list[tuple[str, bool, str | None]]:
    """Return list of (srn, is_flagged_typo_or_range, note) found inside text, preserving near-miss typos for review."""
    found: list[tuple[str, bool, str | None]] = []
    seen_here: set[str] = set()
    blocked = {c.upper() for c in (exclude_codes or set()) if c}

    working = cell_text
    for m_rng in _SRN_RANGE_PAT.finditer(cell_text):
        p1, n1_str, p2, n2_str = m_rng.group(1).upper(), m_rng.group(2), m_rng.group(3).upper(), m_rng.group(4)
        n1, n2 = int(n1_str), int(n2_str)
        if p1 == p2 and 0 < (n2 - n1) <= 120:
            width = max(len(n1_str), len(n2_str))
            for num in range(n1, n2 + 1):
                srn = f"{p1}{num:0{width}d}"
                is_typo = not bool(_SRN_STRICT_PAT.fullmatch(srn) or (user_srn_pat and user_srn_pat.fullmatch(srn)))
                note = "Expanded from SRN range" if not is_typo else "Expanded from range with possible prefix typo"
                if srn not in seen_here and srn not in blocked:
                    seen_here.add(srn)
                    found.append((srn, is_typo, note))
            working = working.replace(m_rng.group(0), " ")

    for m in _SRN_TYPO_PAT.finditer(working):
        tok = m.group(0).upper()
        if tok in blocked:
            continue
        is_strict = bool(_SRN_STRICT_PAT.fullmatch(tok) or (user_srn_pat and user_srn_pat.fullmatch(tok)))
        if tok not in seen_here:
            seen_here.add(tok)
            if is_strict:
                found.append((tok, False, None))
            else:
                found.append((
                    tok,
                    True,
                    f"Possible OCR/source typo in SRN '{tok}' (verify 'SUU' / digit vs letter).",
                ))

    if user_srn_pat:
        for m in user_srn_pat.finditer(working):
            tok = re.sub(r"\s+", "", m.group(0)).upper()
            if tok in blocked:
                continue
            if tok not in seen_here:
                seen_here.add(tok)
                found.append((tok, False, None))

    if allow_generic_ids and not found:
        for part in re.split(r"[,;\n\s]+", working):
            tok = part.strip().upper()
            if tok and tok not in blocked and re.fullmatch(r"(?=.*\d)[A-Z0-9_-]{5,24}", tok):
                if tok not in seen_here:
                    seen_here.add(tok)
                    found.append((tok, False, None))

    return found


def apply_exam_seating_layout_map(
    tables: list[dict[str, Any]],
    layout_map: dict[str, Any],
    srn_regex: str,
    exam_name_hint: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Deterministically apply an AI-suggested or user-configured TableLayoutMap across all tables/rows."""
    return extract_exam_seating_smart(
        tables=tables,
        text="",
        srn_regex=srn_regex,
        exam_name_hint=exam_name_hint,
        custom_layout_map=layout_map,
    )


def extract_exam_seating_smart(
    tables: list[dict[str, Any]],
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
    custom_layout_map: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Universal self-adapting exam seating extractor: handles banners, dynamic headers, multi-page headerless tables, and audits."""
    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_keys: set[tuple[str, str | None, str | None, str | None]] = set()

    try:
        inner_regex = (srn_regex or "").strip().lstrip("^").rstrip("$")
        user_srn_pat = re.compile(rf"\b{inner_regex}\b", flags=re.IGNORECASE) if inner_regex else None
    except re.error:
        user_srn_pat = None

    top_banner_rows = (tables[0].get("rows") or [])[:8] if tables else []
    active_banner = _extract_exam_banner_metadata(top_banner_rows, page_text=text, exam_name_hint=exam_name_hint)
    if custom_layout_map:
        for k in ("exam_name", "exam_date", "start_time", "end_time", "subject_name", "subject_code"):
            if custom_layout_map.get(k):
                active_banner[k] = custom_layout_map[k]

    active_col_map: dict[str, int] | None = None
    if custom_layout_map:
        seeded: dict[str, int] = {}
        for role, key in (
            ("srn", "srn_col"),
            ("room", "room_col"),
            ("seat", "seat_col"),
            ("name", "name_col"),
            ("count", "count_col"),
            ("section", "section_col"),
            ("date", "date_col"),
            ("time", "time_col"),
            ("subject", "subject_col"),
            ("subject_code", "subject_code_col"),
            ("block", "block_col"),
        ):
            val = custom_layout_map.get(key)
            if isinstance(val, int) and val >= 0:
                seeded[role] = val
        if seeded:
            active_col_map = seeded

    for tbl in tables:
        rows = tbl.get("rows") or []
        if not rows:
            continue

        header_idx: int | None = None
        detected_map: dict[str, int] | None = None

        if custom_layout_map and isinstance(custom_layout_map.get("header_row_index"), int) and active_col_map:
            h_idx = int(custom_layout_map["header_row_index"])
            if 0 <= h_idx < len(rows):
                header_idx = h_idx
                detected_map = dict(active_col_map)

        if detected_map is None:
            for r_i in range(min(16, len(rows))):
                cand_map = _detect_seating_header(rows[r_i])
                if cand_map:
                    header_idx = r_i
                    detected_map = cand_map
                    break

        if detected_map is not None and header_idx is not None:
            if header_idx > 0:
                tbl_banner = _extract_exam_banner_metadata(rows[:header_idx], page_text="", exam_name_hint=exam_name_hint)
                for k, v in tbl_banner.items():
                    if v:
                        active_banner[k] = v
            col_map = detected_map
            active_col_map = detected_map
            data_start = header_idx + 1
        else:
            first_data_idx = 0
            for r_i in range(min(8, len(rows))):
                r_txt = " ".join(str(c or "") for c in rows[r_i])
                if _SRN_STRICT_PAT.search(r_txt) or _SRN_TYPO_PAT.search(r_txt) or (user_srn_pat and user_srn_pat.search(r_txt)):
                    first_data_idx = r_i
                    break
            if first_data_idx > 0:
                tbl_banner = _extract_exam_banner_metadata(rows[:first_data_idx], page_text="", exam_name_hint=exam_name_hint)
                for k, v in tbl_banner.items():
                    if v:
                        active_banner[k] = v
            data_rows_sample = rows[first_data_idx:]
            inferred_map = _infer_col_map_from_rows(data_rows_sample, user_srn_pat=user_srn_pat)

            if active_col_map:
                max_row_len = max((len(r) for r in data_rows_sample[:5]), default=0)
                col_map = {k: v for k, v in active_col_map.items() if v < max_row_len}
                for role, c_idx in inferred_map.items():
                    col_map.setdefault(role, c_idx)
            else:
                col_map = inferred_map
            data_start = first_data_idx

        srn_col = col_map.get("srn")
        name_col = col_map.get("name")
        room_col = col_map.get("room")
        seat_col = col_map.get("seat")
        count_col = col_map.get("count")
        section_col = col_map.get("section")
        date_col = col_map.get("date")
        subj_col = col_map.get("subject")
        subj_code_col = col_map.get("subject_code")
        time_col = col_map.get("time")
        block_col = col_map.get("block")
        exam_col = col_map.get("exam")

        last_room_val: str | None = None
        sheet_label = tbl.get("source_sheet") or (f"Page {tbl['source_page']}" if tbl.get("source_page") else None)

        for r_idx, row in enumerate(rows[data_start:], start=data_start + 1):
            row_subj_code = (
                re.sub(r"\s+", "", str(row[subj_code_col] or "")).strip().upper()
                if subj_code_col is not None and subj_code_col < len(row) and str(row[subj_code_col] or "").strip()
                else None
            )
            excl = {c for c in (active_banner.get("subject_code"), row_subj_code) if c}
            if srn_col is not None and srn_col < len(row):
                row_srns = _collect_cell_srns(
                    str(row[srn_col] or ""),
                    user_srn_pat,
                    exclude_codes=excl,
                    allow_generic_ids=bool(custom_layout_map and "srn_col" in custom_layout_map),
                )
            else:
                row_srns = []
            if not row_srns and not custom_layout_map:
                joined = " ".join(str(x or "") for x in row)
                row_srns = _collect_cell_srns(joined, user_srn_pat, exclude_codes=excl)
            if not row_srns:
                continue

            raw_room = re.sub(r"\s+", " ", str(row[room_col] or "")).strip() if room_col is not None and room_col < len(row) else ""
            raw_seat = re.sub(r"\s+", " ", str(row[seat_col] or "")).strip() if seat_col is not None and seat_col < len(row) else ""

            if not raw_room and last_room_val and seat_col is None and (
                len(row_srns) > 1 or (section_col is not None and count_col is not None and not str(row[count_col] or "").strip())
            ):
                raw_room = last_room_val
            elif raw_room:
                last_room_val = raw_room

            expected_count: int | None = None
            count_mismatch_note: str | None = None
            if count_col is not None and count_col < len(row):
                c_str = str(row[count_col] or "").strip()
                if c_str.isdigit():
                    expected_count = int(c_str)
                    if expected_count > 0 and len(row_srns) != expected_count:
                        count_mismatch_note = (
                            f"Room {raw_room or '?'} count check: sheet lists Count={expected_count}, "
                            f"extracted {len(row_srns)} SRNs ({sheet_label or 'table'} row {tbl.get('start_row', 0) + r_idx})."
                        )
                        warnings.append(count_mismatch_note)

            row_date = None
            if date_col is not None and date_col < len(row):
                row_date = _parse_date_to_iso(str(row[date_col] or "").strip())
            iso_date = row_date or active_banner.get("exam_date")

            start_val = active_banner.get("start_time")
            end_val = active_banner.get("end_time")
            if time_col is not None and time_col < len(row):
                t_raw = str(row[time_col] or "").strip()
                m_t = _TIME_RANGE_PAT.search(t_raw)
                if m_t:
                    s_parsed = _parse_college_time_token(m_t.group(1))
                    e_parsed = _parse_college_time_token(m_t.group(2))
                    if s_parsed:
                        start_val = s_parsed
                    if e_parsed:
                        end_val = e_parsed
                else:
                    s_single = _parse_college_time_token(t_raw)
                    if s_single:
                        start_val = s_single

            subj_name = (
                re.sub(r"\s+", " ", str(row[subj_col] or "")).strip()
                if subj_col is not None and subj_col < len(row) and str(row[subj_col] or "").strip()
                else active_banner.get("subject_name")
            )
            subj_code = (
                re.sub(r"\s+", "", str(row[subj_code_col] or "")).strip().upper()
                if subj_code_col is not None and subj_code_col < len(row) and str(row[subj_code_col] or "").strip()
                else active_banner.get("subject_code")
            )
            row_exam = (
                re.sub(r"\s+", " ", str(row[exam_col] or "")).strip()
                if exam_col is not None and exam_col < len(row) and str(row[exam_col] or "").strip()
                else active_banner.get("exam_name")
            )
            row_section = (
                re.sub(r"\s+", " ", str(row[section_col] or "")).strip()
                if section_col is not None and section_col < len(row) and str(row[section_col] or "").strip()
                else None
            )
            block_val = (
                re.sub(r"\s+", " ", str(row[block_col] or "")).strip()
                if block_col is not None and block_col < len(row) and str(row[block_col] or "").strip()
                else None
            )
            if not block_val and row_section and not seat_col:
                block_val = f"Section {row_section}"

            student_name = (
                re.sub(r"\s+", " ", str(row[name_col] or "")).strip()
                if name_col is not None and name_col < len(row) and str(row[name_col] or "").strip()
                else None
            )

            for srn_raw, is_flagged_srn, srn_note in row_srns:
                key = (srn_raw, iso_date, start_val, raw_room or None)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                missing_room = not bool(raw_room or raw_seat)
                needs_rev = missing_room or is_flagged_srn or bool(count_mismatch_note)
                if is_flagged_srn:
                    conf = "low"
                    warnings.append(f"{srn_note} (Room {raw_room or 'Unknown'}, {sheet_label or 'table'}).")
                elif missing_room or count_mismatch_note:
                    conf = "medium"
                else:
                    conf = "high"

                notes = [n for n in (srn_note, count_mismatch_note, "Verify room/seat assignment" if missing_room else None) if n]
                entries.append({
                    "exam_name": row_exam,
                    "exam_date": iso_date,
                    "start_time": start_val,
                    "end_time": end_val,
                    "srn": srn_raw,
                    "student_name": student_name,
                    "subject_name": subj_name,
                    "subject_code": subj_code,
                    "room_number": raw_room or None,
                    "seat_number": raw_seat or None,
                    "block_or_floor": block_val,
                    "source_sheet": sheet_label,
                    "source_row": tbl.get("start_row", 0) + r_idx,
                    "source_cell": None,
                    "confidence": conf,
                    "needs_review": needs_rev,
                    "review_note": "; ".join(notes) if notes else None,
                })

    if not entries and text and not custom_layout_map:
        current_room: str | None = None
        current_section: str | None = None
        room_header_line_pat = re.compile(
            r"^(?:Room\s*[:#-]?\s*)?([A-Z]{1,3}[- ]?\d{2,4}[A-Z]?)\s+(\d{1,3})\s+([A-Z0-9_-]{2,15})\b",
            flags=re.IGNORECASE,
        )
        for line_no, line in enumerate(text.splitlines(), start=1):
            clean_line = re.sub(r"\s+", " ", line).strip()
            if not clean_line:
                continue

            excl_txt = {c for c in (active_banner.get("subject_code"),) if c}
            m_rh = room_header_line_pat.match(clean_line)
            if m_rh and not _SRN_STRICT_PAT.search(m_rh.group(1)):
                current_room = m_rh.group(1).upper()
                current_section = m_rh.group(3).upper()
                remainder = clean_line[m_rh.end():]
                line_srns = _collect_cell_srns(remainder, user_srn_pat, exclude_codes=excl_txt)
            else:
                line_srns = _collect_cell_srns(clean_line, user_srn_pat, exclude_codes=excl_txt)

            if not line_srns:
                continue

            room_m = re.search(r"\b(?:room|hall|lab|cr)\s*[:\-]?\s*([A-Z0-9\-]+)", clean_line, flags=re.I)
            seat_m = re.search(r"\b(?:seat|bench)\s*[:\-]?\s*([A-Z0-9\-]+)", clean_line, flags=re.I)
            room_val = room_m.group(1) if room_m else current_room
            seat_val = seat_m.group(1) if seat_m else None

            for srn_raw, is_flagged_srn, srn_note in line_srns:
                key = (srn_raw, active_banner.get("exam_date"), active_banner.get("start_time"), room_val)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                needs_rev = (not bool(room_val or seat_val)) or is_flagged_srn
                entries.append({
                    "exam_name": active_banner.get("exam_name"),
                    "exam_date": active_banner.get("exam_date"),
                    "start_time": active_banner.get("start_time"),
                    "end_time": active_banner.get("end_time"),
                    "srn": srn_raw,
                    "student_name": None,
                    "subject_name": active_banner.get("subject_name"),
                    "subject_code": active_banner.get("subject_code"),
                    "room_number": room_val,
                    "seat_number": seat_val,
                    "block_or_floor": f"Section {current_section}" if current_section and not seat_val else None,
                    "source_sheet": None,
                    "source_row": line_no,
                    "source_cell": None,
                    "confidence": "low" if is_flagged_srn else ("high" if (room_val or seat_val) else "medium"),
                    "needs_review": needs_rev,
                    "review_note": srn_note or (None if (room_val or seat_val) else "Extracted from text line; confirm exam date/room/seat."),
                })

    dedup_warnings: list[str] = []
    for w in warnings:
        if w not in dedup_warnings:
            dedup_warnings.append(w)
    return entries, dedup_warnings


def extract_exam_seating_from_tables_and_text(
    tables: list[dict[str, Any]],
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
    warnings_out: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically extract individual SRN seating rows from spreadsheet/PDF tables without AI."""
    entries, ex_warnings = extract_exam_seating_smart(
        tables=tables,
        text=text,
        srn_regex=srn_regex,
        exam_name_hint=exam_name_hint,
    )
    if warnings_out is not None:
        for w in ex_warnings:
            if w not in warnings_out:
                warnings_out.append(w)
    return entries


def _parse_date_to_iso(raw: str) -> str | None:
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract_academic_calendar_records(
    tables: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Extract academic calendar dates & events deterministically from tables and date-bearing lines."""
    events: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    date_pat = re.compile(
        r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
        flags=re.IGNORECASE,
    )

    for tbl in tables:
        rows = tbl.get("rows") or []
        for idx, row in enumerate(rows, start=1):
            joined = " | ".join(str(c or "").strip() for c in row if str(c or "").strip())
            dm = date_pat.search(joined)
            if dm and len(joined) > len(dm.group(0)) + 3:
                iso = _parse_date_to_iso(dm.group(1))
                title = re.sub(re.escape(dm.group(0)), "", joined).strip(" |-:")[:200]
                if not title:
                    continue
                low = title.lower()
                etype = "holiday" if "holiday" in low or "vacation" in low else ("exam" if any(k in low for k in ("cie", "exam", "see", "practical")) else "academic")
                key = (title.lower(), iso)
                if key not in seen:
                    seen.add(key)
                    events.append({
                        "event_title": title,
                        "event_type": etype,
                        "start_date": iso,
                        "end_date": iso,
                        "source_sheet": tbl.get("source_sheet"),
                        "source_page": tbl.get("source_page"),
                        "source_row": idx,
                        "confidence": "high" if iso else "medium",
                        "needs_review": iso is None,
                    })

    for ch in chunks:
        for line in (ch.get("chunk_text") or "").splitlines():
            dm = date_pat.search(line)
            if not dm:
                continue
            iso = _parse_date_to_iso(dm.group(1))
            title = re.sub(re.escape(dm.group(0)), "", line).strip(" |-:")[:200]
            if len(title) < 4:
                continue
            low = title.lower()
            etype = "holiday" if "holiday" in low else ("exam" if any(k in low for k in ("cie", "exam", "see", "submission")) else "academic")
            key = (title.lower(), iso)
            if key not in seen:
                seen.add(key)
                events.append({
                    "event_title": title,
                    "event_type": etype,
                    "start_date": iso,
                    "end_date": iso,
                    "source_sheet": ch.get("source_sheet"),
                    "source_page": ch.get("source_page"),
                    "source_row": ch.get("source_row"),
                    "confidence": "high" if iso else "medium",
                    "needs_review": iso is None,
                })
    return events
