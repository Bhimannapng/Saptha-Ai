"""Deterministic cloud-side extraction helpers for exam seating, calendars, and notices (0 AI tokens)."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from typing import Any

import openpyxl
import xlrd

from app.services.ai_engine import estimate_cost_usd, normalize_hhmm


def _parse_date_to_iso(raw: str) -> str | None:
    """Best-effort parse of common academic date formats into ISO YYYY-MM-DD."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _read_tabular_sheets(file_type: str, data: bytes) -> list[tuple[str, list[list[str]]]]:
    """Extract clean string rows from CSV, XLSX, or XLS uploads without AI calls."""
    if file_type == "csv":
        decoded = data.decode("utf-8-sig", errors="replace")
        rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(decoded)) if any(c.strip() for c in row)]
        return [("CSV", rows)] if rows else []

    if file_type == "xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        out: list[tuple[str, list[list[str]]]] = []
        for ws in wb.worksheets:
            max_r, max_c = ws.max_row or 0, ws.max_column or 0
            if max_r == 0 or max_c == 0:
                continue
            rows = [
                [str(ws.cell(row=r, column=c).value or "").strip() for c in range(1, max_c + 1)]
                for r in range(1, max_r + 1)
            ]
            clean_rows = [r for r in rows if any(r)]
            if clean_rows:
                out.append((ws.title, clean_rows))
        return out

    if file_type == "xls":
        wb = xlrd.open_workbook(file_contents=data)
        out = []
        for ws in wb.sheets():
            rows = [[str(ws.cell_value(r, c) or "").strip() for c in range(ws.ncols)] for r in range(ws.nrows)]
            clean_rows = [r for r in rows if any(r)]
            if clean_rows:
                out.append((ws.name, clean_rows))
        return out

    return []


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


