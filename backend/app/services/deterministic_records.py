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


def extract_exam_seating_deterministically(
    file_type: str,
    data: bytes,
    text: str,
    srn_regex: str,
    exam_name_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Parse exam seating records from CSV/XLSX/XLS/structured lines with 0 Gemini tokens."""
    entries: list[dict[str, Any]] = []
    srn_pat = re.compile(r"\b\d{2}[A-Z]{3,8}\d{3,4}\b", flags=re.IGNORECASE)
    custom_pat = re.compile(srn_regex, flags=re.IGNORECASE)

    for sheet_name, rows in _read_tabular_sheets(file_type, data):
        if len(rows) < 1:
            continue
        hdr = [h.lower() for h in rows[0]]
        srn_col = next((i for i, h in enumerate(hdr) if "srn" in h or "usn" in h or "reg" in h), None)
        name_col = next((i for i, h in enumerate(hdr) if "name" in h and "subject" not in h and "course" not in h and "exam" not in h), None)
        room_col = next((i for i, h in enumerate(hdr) if "room" in h or "hall" in h), None)
        seat_col = next((i for i, h in enumerate(hdr) if "seat" in h or "bench" in h), None)
        date_col = next((i for i, h in enumerate(hdr) if "date" in h), None)
        subj_col = next((i for i, h in enumerate(hdr) if "subject" in h or "course" in h), None)
        time_col = next((i for i, h in enumerate(hdr) if "time" in h or "start" in h), None)
        block_col = next((i for i, h in enumerate(hdr) if "block" in h or "floor" in h), None)

        start_idx = 1 if any(c is not None for c in (srn_col, room_col, seat_col)) else 0
        for row_num, row in enumerate(rows[start_idx:], start=start_idx + 1):
            joined = " ".join(row)
            srns = srn_pat.findall(joined)
            if not srns and srn_col is not None and srn_col < len(row):
                cand = re.sub(r"\s+", "", row[srn_col]).upper()
                if cand and custom_pat.match(cand):
                    srns = [cand]
            for srn_raw in srns:
                room_val = row[room_col].strip() if room_col is not None and room_col < len(row) else ""
                seat_val = row[seat_col].strip() if seat_col is not None and seat_col < len(row) else ""
                needs = not bool(room_val or seat_val)
                iso_date = _parse_date_to_iso(row[date_col]) if date_col is not None and date_col < len(row) else None
                start_t = None
                if time_col is not None and time_col < len(row) and row[time_col]:
                    start_t = normalize_hhmm(row[time_col].split("-")[0])
                entries.append({
                    "exam_name": exam_name_hint,
                    "exam_date": iso_date,
                    "start_time": start_t,
                    "end_time": None,
                    "srn": srn_raw.upper(),
                    "student_name": row[name_col].strip() if name_col is not None and name_col < len(row) and row[name_col].strip() else None,
                    "subject_name": row[subj_col].strip() if subj_col is not None and subj_col < len(row) and row[subj_col].strip() else None,
                    "subject_code": None,
                    "room_number": room_val or None,
                    "seat_number": seat_val or None,
                    "block_or_floor": row[block_col].strip() if block_col is not None and block_col < len(row) and row[block_col].strip() else None,
                    "source_sheet": sheet_name,
                    "source_row": row_num,
                    "source_cell": None,
                    "confidence": "high" if not needs else "medium",
                    "needs_review": needs,
                    "review_note": None if not needs else "Verify room/seat assignment",
                })

    if not entries and text:
        for line in text.splitlines():
            m = srn_pat.search(line)
            if not m:
                continue
            rm = re.search(r"\b(?:room|hall)\s*[:\-]?\s*([A-Z0-9\-]+)", line, flags=re.I)
            sm = re.search(r"\b(?:seat|bench)\s*[:\-]?\s*([A-Z0-9\-]+)", line, flags=re.I)
            entries.append({
                "exam_name": exam_name_hint,
                "exam_date": None,
                "start_time": None,
                "end_time": None,
                "srn": m.group(0).upper(),
                "student_name": None,
                "subject_name": None,
                "subject_code": None,
                "room_number": rm.group(1) if rm else None,
                "seat_number": sm.group(1) if sm else None,
                "block_or_floor": None,
                "source_sheet": None,
                "source_row": None,
                "source_cell": None,
                "confidence": "medium" if (rm or sm) else "low",
                "needs_review": not bool(rm and sm),
                "review_note": "Extracted from text line; confirm exam date/room/seat.",
            })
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
