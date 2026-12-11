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


def extract_exam_seating_from_tables_and_text(
    tables: list[dict[str, Any]],
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Deterministically extract individual SRN seating rows from spreadsheet/PDF tables without AI."""
    entries: list[dict[str, Any]] = []
    srn_pat = re.compile(r"\b\d{2}SUU[A-Z]{2,8}\d{3,4}\b", flags=re.IGNORECASE)

    for tbl in tables:
        rows = tbl.get("rows") or []
        if not rows:
            continue
        hdr = [str(c or "").lower() for c in rows[0]]
        srn_col = next((i for i, h in enumerate(hdr) if any(k in h for k in ("srn", "usn", "reg"))), None)
        name_col = next((i for i, h in enumerate(hdr) if "name" in h and "exam" not in h and "subject" not in h), None)
        room_col = next((i for i, h in enumerate(hdr) if "room" in h or "hall" in h), None)
        seat_col = next((i for i, h in enumerate(hdr) if "seat" in h or "bench" in h), None)
        date_col = next((i for i, h in enumerate(hdr) if "date" in h), None)
        subj_col = next((i for i, h in enumerate(hdr) if "subject" in h or "course" in h), None)
        start_col = next((i for i, h in enumerate(hdr) if "time" in h or "start" in h), None)
        block_col = next((i for i, h in enumerate(hdr) if "block" in h or "floor" in h), None)

        data_start = 1 if (srn_col is not None or room_col is not None or seat_col is not None) else 0
        for r_idx, row in enumerate(rows[data_start:], start=data_start + 1):
            joined = " ".join(str(x or "") for x in row)
            srn_matches = srn_pat.findall(joined)
            if srn_col is not None and srn_col < len(row) and not srn_matches:
                cand = re.sub(r"\s+", "", str(row[srn_col] or "")).upper()
                if re.match(srn_regex, cand):
                    srn_matches = [cand]
            for srn_raw in srn_matches:
                room_val = str(row[room_col]).strip() if room_col is not None and room_col < len(row) else ""
                seat_val = str(row[seat_col]).strip() if seat_col is not None and seat_col < len(row) else ""
                needs = not bool(room_val or seat_val)
                raw_date = str(row[date_col]).strip() if date_col is not None and date_col < len(row) else ""
                iso_date = _parse_date_to_iso(raw_date)
                start_val = _parse_college_time_token(str(row[start_col]).split("-")[0]) if start_col is not None and start_col < len(row) else None
                entries.append({
                    "exam_name": exam_name_hint,
                    "exam_date": iso_date,
                    "start_time": start_val,
                    "end_time": None,
                    "srn": srn_raw.upper(),
                    "student_name": str(row[name_col]).strip() if name_col is not None and name_col < len(row) and str(row[name_col]).strip() else None,
                    "subject_name": str(row[subj_col]).strip() if subj_col is not None and subj_col < len(row) and str(row[subj_col]).strip() else None,
                    "subject_code": None,
                    "room_number": room_val or None,
                    "seat_number": seat_val or None,
                    "block_or_floor": str(row[block_col]).strip() if block_col is not None and block_col < len(row) and str(row[block_col]).strip() else None,
                    "source_sheet": tbl.get("source_sheet"),
                    "source_row": tbl.get("start_row", 0) + r_idx,
                    "source_cell": None,
                    "confidence": "high" if not needs else "medium",
                    "needs_review": needs,
                    "review_note": None if not needs else "Verify room/seat assignment",
                })

    if not entries:
        # Check free text lines containing explicit SRNs + Room/Seat hints
        for line in text.splitlines():
            m_srn = srn_pat.search(line)
            if m_srn:
                room_m = re.search(r"\b(?:room|hall)\s*[:\-]?\s*([A-Z0-9\-]+)", line, flags=re.I)
                seat_m = re.search(r"\b(?:seat|bench)\s*[:\-]?\s*([A-Z0-9\-]+)", line, flags=re.I)
                entries.append({
                    "exam_name": exam_name_hint,
                    "exam_date": None,
                    "start_time": None,
                    "end_time": None,
                    "srn": m_srn.group(0).upper(),
                    "student_name": None,
                    "subject_name": None,
                    "subject_code": None,
                    "room_number": room_m.group(1) if room_m else None,
                    "seat_number": seat_m.group(1) if seat_m else None,
                    "block_or_floor": None,
                    "source_sheet": None,
                    "source_row": None,
                    "source_cell": None,
                    "confidence": "medium" if (room_m or seat_m) else "low",
                    "needs_review": not bool(room_m and seat_m),
                    "review_note": "Extracted from text line; confirm exam date/room/seat.",
                })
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