def _parse_exam_time_token(token: str | None) -> str | None:
    s = re.sub(r"\s+", " ", str(token or "")).strip()
    if not s:
        return None
    s = s.replace(".", ":")
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)?$", s, flags=re.IGNORECASE)
    if not m:
        return normalize_hhmm(s)
    hr, mn = int(m.group(1)), int(m.group(2))
    ampm = (m.group(3) or "").upper()
    if ampm == "PM" and hr < 12:
        hr += 12
    elif ampm == "AM" and hr == 12:
        hr = 0
    if 0 <= hr <= 23 and 0 <= mn <= 59:
        return f"{hr:02d}:{mn:02d}"
    return None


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
        meta["start_time"] = _parse_exam_time_token(raw_start)
        meta["end_time"] = _parse_exam_time_token(raw_end)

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
        best_col, best_hits = None, 0
        for c, st in scores.items():
            if c in inferred.values():
                continue
            ne = st["non_empty"]
            if ne > 0 and st[role] > best_hits and st[role] >= max(1, (ne + 1) // 2):
                best_col, best_hits = c, st[role]
        if best_col is not None:
            inferred[role] = best_col
    return inferred


def _collect_cell_srns(
    cell_text: str,
    user_srn_pat: re.Pattern[str] | None,
    exclude_codes: set[str] | None = None,
    allow_generic_ids: bool = False,
) -> list[tuple[str, bool, str | None]]:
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
                found.append((tok, True, f"Possible OCR/source typo in SRN '{tok}' (verify 'SUU' / digit vs letter)."))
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


def extract_exam_seating_smart(
    tables: list[dict[str, Any]],
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
    custom_layout_map: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Universal self-adapting exam seating extractor over tables (XLSX/CSV/stored PDF) and plain text."""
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

            row_date = _parse_date_to_iso(str(row[date_col] or "").strip()) if date_col is not None and date_col < len(row) else None
            iso_date = row_date or active_banner.get("exam_date")

            start_val = active_banner.get("start_time")
            end_val = active_banner.get("end_time")
            if time_col is not None and time_col < len(row):
                t_raw = str(row[time_col] or "").strip()
                m_t = _TIME_RANGE_PAT.search(t_raw)
                if m_t:
                    s_parsed = _parse_exam_time_token(m_t.group(1))
                    e_parsed = _parse_exam_time_token(m_t.group(2))
                    if s_parsed:
                        start_val = s_parsed
                    if e_parsed:
                        end_val = e_parsed
                else:
                    s_single = _parse_exam_time_token(t_raw)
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
                line_srns = _collect_cell_srns(clean_line[m_rh.end():], user_srn_pat, exclude_codes=excl_txt)
            else:
                line_srns = _collect_cell_srns(clean_line, user_srn_pat, exclude_codes=excl_txt)
            if not line_srns:
                continue

            rm = re.search(r"\b(?:room|hall|lab|cr)\s*[:\-]?\s*([A-Z0-9\-]+)", clean_line, flags=re.I)
            sm = re.search(r"\b(?:seat|bench)\s*[:\-]?\s*([A-Z0-9\-]+)", clean_line, flags=re.I)
            room_val = rm.group(1) if rm else current_room
            seat_val = sm.group(1) if sm else None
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


def extract_exam_seating_deterministically(
    file_type: str,
    data: bytes,
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
    stored_tables: list[dict[str, Any]] | None = None,
    warnings_out: list[str] | None = None,
    custom_layout_map: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Parse exam seating records from stored tables, XLSX/XLS/CSV sheets, or PDF/OCR lines with 0 AI tokens."""
    tables: list[dict[str, Any]] = list(stored_tables or [])
    for sheet_name, rows in _read_tabular_sheets(file_type, data):
        if rows:
            tables.append({"source_sheet": sheet_name, "source_page": None, "start_row": 0, "rows": rows})

    entries, ex_warnings = extract_exam_seating_smart(
        tables=tables,
        text=text,
        srn_regex=srn_regex,
        exam_name_hint=exam_name_hint,
        custom_layout_map=custom_layout_map,
    )
    if warnings_out is not None:
        for w in ex_warnings:
            if w not in warnings_out:
                warnings_out.append(w)
    return entries


def extract_academic_calendar_deterministically(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract academic calendar dates and event names locally without calling Gemini."""
    events: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    date_pat = re.compile(
        r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
        flags=re.IGNORECASE,
    )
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
            etype = "holiday" if "holiday" in low or "vacation" in low else ("exam" if any(k in low for k in ("cie", "exam", "see")) else "academic")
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


def build_deterministic_universal_records(
    doc_category: str,
    title: str,
    chunks: list[dict[str, Any]],
    branch_hint: str | None = None,
    semester_hint: int | None = None,
    section_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Create searchable university_records directly from extracted chunks with 0 AI tokens."""
    records: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for ch in chunks[:15]:
        rec_title = (ch.get("heading") or title)[:160]
        if rec_title in seen_titles and len(chunks) > 1:
            rec_title = f"{rec_title} (Part {int(ch.get('chunk_index', 0)) + 1})"
        seen_titles.add(rec_title)
        records.append({
            "record_type": doc_category if doc_category != "unclassified" else "general",
            "title": rec_title,
            "branch": branch_hint,
            "semester": semester_hint,
            "section": section_hint,
            "event_date": None,
            "details": {"extraction_method": ch.get("extraction_method") or "text"},
            "summary_text": (ch.get("chunk_text") or "")[:450],
            "source_sheet": ch.get("source_sheet"),
            "source_page": ch.get("source_page"),
            "source_slide": ch.get("source_slide"),
            "source_row": ch.get("source_row"),
            "confidence": "high",
            "needs_review": False,
            "review_note": None,
        })
    return records


def estimate_cloud_ai_cost(model_name: str, text_len: int, raw_bytes_len: int, needs_ocr: bool) -> dict[str, Any]:
    """Estimate Gemini input/output tokens and USD cost before explicit admin approval."""
    if needs_ocr:
        est_in = max(600, min(9000, raw_bytes_len // 350 + 500))
    else:
        est_in = max(250, min(12000, text_len // 4 + 350))
    est_out = 700
    est_cost = estimate_cost_usd(model_name, est_in, est_out)
    return {
        "model": model_name,
        "estimated_input_tokens": est_in,
        "estimated_output_tokens": est_out,
        "estimated_cost_usd": est_cost,
    }
