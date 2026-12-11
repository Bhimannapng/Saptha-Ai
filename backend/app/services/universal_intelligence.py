"""Universal Document Understanding, Dual Title/Content Classification, Extensible Schemas & Search Question Generator."""

from __future__ import annotations

import io
import re
import uuid
from datetime import datetime
from itertools import zip_longest
from typing import Any, Callable

import docx
import openpyxl


_CATEGORY_KEYWORDS: list[tuple[str, list[tuple[str, int]]]] = [
    ("exam_seating", [(r"\bseating\s*(arrangement|plan|allotment)?\b", 6), (r"\bseat\s*(no|number)\b", 5), (r"\bseat\b", 3), (r"\broom\s*(no|number)?\b", 2), (r"\bhall\s*(ticket|no|number)\b", 3), (r"\b\d{2}suu[a-z]{2,8}\d{3,4}\b", 1), (r"\binvigilator\b", 3)]),
    ("timetable", [(r"\bday\s*/?\s*time\b", 5), (r"\bcourse\s*allocation\b", 4), (r"\btime\s*table\b", 3), (r"\b(tea|lunch)\s*break\b", 3), (r"\bperiod\b", 2)]),
    ("exam_timetable", [(r"\bexam(ination)?\s*(time\s*table|schedule|date\s*sheet)\b", 5), (r"\b(cie|see|ia)\s*(exam|schedule|timetable)\b", 4), (r"\bqp\s*code\b", 3)]),
    ("exam_document", [(r"\bexam(ination)?\s*(instructions|guidelines|rules|notification)\b", 5), (r"\bhall\s*ticket\s*(instructions|rules)\b", 4), (r"\bmalpractice\b", 4), (r"\bquestion\s*paper\s*pattern\b", 3)]),
    ("proctor_directory", [(r"\bproctor\s*(directory|list|details|allotment|system|name)?\b", 6), (r"\bmentor\s*(list|allotment|details|name)?\b", 4), (r"\bassigned\s*(sections?|students?|mentees?)\b", 3)]),
    ("academic_calendar", [(r"\bacademic\s*calendar\b", 6), (r"\bcommencement\s*of\s*classes\b", 4), (r"\blast\s*working\s*day\b", 4), (r"\bpublic\s*holiday\b", 3)]),
    ("fee_rules", [(r"\bfee\s*(structure|rules|circular|payment|status|dues|pending|balance|waiver)\b", 6), (r"\bpending\s*(fees?|amount|dues|balance)\b", 6), (r"\btuition\s*fees?\b", 5), (r"\blate\s*fees?\b", 4), (r"\bscholarship\b", 4), (r"\bhostel\s*fees?\b", 4), (r"\b(fees|challan|dues)\b", 3)]),
    ("faculty_info", [(r"\bfaculty\s*(directory|list|details|profile)\b", 6), (r"\b(assistant|associate)\s*professor\b", 4), (r"\bhead\s*of\s*department\b", 3), (r"\bcabin\b", 2)]),
    ("syllabus", [(r"\bsyllabus\b", 5), (r"\bcourse\s*outcomes\b", 4), (r"\b(module|unit)\s*[-–]?\s*[1-5i]\b", 3), (r"\btext\s*books?\b", 2)]),
    ("question_bank", [(r"\bquestion\s*bank\b", 6), (r"\bimportant\s*questions\b", 4), (r"\bmodel\s*question\s*paper\b", 4)]),
    ("assignment", [(r"\bassignment\b", 5), (r"\b(submission|due)\s*date\b", 3)]),
    ("attendance", [(r"\battendance\s*(?:sheet|register|report|shortage|percentage|record|log)s?\b", 6), (r"\bclasses\s*(?:held|attended)\b", 4), (r"\bshortage\b", 3), (r"\battendance\b(?!\s+verif)", 3)]),
    ("university_notice", [(r"\bnotice\b", 4), (r"\bhereby\s*informed\b", 4), (r"\boffice\s*of\s*(the\s*)?(registrar|dean|controller)\b", 3)]),
    ("circular", [(r"\bcircular\b", 5), (r"\bref\.?\s*no\b", 3), (r"\ball\s*hods?\b", 3)]),
    ("rules", [(r"\brules\s*(&|and)\s*regulations\b", 5), (r"\bcode\s*of\s*conduct\b", 4), (r"\banti[-\s]?ragging\b", 4), (r"\bordinance\b", 3)]),
    ("subject_notes", [(r"\blecture\s*notes\b", 4), (r"\bstudy\s*material\b", 4)]),
]

_SRN_ANY_PAT = re.compile(r"\b\d{2}[0-9A-Z]{1}UU[A-Z]{2,8}\d{3,4}\b", flags=re.IGNORECASE)
_SUBJECT_CODE_PAT = re.compile(r"\b\d{2}[A-Z]{2,6}\d{2,4}[A-Z]?\b")
_EMAIL_PAT = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_PAT = re.compile(r"(?:\+91[- ]?)?\b[6-9]\d{9}\b")
_ACAD_YEAR_PAT = re.compile(r"\b(20\d{2}\s*[-–/]\s*(?:20)?\d{2})\b")
_MONEY_PAT = re.compile(r"(?:₹|Rs\.?|INR)\s*[0-9,]+(?:\.\d{1,2})?", flags=re.IGNORECASE)
_ROOM_PAT = re.compile(r"\b(?:Room|Cabin|Hall|Lab|LH|CR)[- :]*(?:No\.?\s*)?([A-Z]?\d{2,4}[A-Z]?)\b", flags=re.IGNORECASE)
_DATE_TOKEN_PAT = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b",
    flags=re.IGNORECASE,
)


def normalize_category_slug(raw: str | None) -> str:
    """Normalize any standard or model-created category label into a safe snake_case slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", (raw or "").lower()).strip("_")
    return cleaned[:50] or "unclassified"


def _cell_or_line_has_srn(text: str) -> bool:
    """Detect SNPSU SRNs even when line-wrapped across newlines or joined with ' / '."""
    if _SRN_ANY_PAT.search(text):
        return True
    if _SRN_ANY_PAT.search(re.sub(r"\s*/\s*", "", text)):
        return True
    return any(_SRN_ANY_PAT.search(re.sub(r"[\s/]+", "", seg)) for seg in re.split(r"\s*\|\s*|\t", text))


def build_compact_ai_preview(
    title: str,
    description: str | None,
    tables: list[dict[str, Any]],
    raw_text: str,
    max_chars: int = 2400,
    header_only_pii_safe: bool = False,
) -> str:
    """Build a token-efficient excerpt (headers + sample rows + text lead); scrubs SRN rows when header_only_pii_safe=True."""
    parts: list[str] = [f"Title: {title}"]
    if description:
        parts.append(f"Description: {description}")
    for tbl in (tables or [])[:3]:
        rows = tbl.get("rows") or []
        if not rows:
            continue
        sheet_lbl = tbl.get("source_sheet") or tbl.get("source_page") or "Table"
        if header_only_pii_safe:
            has_srn_in_tbl = any(
                _cell_or_line_has_srn(" | ".join(str(c or "") for c in r)) for r in rows[:20]
            ) or any(
                "srn" in str(c or "").lower() or "usn" in str(c or "").lower() for r in rows[:3] for c in r
            )
            if has_srn_in_tbl:
                hdr_idx, _ = _find_header_and_rows(rows)
                hdr_line = " | ".join(re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[hdr_idx][:15] if str(c or "").strip())
                parts.append(
                    f"SRN Table Schema ({sheet_lbl} — {max(0, len(rows) - hdr_idx - 1)} student rows scrubbed for privacy):\n"
                    f"Columns: {hdr_line}"
                )
                continue
        sample = [" | ".join(re.sub(r"\s+", " ", str(c or "")).strip() for c in r[:10]) for r in rows[:5]]
        parts.append(f"Table Sample ({sheet_lbl}):\n" + "\n".join(sample))
    body_budget = max(500, max_chars - sum(len(p) for p in parts))
    if raw_text:
        if header_only_pii_safe:
            safe_lines = [ln for ln in raw_text.splitlines() if not _cell_or_line_has_srn(ln)]
            clean_body = "\n".join(safe_lines)
        else:
            clean_body = raw_text
        if clean_body.strip():
            parts.append("Excerpt:\n" + clean_body[:body_budget])
    return "\n\n".join(parts)[:max_chars]


def _score_text_categories(corpus: str) -> list[tuple[str, int]]:
    low = (corpus or "").lower()
    scores: list[tuple[str, int]] = []
    for cat, pats in _CATEGORY_KEYWORDS:
        sc = sum(w for pat, w in pats if re.search(pat, low, flags=re.IGNORECASE))
        if sc > 0:
            scores.append((cat, sc))
    scores.sort(key=lambda x: x[1], reverse=True)
    return scores


def _parse_iso_date(raw: str | None) -> str | None:
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def analyze_title_vs_content(
    filename: str,
    title: str,
    description: str | None,
    content_text: str,
    requested_category: str = "auto",
) -> dict[str, Any]:
    """Treat title/description as hints, verify against actual content, and flag disagreements."""
    hint_corpus = f"{filename or ''}\n{title or ''}\n{description or ''}"
    hint_scores = _score_text_categories(hint_corpus)
    content_scores = _score_text_categories((content_text or "")[:12000])

    title_cat = hint_scores[0][0] if hint_scores and hint_scores[0][1] >= 4 else "unclassified"
    content_cat = content_scores[0][0] if content_scores and content_scores[0][1] >= 4 else "unclassified"
    top_content_score = content_scores[0][1] if content_scores else 0
    second_content_score = content_scores[1][1] if len(content_scores) > 1 else 0

    mismatch_warning: str | None = None
    # Equivalent compatible pairs shouldn't false-alarm admin unnecessarily
    compatible_pairs = {
        ("exam_timetable", "exam_document"),
        ("exam_document", "exam_timetable"),
        ("university_notice", "circular"),
        ("circular", "university_notice"),
        ("circular", "fee_rules"),
        ("fee_rules", "circular"),
        ("proctor_directory", "faculty_info"),
        ("faculty_info", "proctor_directory"),
    }

    if requested_category and requested_category != "auto":
        effective_category = requested_category
        confidence = "high"
        if (
            content_cat != "unclassified"
            and content_cat != requested_category
            and top_content_score >= 6
            and (requested_category, content_cat) not in compatible_pairs
        ):
            mismatch_warning = (
                f"Content mismatch detected: selected '{requested_category}', "
                f"but document text strongly matches '{content_cat}'. Please review before publishing."
            )
            confidence = "medium"
    else:
        if content_cat != "unclassified":
            effective_category = content_cat
            confidence = "high" if (top_content_score - second_content_score) >= 2 else "medium"
            if (
                title_cat != "unclassified"
                and title_cat != content_cat
                and (title_cat, content_cat) not in compatible_pairs
            ):
                mismatch_warning = (
                    f"Title/description suggests '{title_cat}', whereas file contents look like '{content_cat}'. "
                    f"Classified as '{content_cat}' based on actual contents — please confirm."
                )
                confidence = "medium"
        elif title_cat != "unclassified":
            effective_category = title_cat
            confidence = "medium"
        else:
            effective_category = "unclassified"
            confidence = "low"

    return {
        "effective_category": effective_category,
        "classification_confidence": confidence,
        "title_hint_category": title_cat,
        "content_category": content_cat,
        "mismatch_warning": mismatch_warning,
        "content_scores": content_scores[:4],
    }


def _extract_semester_from_text(text: str) -> int | None:
    m = re.search(
        r"\b(?:sem(?:ester)?\s*[-:.]?\s*([1-8]|VIII|VII|VI|IV|III|II|I|V)|([1-8])(?:st|nd|rd|th)\s*sem(?:ester)?)\b",
        text,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    tok = (m.group(1) or m.group(2) or "").upper()
    roman = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}
    if tok in roman:
        return roman[tok]
    return int(tok) if tok.isdigit() else None


def extract_document_scope_and_entities(
    title: str,
    description: str | None,
    raw_text: str,
    tables: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    canonicalize_branch_fn: Callable[[str | None], str],
    canonicalize_section_fn: Callable[[str | None, str | None], str],
    branch_hint: str | None = None,
    semester_hint: int | None = None,
    section_hint: str | None = None,
) -> dict[str, Any]:
    """Extract academic scope, headings, entities, and relationships into the Universal Envelope."""
    head_text = f"{title or ''}\n{description or ''}\n{(raw_text or '')[:8000]}"

    # Department / Branch
    dept = canonicalize_branch_fn(branch_hint) if branch_hint else ""
    if not dept:
        for pat in (
            r"\bDepartment\s+of\s+([A-Za-z &()]{3,60})",
            r"\b(?:Branch|Programme)\s*[:\-]\s*([A-Za-z0-9 &()-]{2,40})",
            r"\b(CSE\s*\(AI\s*&\s*ML\)|CSE\s*\(AI\s*&\s*DS\)|AIML|AIDS|CSE|ISE|ECE|EEE|MECH|CIVIL|BCA|MCA|M\.?Tech)\b",
        ):
            m = re.search(pat, head_text, flags=re.IGNORECASE)
            if m:
                cand = canonicalize_branch_fn(m.group(1).strip())
                if cand:
                    dept = cand
                    break

    # Semester
    sem = semester_hint or _extract_semester_from_text(head_text)

    # Section
    sec = canonicalize_section_fn(section_hint, dept or None) if section_hint else ""
    if not sec:
        m_sec = re.search(
            r"\b(?:\d?((?:CSEAI?ML|CSEAI?DS|CSEAI|CSEDS|CSE|ISE|ECE|EEE|MECH|CIVIL|BCA|MCA|MTECH|AIML|AIDS)\d{2}))\b",
            head_text,
            flags=re.IGNORECASE,
        )
        if m_sec:
            sec = canonicalize_section_fn(m_sec.group(1).upper(), dept or None)

    # Academic Year
    m_ay = _ACAD_YEAR_PAT.search(head_text)
    academic_year = re.sub(r"\s+", "", m_ay.group(1)).replace("–", "-") if m_ay else None

    # Effective Date
    effective_date: str | None = None
    m_eff = re.search(
        r"\b(?:Date|Effective\s*(?:From|Date)|W\.E\.F\.?)\s*[:\-]?\s*([0-9A-Za-z./\- ]{6,20})",
        head_text,
        flags=re.IGNORECASE,
    )
    if m_eff:
        effective_date = _parse_iso_date(m_eff.group(1))
    if not effective_date:
        for m_d in _DATE_TOKEN_PAT.finditer(head_text):
            iso = _parse_iso_date(m_d.group(0))
            if iso:
                effective_date = iso
                break

    # Headings & Paragraphs (skip trivial file-format headings)
    headings: list[str] = []
    _trivial_headings = {"csv", "tsv", "txt", "rtf", "sheet", "sheet1", "table", "page 1"}
    for ch in chunks[:25]:
        h = (ch.get("heading") or "").strip()
        if h and h.lower() not in _trivial_headings and h not in headings:
            headings.append(h[:140])

    # Entities
    sample_body = (raw_text or "")[:40000]
    emails = sorted(set(_EMAIL_PAT.findall(sample_body)))[:30]
    phones = sorted(set(_PHONE_PAT.findall(sample_body)))[:30]
    dates = sorted({d for d in (_parse_iso_date(m.group(0)) for m in _DATE_TOKEN_PAT.finditer(sample_body)) if d})[:30]
    subject_codes = sorted({c.upper() for c in _SUBJECT_CODE_PAT.findall(sample_body) if "SUU" not in c.upper()})[:30]
    rooms = sorted({m.group(1).upper() for m in _ROOM_PAT.finditer(sample_body)})[:30]
    amounts = sorted(set(_MONEY_PAT.findall(sample_body)))[:20]

    # Key-Value Relationships from colon lines (e.g., "Proctor: Dr. Asha | Room: A402")
    relationships: list[dict[str, str]] = []
    for line in sample_body.splitlines()[:120]:
        clean_l = " ".join(line.split())
        m_kv = re.match(r"^([A-Za-z][A-Za-z0-9 /&()-]{2,35})\s*[:\-]\s*(.{2,120})$", clean_l)
        if m_kv:
            k, v = m_kv.group(1).strip(), m_kv.group(2).strip()
            if not k.lower().startswith("http"):
                relationships.append({"subject": title[:80], "relation": k, "value": v})
        if len(relationships) >= 25:
            break

    return {
        "department": dept or None,
        "semester": sem,
        "section": sec or None,
        "academic_year": academic_year,
        "effective_date": effective_date,
        "headings": headings,
        "entities": {
            "emails": emails,
            "phones": phones,
            "dates": dates,
            "subject_codes": subject_codes,
            "rooms": rooms,
            "amounts": amounts,
        },
        "relationships": relationships,
        "table_count": len(tables or []),
    }


def _find_header_and_rows(rows: list[list[Any]]) -> tuple[int, dict[str, int]]:
    """Scan top rows of a table dynamically to find header columns."""
    best_idx = 0
    best_map: dict[str, int] = {}
    for r_i in range(min(10, len(rows))):
        row = rows[r_i]
        joined = " ".join(str(c or "") for c in row)
        if _SRN_ANY_PAT.search(joined):
            continue
        cmap: dict[str, int] = {}
        for c_i, cell in enumerate(row):
            h = re.sub(r"\s+", " ", str(cell or "").lower()).strip()
            if not h:
                continue
            if any(k in h for k in ("srn", "usn", "reg no", "registration", "roll no")):
                cmap.setdefault("srn", c_i)
            elif any(k in h for k in ("proctor", "mentor", "faculty", "staff", "teacher")) and "dept" not in h:
                cmap.setdefault("person_name", c_i)
            elif "name" in h and "dept" not in h and "course" not in h and "subject" not in h:
                cmap.setdefault("person_name", c_i)
            elif any(k in h for k in ("designation", "role", "position", "title")):
                cmap.setdefault("designation", c_i)
            elif any(k in h for k in ("dept", "department", "branch")):
                cmap.setdefault("department", c_i)
            elif any(k in h for k in ("section", "sec", "assigned", "batch", "students", "class")):
                cmap.setdefault("section", c_i)
            elif any(k in h for k in ("email", "mail")):
                cmap.setdefault("email", c_i)
            elif any(k in h for k in ("phone", "mobile", "contact", "tel", "whatsapp")):
                cmap.setdefault("phone", c_i)
            elif any(k in h for k in ("office", "cabin", "room", "location", "chamber", "block")):
                cmap.setdefault("office", c_i)
            elif any(k in h for k in ("subject", "course", "paper")):
                cmap.setdefault("subject", c_i)
            elif "date" in h:
                cmap.setdefault("date", c_i)
            elif "time" in h or "slot" in h:
                cmap.setdefault("time", c_i)
        if len(cmap) > len(best_map):
            best_map = cmap
            best_idx = r_i
    return best_idx, best_map


def _detect_student_record_category(filename: str, title: str, headers: list[str], doc_category: str) -> str:
    joined = f"{filename} {title} {' '.join(headers)}".lower()
    if any(k in joined for k in ("fee", "tuition", "balance", "due", "paid", "challan")):
        return "fees"
    if any(k in joined for k in ("attendance", "present", "absent", "shortage", "classes")):
        return "attendance"
    if any(k in joined for k in ("mark", "score", "cie", "ia", "grade", "cgpa", "sgpa", "result")):
        return "marks"
    if any(k in joined for k in ("proctor", "mentor")):
        return "proctor"
    if any(k in joined for k in ("hostel", "library", "fine", "bus", "transport", "scholarship")):
        return "student_service"
    return doc_category or "general"


_HEADER_CONT_HINTS = {
    "code", "no", "no.", "number", "name", "id", "date", "time", "status",
    "venue", "amount", "credits", "credit", "location", "room", "email",
    "phone", "marks", "mark", "total", "sgpa", "cgpa", "result", "percentage",
    "hours", "fee", "fees", "details", "type", "grade",
}


def _merge_stacked_headers(rows: list[list[Any]], hdr_idx: int) -> tuple[list[str], int]:
    """Combine 2-line split table headers (e.g. 'Sub' + 'Code') when the next row is a header continuation."""
    h1 = [re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[hdr_idx]]
    if hdr_idx + 2 >= len(rows):
        return h1, hdr_idx + 1
    row2 = [re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[hdr_idx + 1]]
    joined2 = " | ".join(row2)
    if (
        not any(row2)
        or _cell_or_line_has_srn(joined2)
        or _EMAIL_PAT.search(joined2)
        or _PHONE_PAT.search(joined2)
        or _DATE_TOKEN_PAT.search(joined2)
        or _MONEY_PAT.search(joined2)
        or re.search(r"\b\d{1,2}:\d{2}\b", joined2)
    ):
        return h1, hdr_idx + 1
    non_empty2 = [c for c in row2 if c]
    if not non_empty2 or any(len(c) > 24 for c in non_empty2) or all(re.fullmatch(r"[\d.,/:-]+", c) for c in non_empty2):
        return h1, hdr_idx + 1
    empty_top_filled_below = sum(1 for a, b in zip_longest(h1, row2, fillvalue="") if not a and b)
    frag_hits = sum(
        1 for c in non_empty2 if any(w in _HEADER_CONT_HINTS for w in re.findall(r"[a-z.]+", c.lower()))
    )
    if empty_top_filled_below >= 2 or frag_hits >= 2:
        merged = [
            re.sub(r"\s+", " ", f"{a} {b}".strip()) if (a or b) else ""
            for a, b in zip_longest(h1, row2, fillvalue="")
        ]
        return merged, hdr_idx + 2
    return h1, hdr_idx + 1


def _is_key_value_two_col_table(rows: list[list[Any]], cmap: dict[str, int]) -> bool:
    """Detect 1-row or multi-row 2-column Attribute | Value summary tables (e.g., notice/hostel/fee key-value boxes)."""
    if not rows or "srn" in cmap:
        return False
    # Do not steal multi-row domain directory/schedule tables already identified by >=2 structured columns
    if len(rows) >= 2 and len(cmap) >= 2:
        return False
    widths = [sum(1 for c in r if str(c or "").strip()) for r in rows[:12]]
    if not widths or max(widths) > 2 or sum(1 for w in widths if w == 2) < 1:
        return False
    left_lens = [len(str(r[0] or "").strip()) for r in rows[:12] if len(r) >= 2 and str(r[0] or "").strip()]
    if not left_lens or max(left_lens) > 55:
        return False
    joined = " | ".join(str(c or "") for r in rows[:12] for c in r)
    if _cell_or_line_has_srn(joined):
        return False
    return True


_PROSE_SIGNAL_RE = re.compile(
    r"\b(deadline|last\s*date|due\s*(?:date|by|on)|submission|submit|fees?|fine|deposit|refund|scholarship|"
    r"mandatory|must\b|required|allowed|prohibited|not\s+allowed|eligib\w+|minimum|attendance|venue|"
    r"auditorium|hall|room|block|cabin|timings?|reporting\s*time|commenc\w+|schedule|exam\w*|contact|"
    r"helpline|bring|carry|dress\s*code|portal|register|registration|hostel|mess|bus|library)\b"
    r"|₹|rs\.?|inr|\+91\b|@",
    flags=re.IGNORECASE,
)


def _extract_prose_and_relationship_facts(
    *,
    doc_category: str,
    title: str,
    scope: dict[str, Any],
    chunks: list[dict[str, Any]],
    dept_default: str | None,
    sem_default: int | None,
    sec_default: str | None,
    acad_year: str | None,
    existing_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Extract structured facts from colon key-value lines, bullets, deadlines, fees, and rule sentences."""
    facts: list[dict[str, Any]] = []
    seen_summary: set[str] = {
        re.sub(r"\s+", " ", str(r.get("summary_text") or "").lower()).strip() for r in existing_records
    }
    rec_type = (
        "exam_document"
        if doc_category in ("exam_document", "exam_timetable")
        else normalize_category_slug(doc_category if doc_category != "unclassified" else title)
    )
    if rec_type == "unclassified":
        rec_type = "general"

    # 1. Explicit Key-Value relationships extracted from headings/prose (e.g., "Last Date: 2026-12-20")
    for rel in (scope.get("relationships") or [])[:25]:
        k = str(rel.get("relation") or "").strip()
        v = str(rel.get("value") or "").strip()
        if not k or not v:
            continue
        summary = f"{k}: {v}"
        sig = re.sub(r"\s+", " ", summary.lower()).strip()
        if sig in seen_summary or any(sig in prev for prev in seen_summary if len(prev) > len(sig)):
            continue
        seen_summary.add(sig)
        ev_date = _parse_iso_date(v)
        facts.append({
            "id": str(uuid.uuid4()),
            "record_type": rec_type,
            "title": f"{k}: {v}"[:160],
            "branch": dept_default,
            "semester": sem_default,
            "section": sec_default,
            "event_date": ev_date,
            "academic_year": acad_year,
            "details": {"attribute": k, "value": v},
            "summary_text": summary[:1800],
            "source_sheet": None,
            "source_page": None,
            "source_slide": None,
            "source_row": None,
            "confidence": "high",
            "needs_review": False,
            "review_note": None,
        })

    # 2. High-signal bullets & sentences inside non-table chunks
    for ch in chunks or []:
        if ch.get("extraction_method") == "table":
            continue
        txt = ch.get("chunk_text") or ""
        if not txt.strip():
            continue
        raw_lines: list[str] = []
        for raw_ln in txt.splitlines():
            clean_ln = " ".join(raw_ln.split()).strip()
            if not clean_ln:
                continue
            if len(clean_ln) > 360:
                raw_lines.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_ln) if len(s.strip()) >= 20)
            else:
                raw_lines.append(clean_ln)

        for raw_ln in raw_lines:
            if len(facts) >= 35:
                break
            if raw_ln.lstrip().startswith("#") or raw_ln.lstrip().startswith("|") or (raw_ln.count("|") >= 2 and raw_ln.rstrip().endswith("|")):
                continue
            is_bullet = bool(re.match(r"^(?:[•\-\*]|\d+[.)]|\([a-z0-9]\))\s+", raw_ln, flags=re.IGNORECASE))
            body_ln = re.sub(r"^(?:[•\-\*]|\d+[.)]|\([a-z0-9]\))\s+", "", raw_ln, flags=re.IGNORECASE).strip()
            if len(body_ln) < 20 or len(body_ln) > 420 or body_ln.startswith("|"):
                continue
            if not (is_bullet or _PROSE_SIGNAL_RE.search(body_ln)):
                continue
            sig = re.sub(r"\s+", " ", body_ln.lower()).strip()
            if sig in seen_summary:
                continue
            seen_summary.add(sig)

            m_date = _DATE_TOKEN_PAT.search(body_ln)
            fact_date = _parse_iso_date(m_date.group(0)) if m_date else None
            short_head = re.split(r"[:.;\-\u2013]", body_ln, maxsplit=1)[0].strip()
            fact_title = (short_head if 8 <= len(short_head) <= 90 else body_ln[:85]).strip()
            if len(body_ln) > len(fact_title) + 10 and len(fact_title) >= 85:
                fact_title = fact_title.rstrip() + "..."
            facts.append({
                "id": str(uuid.uuid4()),
                "record_type": rec_type,
                "title": fact_title[:160],
                "branch": dept_default,
                "semester": sem_default,
                "section": sec_default,
                "event_date": fact_date,
                "academic_year": acad_year,
                "details": {
                    "fact": body_ln,
                    "heading": ch.get("heading") or title,
                    "extraction_method": ch.get("extraction_method") or "text",
                },
                "summary_text": body_ln[:1800],
                "source_sheet": ch.get("source_sheet"),
                "source_page": ch.get("source_page"),
                "source_slide": ch.get("source_slide"),
                "source_row": ch.get("source_row"),
                "confidence": "medium" if ch.get("extraction_method") == "ocr" else "high",
                "needs_review": bool(ch.get("extraction_method") == "ocr" and (ch.get("ocr_confidence") or 100) < 70),
                "review_note": f"OCR confidence {ch.get('ocr_confidence')}%" if ch.get("extraction_method") == "ocr" else None,
            })
        if len(facts) >= 35:
            break

    return facts


def extract_universal_structured_payloads(
    doc_category: str,
    title: str,
    filename: str,
    tables: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    raw_text: str,
    scope: dict[str, Any],
    canonicalize_branch_fn: Callable[[str | None], str],
    canonicalize_section_fn: Callable[[str | None, str | None], str],
) -> dict[str, Any]:
    """Extract specialized Proctor, Faculty, Exam Document, Private SRN Student Records, Key-Value, Prose Facts & General Tables."""
    universal_records: list[dict[str, Any]] = []
    student_records: list[dict[str, Any]] = []
    contains_private_srn_table = False

    dept_default = scope.get("department")
    sem_default = scope.get("semester")
    sec_default = scope.get("section")
    acad_year = scope.get("academic_year")
    as_of_date = scope.get("effective_date") or datetime.now().date().isoformat()

    for tbl in tables or []:
        rows = tbl.get("rows") or []
        if not rows:
            continue
        hdr_idx, cmap = _find_header_and_rows(rows)
        if len(rows) < 2 and not _is_key_value_two_col_table(rows, cmap):
            continue
        headers, data_start_idx = _merge_stacked_headers(rows, hdr_idx)
        # Re-detect SRN/column hints after merging 2-line stacked headers (e.g. "Reg" + "No.")
        if not cmap and headers:
            _, cmap = _find_header_and_rows([headers])
        sheet_label = tbl.get("source_sheet") or (f"Page {tbl['source_page']}" if tbl.get("source_page") else None)

        # Case 1: Table has SRN column (outside timetable/exam_seating) -> Route per-SRN rows safely into student_records!
        if "srn" in cmap and doc_category not in ("timetable", "exam_seating"):
            contains_private_srn_table = True
            srn_col = cmap["srn"]
            rec_cat = _detect_student_record_category(filename, title, headers, doc_category)
            for r_offset, row in enumerate(rows[data_start_idx:], start=data_start_idx + 1):
                if srn_col >= len(row):
                    continue
                raw_srn_cell = str(row[srn_col] or "")
                srn_matches = _SRN_ANY_PAT.findall(raw_srn_cell)
                if not srn_matches:
                    collapsed = re.sub(r"[\s/]+", "", raw_srn_cell)
                    srn_matches = _SRN_ANY_PAT.findall(collapsed)
                if not srn_matches:
                    continue
                row_dict: dict[str, str] = {}
                for c_i, val in enumerate(row):
                    v_clean = re.sub(r"\s+", " ", str(val or "")).strip()
                    if not v_clean:
                        continue
                    key_name = headers[c_i] if c_i < len(headers) and headers[c_i] else f"Column_{c_i + 1}"
                    if c_i != srn_col:
                        row_dict[key_name] = v_clean
                if not row_dict:
                    continue
                for srn_tok in srn_matches:
                    student_records.append({
                        "srn": srn_tok.upper(),
                        "record_category": rec_cat,
                        "title": title[:200],
                        "data": row_dict,
                        "as_of_date": as_of_date,
                        "source_sheet": sheet_label,
                        "source_row": tbl.get("start_row", 0) + r_offset,
                        "source_cell": None,
                        "confidence": "high",
                        "needs_review": False,
                        "review_note": None,
                    })
            continue

        # Case 2: Proctor Directory / Faculty Directory structured extraction
        if doc_category in ("proctor_directory", "faculty_info") or (
            "person_name" in cmap and any(k in cmap for k in ("office", "phone", "email", "designation", "section"))
        ):
            name_col = cmap.get("person_name")
            if name_col is None:
                continue
            for r_offset, row in enumerate(rows[hdr_idx + 1:], start=hdr_idx + 2):
                name_val = re.sub(r"\s+", " ", str(row[name_col] or "")).strip() if name_col < len(row) else ""
                if not name_val or len(name_val) < 2:
                    continue
                def _cell(k: str) -> str | None:
                    ci = cmap.get(k)
                    if ci is None or ci >= len(row):
                        return None
                    v = re.sub(r"\s+", " ", str(row[ci] or "")).strip()
                    return v or None

                dept_raw = _cell("department")
                dept_canon = canonicalize_branch_fn(dept_raw) if dept_raw else dept_default
                sec_raw = _cell("section")
                # Support multiple assigned sections comma/space separated
                sec_canon = None
                if sec_raw:
                    first_sec = re.split(r"[,/&;]+", sec_raw)[0].strip()
                    cleaned_first = re.sub(r"^\d+(?:st|nd|rd|th)?\s*", "", first_sec)
                    sec_canon = canonicalize_section_fn(cleaned_first, dept_canon) or sec_default
                else:
                    sec_canon = sec_default

                email_val = _cell("email")
                phone_val = _cell("phone")
                office_val = _cell("office")
                desig_val = _cell("designation")
                subj_val = _cell("subject")

                is_proctor = doc_category == "proctor_directory" or "proctor" in (title + " " + " ".join(headers)).lower()
                rec_type = "proctor_directory" if is_proctor else "faculty_directory"
                details = {
                    ("proctor_name" if is_proctor else "faculty_name"): name_val,
                    "department": dept_canon or dept_raw,
                    "designation": desig_val,
                    "assigned_sections": sec_raw,
                    "subjects": subj_val,
                    "email": email_val,
                    "phone": phone_val,
                    "office_location": office_val,
                    "academic_year": acad_year,
                }
                clean_details = {k: v for k, v in details.items() if v}
                parts = [f"{'Proctor' if is_proctor else 'Faculty'}: {name_val}"]
                if desig_val:
                    parts.append(desig_val)
                if dept_canon or dept_raw:
                    parts.append(f"Dept: {dept_canon or dept_raw}")
                if sec_raw:
                    parts.append(f"Sections/Students: {sec_raw}")
                if subj_val:
                    parts.append(f"Subjects: {subj_val}")
                if office_val:
                    parts.append(f"Office: {office_val}")
                if email_val:
                    parts.append(f"Email: {email_val}")
                if phone_val:
                    parts.append(f"Phone: {phone_val}")

                universal_records.append({
                    "id": str(uuid.uuid4()),
                    "record_type": rec_type,
                    "title": f"{name_val} ({sec_raw})" if sec_raw else name_val,
                    "branch": dept_canon,
                    "semester": sem_default,
                    "section": sec_canon,
                    "event_date": as_of_date,
                    "academic_year": acad_year,
                    "details": clean_details,
                    "entities": {k: v for k, v in clean_details.items() if k in ("email", "phone", "office_location")},
                    "summary_text": " | ".join(parts),
                    "source_sheet": sheet_label,
                    "source_page": tbl.get("source_page"),
                    "source_row": tbl.get("start_row", 0) + r_offset,
                    "confidence": "high" if (office_val or email_val or phone_val) else "medium",
                    "needs_review": False,
                    "review_note": None,
                })

        # Case 3: Exam Timetable / Exam Document schedule tables
        elif doc_category in ("exam_timetable", "exam_document") and ("date" in cmap or "subject" in cmap):
            for r_offset, row in enumerate(rows[hdr_idx + 1:], start=hdr_idx + 2):
                def _ec(k: str) -> str | None:
                    ci = cmap.get(k)
                    if ci is None or ci >= len(row):
                        return None
                    v = re.sub(r"\s+", " ", str(row[ci] or "")).strip()
                    return v or None

                subj_v = _ec("subject")
                date_raw = _ec("date")
                time_v = _ec("time")
                if not subj_v and not date_raw:
                    continue
                iso_d = _parse_iso_date(date_raw)
                details = {k: v for k, v in {"exam_name": title, "subject": subj_v, "date": iso_d or date_raw, "time": time_v}.items() if v}
                universal_records.append({
                    "id": str(uuid.uuid4()),
                    "record_type": "exam_document",
                    "title": f"{subj_v or title} ({iso_d or date_raw or 'Schedule'})",
                    "branch": dept_default,
                    "semester": sem_default,
                    "section": sec_default,
                    "event_date": iso_d or date_raw,
                    "academic_year": acad_year,
                    "details": details,
                    "summary_text": " | ".join(f"{k.title()}: {v}" for k, v in details.items()),
                    "source_sheet": sheet_label,
                    "source_page": tbl.get("source_page"),
                    "source_row": tbl.get("start_row", 0) + r_offset,
                    "confidence": "high" if iso_d else "medium",
                    "needs_review": bool(date_raw and not iso_d),
                    "review_note": "Verify exam date format" if (date_raw and not iso_d) else None,
                })

        # Case 3b: 2-Column Attribute | Value Info Box (Hostel Timings, Fee Details, Notice Summaries)
        elif doc_category not in ("timetable", "exam_seating", "academic_calendar") and _is_key_value_two_col_table(rows, cmap):
            rec_slug = normalize_category_slug(doc_category if doc_category != "unclassified" else title)
            kv_skip_hdr = {
                "attribute", "field", "key", "key detail", "key details", "particular",
                "particulars", "parameter", "item", "topic", "metric", "detail",
                "details", "description", "label", "heading", "sl", "sl no", "s.no",
            }
            first_c = re.sub(r"\s+", " ", str(rows[0][0] or "")).strip().lower()
            second_c = re.sub(r"\s+", " ", str(rows[0][1] or "")).strip().lower() if len(rows[0]) > 1 else ""
            start_i = 1 if (first_c in kv_skip_hdr or second_c in {"details", "detail", "information", "value", "values", "description"}) else 0
            for r_offset, row in enumerate(rows[start_i:], start=start_i + 1):
                if len(universal_records) >= 200 or len(row) < 2:
                    break
                k_val = re.sub(r"\s+", " ", str(row[0] or "")).strip(" :\t")
                v_val = re.sub(r"\s+", " ", str(row[1] or "")).strip()
                if not k_val or not v_val:
                    continue
                row_date = _parse_iso_date(v_val)
                universal_records.append({
                    "id": str(uuid.uuid4()),
                    "record_type": rec_slug,
                    "title": f"{k_val}: {v_val}"[:160],
                    "branch": dept_default,
                    "semester": sem_default,
                    "section": sec_default,
                    "event_date": row_date,
                    "academic_year": acad_year,
                    "details": {"attribute": k_val, "value": v_val},
                    "summary_text": f"{k_val}: {v_val}"[:1800],
                    "source_sheet": sheet_label,
                    "source_page": tbl.get("source_page"),
                    "source_row": tbl.get("start_row", 0) + r_offset,
                    "confidence": "high",
                    "needs_review": False,
                    "review_note": None,
                })

        # Case 4: Generic Arbitrary Table Row Extractor (works for Bus Routes, Hostel Fees, Scholarships, Clubs, etc.)
        elif doc_category not in ("timetable", "exam_seating", "academic_calendar") and len(rows) >= 2 and len(universal_records) < 200:
            gen_hdr_idx = 0
            for r_i in range(min(5, len(rows))):
                non_empty_cells = [re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[r_i] if str(c or "").strip()]
                if len(non_empty_cells) >= 2 and not all(re.fullmatch(r"[\d.,/:-]+", x) for x in non_empty_cells):
                    gen_hdr_idx = r_i
                    break
            raw_hdrs, gen_data_start = _merge_stacked_headers(rows, gen_hdr_idx)
            if sum(1 for h in raw_hdrs if h) >= 2:
                rec_slug = normalize_category_slug(doc_category if doc_category != "unclassified" else title)
                for r_offset, row in enumerate(rows[gen_data_start:], start=gen_data_start + 1):
                    if len(universal_records) >= 200:
                        break
                    row_kv: dict[str, str] = {}
                    row_date: str | None = None
                    for c_i, cell in enumerate(row):
                        val_s = re.sub(r"\s+", " ", str(cell or "")).strip()
                        if not val_s:
                            continue
                        col_name = raw_hdrs[c_i] if c_i < len(raw_hdrs) and raw_hdrs[c_i] else f"Column_{c_i + 1}"
                        row_kv[col_name] = val_s
                        if not row_date:
                            row_date = _parse_iso_date(val_s)
                    if not row_kv:
                        continue
                    first_vals = list(row_kv.values())
                    row_title = " — ".join(first_vals[:2])[:160]
                    universal_records.append({
                        "id": str(uuid.uuid4()),
                        "record_type": rec_slug,
                        "title": row_title,
                        "branch": dept_default,
                        "semester": sem_default,
                        "section": sec_default,
                        "event_date": row_date or scope.get("effective_date"),
                        "academic_year": acad_year,
                        "details": row_kv,
                        "summary_text": " | ".join(f"{k}: {v}" for k, v in row_kv.items())[:1800],
                        "source_sheet": sheet_label,
                        "source_page": tbl.get("source_page"),
                        "source_row": tbl.get("start_row", 0) + r_offset,
                        "confidence": "high",
                        "needs_review": False,
                        "review_note": None,
                    })

    # Extract prose facts (deadlines, fees, rules, bullets, key-value lines) for non-SRN documents
    if not contains_private_srn_table and doc_category not in ("timetable", "exam_seating") and chunks:
        prose_facts = _extract_prose_and_relationship_facts(
            doc_category=doc_category,
            title=title,
            scope=scope,
            chunks=chunks,
            dept_default=dept_default,
            sem_default=sem_default,
            sec_default=sec_default,
            acad_year=acad_year,
            existing_records=universal_records,
        )
        universal_records.extend(prose_facts)

    # Also build clean fallback/general structured records from chunks when none were extracted above
    if not universal_records and not student_records and doc_category not in ("timetable", "exam_seating") and chunks:
        seen_titles: set[str] = set()
        for ch in chunks[:15]:
            rec_title = (ch.get("heading") or title)[:160]
            if rec_title in seen_titles and len(chunks) > 1:
                rec_title = f"{rec_title} (Part {int(ch.get('chunk_index', 0)) + 1})"
            seen_titles.add(rec_title)
            rec_type = "exam_document" if doc_category in ("exam_document", "exam_timetable") else (doc_category if doc_category != "unclassified" else "general")
            universal_records.append({
                "id": str(uuid.uuid4()),
                "record_type": rec_type,
                "title": rec_title,
                "branch": dept_default,
                "semester": sem_default,
                "section": sec_default,
                "event_date": scope.get("effective_date"),
                "academic_year": acad_year,
                "details": {
                    "extraction_method": ch.get("extraction_method") or "text",
                    "entities": scope.get("entities") or {},
                },
                "summary_text": (ch.get("chunk_text") or "")[:450],
                "source_sheet": ch.get("source_sheet"),
                "source_page": ch.get("source_page"),
                "source_slide": ch.get("source_slide"),
                "source_row": ch.get("source_row"),
                "confidence": "medium" if ch.get("extraction_method") == "ocr" else "high",
                "needs_review": bool(ch.get("extraction_method") == "ocr" and (ch.get("ocr_confidence") or 100) < 70),
                "review_note": f"OCR confidence {ch.get('ocr_confidence')}%" if ch.get("extraction_method") == "ocr" else None,
            })

    # Strip raw per-SRN rows from public chunks if this doc contained private SRN records
    safe_chunks = chunks
    if contains_private_srn_table and student_records:
        cats = sorted({r["record_category"] for r in student_records})
        safe_chunks = [{
            "chunk_index": 0,
            "heading": f"Private Student Records ({title})",
            "source_sheet": student_records[0].get("source_sheet"),
            "source_page": None,
            "source_slide": None,
            "source_row": None,
            "source_cell": None,
            "extraction_method": "srn_locked_table",
            "ocr_confidence": None,
            "chunk_text": (
                f"Document '{title}' contains {len(student_records)} SRN-protected student record(s) "
                f"in category {', '.join(cats)} as of {as_of_date}. Accessible strictly per authenticated student SRN."
            ),
        }]

    return {
        "universal_records": universal_records,
        "student_records": student_records,
        "contains_private_srn_table": contains_private_srn_table,
        "safe_chunks": safe_chunks,
    }


def _synthesize_natural_questions_for_record(
    rec: dict[str, Any],
    doc_title: str,
    r_branch: str | None,
    r_sem: int | None,
    r_sec: str | None,
    add_fn: Callable[..., None],
) -> None:
    """Synthesize synonym-rich natural student questions directly linked via target_record_id."""
    det = rec.get("details") if isinstance(rec.get("details"), dict) else {}
    rec_id = str(rec.get("id") or "") or None
    summary = str(rec.get("summary_text") or "")
    rtitle = str(rec.get("title") or doc_title)
    ev_date = str(rec.get("event_date") or "")
    combined = f"{rtitle} {summary} {det}".lower()

    # Clean topic label (preserve times like '02:00 PM'; split only at ': ' label separator)
    topic = str(det.get("attribute") or rtitle).strip()
    if ": " in topic:
        head_part = topic.split(": ", 1)[0].strip()
        if len(head_part) <= 45:
            topic = head_part
    if len(topic) > 52:
        # Concise phrase cleanly bounded on word edge for natural questions
        topic = topic[:48].rsplit(" ", 1)[0].strip() or doc_title

    base_kw = f"{doc_title} {rtitle} {summary[:200]} {ev_date}"
    own_text = f"{rtitle} {summary}".lower()

    # Money / Fee / Scholarship / Fine cues (word-boundary safe so 'university' never matches 'rs')
    if re.search(r"(?:₹|\b(?:rs\.?|inr|fees?|fines?|deposit|amount|cost|scholarship|tuition|stipend|dues)\b)", combined):
        add_fn(
            f"How much is {topic} in {doc_title}?" if len(topic) <= 40 else f"How much is the fee or deposit in {doc_title}?",
            f"how much cost fee fees amount rupees payment {base_kw}",
            r_branch, r_sem, r_sec, target_record_id=rec_id,
        )
    # Date / Deadline cues (only when THIS record itself holds a date/deadline/time/schedule)
    if ev_date or re.search(r"\b(last\s*date|deadline|due\s*(?:date|by|on)|submission|commenc\w+|schedule|exam\s*date)\b", own_text) or _DATE_TOKEN_PAT.search(own_text):
        add_fn(
            f"When is {topic} in {doc_title}?",
            f"when date last date deadline due schedule time {base_kw}",
            r_branch, r_sem, r_sec, target_record_id=rec_id,
        )
    # Location / Venue / Office cues
    if re.search(r"\b(room|hall|block|cabin|venue|auditorium|floor|office|boarding|stop)\b", combined):
        add_fn(
            f"Where is {topic} located?" if len(topic) <= 38 else f"Where is the venue in {doc_title}?",
            f"where location venue room hall block floor office {base_kw}",
            r_branch, r_sem, r_sec, target_record_id=rec_id,
        )
    # Contact cues
    if re.search(r"(?:\+91\b|@|\b(?:phone|mobile|contact|helpline|email)\b)", combined):
        add_fn(
            f"How can I contact {topic}?" if len(topic) <= 40 else f"Who is the contact in {doc_title}?",
            f"contact phone mobile email helpline number {base_kw}",
            r_branch, r_sem, r_sec, target_record_id=rec_id,
        )
    # Rules / Eligibility cues
    if re.search(r"\b(mandatory|required|bring|carry|allowed|prohibited|rules?|eligib\w+|dress\s*code)\b", combined):
        add_fn(
            f"What are the rules or requirements for {topic}?" if len(topic) <= 38 else f"What are the rules in {doc_title}?",
            f"rule rules guidelines instructions mandatory required eligibility {base_kw}",
            r_branch, r_sem, r_sec, target_record_id=rec_id,
        )


_INTERNAL_RULE_DETAIL_KEYS: frozenset[str] = frozenset({
    "extraction_method",
    "entities",
    "raw_fields",
    "attribute",
    "value",
    "fact",
    "heading",
})

_RULE_TERM_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "what", "when", "where",
    "which", "who", "how", "are", "was", "were", "your", "our", "all", "any", "has", "have",
    "not", "yes", "day", "time", "date", "info", "details", "general", "university", "college",
    "sapthagiri", "nps", "snpsu", "semester", "sem", "department", "branch", "section",
})


_ACRONYM_CONNECTORS: frozenset[str] = frozenset({"and", "of", "the", "for", "in", "to", "on", "with", "&", "-"})


def _subject_acronyms(name: str) -> list[str]:
    """Derive generic initialisms (e.g. 'Artificial Intelligence' -> 'ai', 'Computer Networks' -> 'cn', 'Computer Organization and Architecture' -> 'coa')."""
    out: list[str] = []
    # 1. Explicit parenthetical codes like "(AI)", "(COA)"
    for paren in re.findall(r"\(([A-Za-z0-9&/+ -]{2,14})\)", name or ""):
        ac = re.sub(r"[^a-z0-9]", "", paren.lower())
        if len(ac) >= 2 and ac not in _RULE_TERM_STOPWORDS and ac not in out:
            out.append(ac)
    # 2. Multi-word initialism skipping connector prepositions (works for any future subject)
    words = [
        w
        for w in re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", " ", name or "").lower())
        if w not in _ACRONYM_CONNECTORS
    ]
    if 2 <= len(words) <= 6 and all(len(w) >= 2 for w in words):
        init = "".join(w[0] for w in words)
        if len(init) >= 2 and init not in _RULE_TERM_STOPWORDS and init not in out:
            out.append(init)
    return out


def _extract_entity_terms(*parts: Any) -> list[str]:
    """Collect deduplicated significant keywords & acronyms cleanly for Rule Card matching."""
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        text = str(part or "").strip()
        if not text:
            continue
        for ac in _subject_acronyms(text):
            if ac not in seen:
                seen.add(ac)
                out.append(ac)
        for tok in re.findall(r"[a-z0-9]{2,}", text.lower()):
            if tok in _RULE_TERM_STOPWORDS or tok in seen:
                continue
            seen.add(tok)
            out.append(tok)
            if len(out) >= 24:
                return out
    return out


def _infer_rule_intent(rec_type: str, text_blob: str) -> str:
    low = text_blob.lower()
    if rec_type in ("proctor_directory", "faculty_directory"):
        return "who"
    if any(k in low for k in ("fee", "fees", "deposit", "amount", "fine", "balance", "dues", "rs", "inr", "tuition", "cost")):
        return "how_much"
    if any(k in low for k in ("phone", "mobile", "contact", "email", "helpline")):
        return "contact"
    if any(k in low for k in ("time", "timing", "deadline", "last date", "curfew", "when", "refund", "schedule", "pickup", "date")):
        return "when"
    if any(k in low for k in ("room", "cabin", "office", "venue", "block", "hall", "boarding", "location", "where")):
        return "where"
    if rec_type in ("exam_document",) or any(k in low for k in ("rule", "instruction", "policy", "guideline")):
        return "rules"
    return "lookup"


def _build_record_rule_spec(rec: dict[str, Any], doc_title: str, intent: str | None = None) -> dict[str, Any]:
    """Build a compact structured Rule Card payload from any extracted universal record."""
    rec_type = str(rec.get("record_type") or "general")
    rtitle = " ".join(str(rec.get("title") or doc_title).split())[:160]
    det = rec.get("details") if isinstance(rec.get("details"), dict) else {}
    fields: list[dict[str, str]] = []
    if det.get("attribute") is not None and det.get("value") is not None and str(det.get("value")).strip():
        fields.append({"label": str(det["attribute"]).strip(), "value": str(det["value"]).strip()})
    elif det.get("fact") is not None and str(det.get("fact")).strip() and not any(k not in _INTERNAL_RULE_DETAIL_KEYS for k in det.keys()):
        fields.append({"label": "Fact", "value": " ".join(str(det["fact"]).split()).strip()})
    else:
        for k, v in det.items():
            if str(k) in _INTERNAL_RULE_DETAIL_KEYS or v is None:
                continue
            if isinstance(v, (dict, list)):
                continue
            sv = " ".join(str(v).split()).strip()
            if not sv:
                continue
            label = str(k).replace("_", " ").title() if "_" in str(k) else str(k).strip()
            fields.append({"label": label, "value": sv})

    summary = " ".join(str(rec.get("summary_text") or "").split())[:360]
    blob = " ".join([rtitle, summary, *(f"{f['label']} {f['value']}" for f in fields[:8])])
    resolved_intent = intent or _infer_rule_intent(rec_type, blob)
    entity_terms = _extract_entity_terms(
        rtitle,
        *(f"{f['label']} {f['value']}" for f in fields[:8]),
        doc_title,
        rec.get("section"),
        rec.get("branch"),
    )
    return {
        "engine": "auto_rule_card",
        "intent": resolved_intent,
        "record_type": rec_type,
        "record_title": rtitle,
        "doc_title": " ".join(str(doc_title or "").split())[:160],
        "fields": fields[:12],
        "summary": summary,
        "event_date": str(rec.get("event_date") or "") or None,
        "entity_terms": entity_terms[:20],
    }


def _expand_column_synonyms(col: str) -> str:
    """Expand unseen student sheet column headers with everyday student search words (no PII)."""
    low = col.lower()
    extras: list[str] = []
    if any(k in low for k in ("sgpa", "cgpa", "gpa", "grade", "mark", "score", "result", "outcome", "total")):
        extras.append("marks result results score grade sgpa cgpa pass fail percentage")
    if any(k in low for k in ("fee", "due", "pending", "balance", "amount", "fine", "challan", "paid")):
        extras.append("fees pending dues balance payment amount money fine")
    if any(k in low for k in ("att", "present", "absent", "shortage")):
        extras.append("attendance present absent shortage classes percentage")
    if any(k in low for k in ("proctor", "mentor", "advisor", "phone", "cabin", "office")):
        extras.append("proctor mentor contact phone mobile office cabin")
    if any(k in low for k in ("bus", "route", "stop", "pickup", "transport")):
        extras.append("bus transport route pickup timing stop")
    return " ".join(extras)


def generate_search_questions(
    doc_category: str,
    title: str,
    scope: dict[str, Any],
    timetable_entries: list[dict[str, Any]] | None = None,
    exam_seating_entries: list[dict[str, Any]] | None = None,
    calendar_entries: list[dict[str, Any]] | None = None,
    universal_records: list[dict[str, Any]] | None = None,
    student_records: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically generate non-duplicated, fact-only student search questions & paired Auto Rule Cards."""
    questions: list[dict[str, Any]] = []
    seen_q: set[tuple[str, str, int, str, str]] = set()

    dept = scope.get("department")
    sem = scope.get("semester")
    sec = scope.get("section")
    acad_year = scope.get("academic_year")

    def _add(
        q_text: str,
        keywords: str = "",
        branch: str | None = dept,
        semester: int | None = sem,
        section: str | None = sec,
        hint_type: str = "structured_record",
        target_record_id: str | None = None,
        rule_spec: dict[str, Any] | None = None,
    ) -> None:
        clean = " ".join(q_text.split()).strip()
        if len(clean) < 5:
            return
        k = (clean.lower(), str(branch or ""), int(semester or 0), str(section or ""), str(target_record_id or ""))
        if k in seen_q or len(questions) >= 245:
            return
        seen_q.add(k)
        questions.append({
            "question_text": clean[:300],
            "keywords_text": " ".join(keywords.split())[:450],
            "doc_category": doc_category,
            "branch": branch,
            "semester": semester,
            "section": section,
            "answer_hint_type": hint_type,
            "target_record_id": target_record_id,
            "rule_spec": rule_spec or {},
        })

    # 1. Proctor, Faculty, Exam, Key-Value, Prose Fact & Arbitrary Table Questions + Auto Rule Cards
    for rec in (universal_records or [])[:60]:
        det = rec.get("details") or {}
        rec_id = str(rec.get("id") or "") or None
        r_branch = rec.get("branch") or dept
        r_sem = rec.get("semester") or sem
        r_sec = rec.get("section") or sec
        base_rule = _build_record_rule_spec(rec, title)

        def _rec_add(
            qt: str,
            kw: str = "",
            branch: str | None = r_branch,
            semester: int | None = r_sem,
            section: str | None = r_sec,
            hint_type: str = "structured_record",
            target_record_id: str | None = rec_id,
            _base: dict[str, Any] = base_rule,
            _rid: str | None = rec_id,
        ) -> None:
            _add(
                qt,
                kw,
                branch=branch,
                semester=semester,
                section=section,
                hint_type=hint_type,
                target_record_id=target_record_id or _rid,
                rule_spec=_base,
            )

        if rec.get("record_type") == "proctor_directory":
            pname = det.get("proctor_name") or rec.get("title") or ""
            assigned = det.get("assigned_sections") or r_sec or ""
            office = det.get("office_location")
            contact = " ".join(x for x in (det.get("email"), det.get("phone")) if x)
            _add("Who is my proctor?", f"proctor mentor {pname} {assigned}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "who"})
            if assigned:
                _add(f"Who is the proctor for {assigned}?", f"proctor {pname} {assigned}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "who"})
                _add(f"Show me {assigned} proctor details", f"{pname} {assigned} {contact} {office or ''}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "lookup"})
            if pname:
                _add("Tell me my proctor's name", f"{pname} {assigned}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "who"})
                _add(f"Show proctor details for {pname}", f"proctor {pname} {assigned} {contact} {office or ''}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "lookup"})
            if contact:
                _add("How can I contact my proctor?", f"proctor contact phone email {pname} {contact}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "contact"})
            if r_branch or det.get("department"):
                _add("What is my proctor's department?", f"{pname} {r_branch or det.get('department')}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "lookup"})
            if office:
                _add("Where is my proctor's office?", f"proctor office cabin room {pname} {office}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "where"})
        elif rec.get("record_type") == "faculty_directory":
            fname = det.get("faculty_name") or rec.get("title") or ""
            subj = det.get("subjects") or ""
            office = det.get("office_location") or ""
            contact = " ".join(x for x in (det.get("email"), det.get("phone")) if x)
            if fname:
                _add(f"Show faculty details for {fname}", f"{fname} {subj} {office} {contact}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "lookup"})
            if subj:
                _add(f"Who teaches {subj}?", f"faculty {fname} {subj}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "who"})
            if office and fname:
                _add(f"Where is {fname}'s office?", f"cabin office room {fname} {office}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "where"})
        elif rec.get("record_type") == "exam_document":
            subj = det.get("subject") or rec.get("title") or ""
            dt = det.get("date") or rec.get("event_date") or ""
            _add(f"What are the exam instructions and dates for {subj}?", f"exam {title} {subj} {dt}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "rules"})
            if dt:
                _add(f"When is the {subj} examination?", f"exam date {subj} {dt}", r_branch, r_sem, r_sec, target_record_id=rec_id, rule_spec={**base_rule, "sub_intent": "when"})
        else:
            rtitle = rec.get("title") or title
            det_keys = [str(k) for k in det.keys() if k not in _INTERNAL_RULE_DETAIL_KEYS] if isinstance(det, dict) else []
            det_vals = [str(v) for k, v in det.items() if k not in ("extraction_method", "entities") and v] if isinstance(det, dict) else []
            kw_extra = " ".join(f"{k} {det.get(k, '')}" for k in det_keys[:6]) + " " + " ".join(det_vals[:6])
            attr_name = det.get("attribute") if isinstance(det, dict) else None
            if attr_name:
                _rec_add(f"What is {attr_name} in {title}?", f"{title} {attr_name} {det.get('value', '')}")
            elif det_keys:
                _rec_add(f"What is {rtitle} in {title}?", f"{title} {rtitle} {' '.join(det_keys)} {kw_extra}")
                if len(questions) < 90 and len(det_keys) >= 2:
                    _rec_add(f"Show {', '.join(det_keys[:3])} for {rtitle}", f"{title} {rtitle} {kw_extra}")
            else:
                _rec_add(f"What does {rtitle} say?", f"{title} {rtitle} {rec.get('summary_text', '')[:180]}")
            _synthesize_natural_questions_for_record(rec, title, r_branch, r_sem, r_sec, _rec_add)

    # 2. Timetable questions + Per-(Section, Subject) Auto Rule Cards
    if doc_category == "timetable" and timetable_entries:
        day_abbr = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        sections_seen = sorted({(e.get("branch"), int(e.get("semester") or sem or 1), e.get("section")) for e in timetable_entries if e.get("section")})
        for b, s_num, sec_code in sections_seen[:35]:
            clock_rule = {"engine": "timetable_clock", "branch": b, "semester": s_num, "section": sec_code}
            _add(f"What is my timetable for {sec_code}?", f"timetable schedule next class {b} sem {s_num} {sec_code}", b, s_num, sec_code, hint_type="timetable_section", rule_spec=clock_rule)
            _add(f"What classes does {sec_code} have today and tomorrow?", f"timetable classes schedule today tomorrow {sec_code}", b, s_num, sec_code, hint_type="timetable_section", rule_spec=clock_rule)

        grouped_subjs: dict[tuple[str | None, int | None, str | None, str], dict[str, Any]] = {}
        for e in timetable_entries:
            sname = " ".join(str(e.get("subject_name") or "").split()).strip()
            if not sname:
                continue
            b = e.get("branch") or dept
            s_num = int(e.get("semester") or sem or 1) if (e.get("semester") or sem) else None
            sec_code = e.get("section") or sec
            gkey = (b, s_num, sec_code, sname)
            bucket = grouped_subjs.setdefault(gkey, {
                "codes": [],
                "faculties": [],
                "rooms": [],
                "slots": [],
                "day_tokens": [],
            })
            sc = str(e.get("subject_code") or "").strip()
            if sc and sc not in bucket["codes"]:
                bucket["codes"].append(sc)
            fac = " ".join(str(e.get("faculty") or "").split()).strip()
            if fac and fac not in bucket["faculties"]:
                bucket["faculties"].append(fac)
            rm = " ".join(str(e.get("classroom") or "").split()).strip()
            if rm and rm not in bucket["rooms"]:
                bucket["rooms"].append(rm)
            dow = e.get("day_of_week")
            d_lbl = day_abbr[int(dow)] if isinstance(dow, int) and 0 <= int(dow) < 7 else ""
            if d_lbl and d_lbl.lower() not in bucket["day_tokens"]:
                bucket["day_tokens"].append(d_lbl.lower())
            st = str(e.get("start_time") or "").strip()
            et = str(e.get("end_time") or "").strip()
            slot_txt = f"{d_lbl} {st}-{et}".strip()
            if rm:
                slot_txt = f"{slot_txt} ({rm})"
            if slot_txt and slot_txt not in bucket["slots"]:
                bucket["slots"].append(slot_txt)

        multi_card_mode = len(grouped_subjs) <= 55
        for (b, s_num, sec_code, sname), meta in sorted(grouped_subjs.items())[:120]:
            scode = meta["codes"][0] if meta["codes"] else None
            fac_str = ", ".join(meta["faculties"]) or None
            room_str = ", ".join(meta["rooms"]) or None
            slots = meta["slots"][:10]
            subj_terms = _extract_entity_terms(sname, scode, fac_str, room_str, sec_code)
            aliases = " ".join(_subject_acronyms(sname))
            days_kw = " ".join(meta["day_tokens"])
            base_tt_rule = {
                "engine": "auto_rule_card",
                "intent": "timetable_subject",
                "record_type": "timetable_subject",
                "record_title": sname,
                "doc_title": title,
                "branch": b,
                "semester": s_num,
                "section": sec_code,
                "subject_name": sname,
                "subject_code": scode,
                "faculty": fac_str,
                "classrooms": room_str,
                "schedule_slots": slots,
                "entity_terms": subj_terms[:20],
            }
            if multi_card_mode:
                _add(
                    f"When do I have {sname} class?",
                    f"timetable schedule when timing day {sname} {scode or ''} {aliases} {days_kw} {sec_code or ''}",
                    b,
                    s_num,
                    sec_code,
                    hint_type="timetable_subject",
                    rule_spec={**base_tt_rule, "sub_intent": "when"},
                )
                if room_str:
                    _add(
                        f"Which classroom is {sname} in?",
                        f"classroom room lab hall where {sname} {scode or ''} {aliases} {room_str} {sec_code or ''}",
                        b,
                        s_num,
                        sec_code,
                        hint_type="timetable_subject",
                        rule_spec={**base_tt_rule, "sub_intent": "where"},
                    )
                if fac_str:
                    _add(
                        f"Who teaches {sname}?",
                        f"faculty teacher lecturer professor teaches who {sname} {scode or ''} {aliases} {fac_str} {sec_code or ''}",
                        b,
                        s_num,
                        sec_code,
                        hint_type="timetable_subject",
                        rule_spec={**base_tt_rule, "sub_intent": "who"},
                    )
                if scode:
                    _add(
                        f"What is the subject code for {sname}?",
                        f"subject course code {sname} {scode} {aliases} {sec_code or ''}",
                        b,
                        s_num,
                        sec_code,
                        hint_type="timetable_subject",
                        rule_spec={**base_tt_rule, "sub_intent": "code"},
                    )
            else:
                _add(
                    f"When is {sname}, who teaches it, and which classroom?",
                    f"timetable when who teaches faculty teacher classroom room code {sname} {scode or ''} {aliases} {fac_str or ''} {room_str or ''} {days_kw} {sec_code or ''}",
                    b,
                    s_num,
                    sec_code,
                    hint_type="timetable_subject",
                    rule_spec=base_tt_rule,
                )

    # 3. Exam Seating questions (exam/subject level — NOT 1722 per-SRN rows!)
    if doc_category == "exam_seating" and exam_seating_entries:
        combos = sorted({(e.get("exam_name") or title, e.get("subject_name") or "", e.get("subject_code") or "", e.get("exam_date") or "") for e in exam_seating_entries})
        for ex_name, sub_name, sub_code, ex_date in combos[:20]:
            kw = f"exam seating room seat {ex_name} {sub_name} {sub_code} {ex_date}"
            _add(f"Where is my {ex_name} exam seating?", kw, dept, sem, sec, hint_type="exam_seating", rule_spec={"engine": "exam_seating"})
            if sub_name:
                _add(f"Where is my {sub_name} exam seat?", kw, dept, sem, sec, hint_type="exam_seating", rule_spec={"engine": "exam_seating"})
            if ex_date:
                _add(f"Which room is my exam on {ex_date}?", kw, dept, sem, sec, hint_type="exam_seating", rule_spec={"engine": "exam_seating"})

    # 4. Academic Calendar questions + Auto Rule Cards
    if calendar_entries:
        for ev in calendar_entries[:35]:
            ev_t = ev.get("event_title") or ""
            ev_d = ev.get("start_date") or ""
            if ev_t:
                cal_rule = {
                    "engine": "auto_rule_card",
                    "intent": "when",
                    "record_type": "academic_calendar",
                    "record_title": ev_t[:160],
                    "doc_title": title[:160],
                    "fields": [
                        {"label": "Date", "value": str(ev_d)},
                        *([{"label": "End Date", "value": str(ev["end_date"])}] if ev.get("end_date") and str(ev.get("end_date")) != str(ev_d) else []),
                        *([{"label": "Event Type", "value": str(ev["event_type"])}] if ev.get("event_type") else []),
                    ],
                    "summary": str(ev.get("details") or ""),
                    "event_date": str(ev_d) or None,
                    "entity_terms": _extract_entity_terms(ev_t, ev.get("details"), title),
                }
                _add(f"When is {ev_t}?", f"academic calendar holiday event date {ev_t} {ev_d}", dept, sem, sec, rule_spec=cal_rule)

    # 5. Private Student Records cues (CATEGORY + ACTUAL COLUMN HEADER cues + synonyms — zero SRNs or personal values exposed!)
    if student_records:
        cats = sorted({r["record_category"] for r in student_records if r.get("record_category")})
        col_headers: list[str] = []
        seen_cols: set[str] = set()
        skip_hdrs = {"sl", "sl.", "sl. no.", "s.no", "sno", "sr no", "sr. no.", "student name", "name"}
        for sr_row in student_records[:5]:
            d = sr_row.get("data") or {}
            if isinstance(d, dict):
                for k in d.keys():
                    kc = re.sub(r"\s+", " ", str(k or "")).strip()
                    if kc and kc.lower() not in skip_hdrs and not kc.lower().startswith("column_") and kc.lower() not in seen_cols:
                        seen_cols.add(kc.lower())
                        col_headers.append(kc)
        col_kw = " ".join(col_headers[:16])
        sr_rule = {"engine": "private_srn_locker", "categories": cats}
        for c in cats:
            if c == "fees":
                _add("What is my pending college fee?", f"pending fees balance due tuition payment {title} {col_kw}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)
            elif c == "attendance":
                _add("What is my attendance percentage?", f"attendance classes shortage percentage {title} {col_kw}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)
            elif c == "marks":
                _add("What are my semester marks or results?", f"marks cie see ia results sgpa cgpa pass fail score grade {title} {col_kw}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)
            else:
                _add(f"Show my personal {c} details in {title}", f"{c} {title} {col_kw}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)
        for col in col_headers[:15]:
            syn = _expand_column_synonyms(col)
            _add(f"What is my {col} in {title}?", f"{title} {' '.join(cats)} {col} {syn} {col_kw}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)
            if syn:
                _add(f"Check my {col}", f"{title} {col} {syn}", dept, sem, sec, hint_type="student_record", rule_spec=sr_rule)

    # 6. Key-Value relationships & General headings cues (works for any unseen notice/circular/handbook)
    for rel in (scope.get("relationships") or [])[:20]:
        rk = rel.get("relation") or ""
        rv = rel.get("value") or ""
        if rk and rv:
            rel_rule = {
                "engine": "auto_rule_card",
                "intent": _infer_rule_intent("key_value", f"{rk} {rv}"),
                "record_type": "key_value",
                "record_title": rk[:160],
                "doc_title": title[:160],
                "fields": [{"label": rk, "value": rv}],
                "summary": "",
                "entity_terms": _extract_entity_terms(rk, rv, title),
            }
            _add(f"What is the {rk} in {title}?", f"{title} {rk} {rv}", dept, sem, sec, hint_type="structured_record", rule_spec=rel_rule)

    for h in (scope.get("headings") or [])[:15]:
        _add(f"Tell me about {h} in {title}", f"{title} {h} {doc_category}", dept, sem, sec, hint_type="chunk")

    _add(f"Show details from {title}", f"{title} {doc_category} {dept or ''} {acad_year or ''}", dept, sem, sec, hint_type="chunk")
    return questions


def build_recommended_template_bytes(fmt: str = "xlsx") -> tuple[bytes, str, str]:
    """Generate an optional reusable college document template (.xlsx or .docx)."""
    if fmt == "docx":
        doc = docx.Document()
        doc.add_heading("Sapthagiri NPS University — Standard Document Template", level=1)
        meta_tbl = doc.add_table(rows=7, cols=2)
        meta_tbl.style = "Table Grid"
        fields = [
            ("Document Title", "e.g. CSE Sem 3 Proctor Directory / IA-II Seating / Fee Circular"),
            ("Document Type", "Timetable / Seating Arrangement / Proctor Directory / Faculty Directory / Notice / Fee Rules / General"),
            ("Department", "e.g. CSE / CSE (AI & ML) / ECE"),
            ("Semester", "e.g. 3 (leave blank if all semesters)"),
            ("Section", "e.g. CSE04 (leave blank if multiple/all)"),
            ("Academic Year", "e.g. 2026-27"),
            ("Effective Date", "YYYY-MM-DD"),
        ]
        for idx, (k, v) in enumerate(fields):
            meta_tbl.cell(idx, 0).text = k
            meta_tbl.cell(idx, 1).text = v

        doc.add_heading("Main Content & Properly Labelled Table", level=2)
        doc.add_paragraph("Replace the sample rows below with your actual college data. Keep column headers on the first row of the table.")
        sample_tbl = doc.add_table(rows=3, cols=5)
        sample_tbl.style = "Table Grid"
        headers = ["Name / Subject / Item", "Section / SRN", "Room / Office", "Email / Contact", "Date / Timing / Notes"]
        for c_i, h in enumerate(headers):
            sample_tbl.cell(0, c_i).text = h
        sample_tbl.cell(1, 0).text = "Dr. Sample Proctor"
        sample_tbl.cell(1, 1).text = "CSE04"
        sample_tbl.cell(1, 2).text = "A-402"
        sample_tbl.cell(1, 3).text = "proctor@snpsu.edu.in"
        sample_tbl.cell(1, 4).text = "Academic Year 2026-27"
        buf = io.BytesIO()
        doc.save(buf)
        return (
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "SapthaAI_Recommended_Document_Template.docx",
        )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Document_Template"
    ws.append(["Document Title", "e.g. CSE Sem 3 Proctor Directory / Pending Fee List / Exam Notice"])
    ws.append(["Document Type", "Proctor Directory / Faculty Directory / Exam Seating / Timetable / Fee Rules / General"])
    ws.append(["Department", "CSE"])
    ws.append(["Semester", "3"])
    ws.append(["Section", "CSE04"])
    ws.append(["Academic Year", "2026-27"])
    ws.append(["Effective Date", "2026-12-11"])
    ws.append([])
    ws.append(["Proctor Name", "Department", "Assigned Sections", "Office Location", "Email", "Phone"])
    ws.append(["Dr. Asha", "CSE", "CSE04", "A402", "asha@snpsu.edu.in", "9800000001"])

    ws_priv = wb.create_sheet("Optional_Student_SRN_Sheet")
    ws_priv.append(["SRN", "Student Name", "Pending Balance", "Status", "Remarks"])
    ws_priv.append(["25SUUBECS0210", "Sample Student", "0", "Cleared", "Sample row only - replace or delete sheet"])
    buf = io.BytesIO()
    wb.save(buf)
    return (
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "SapthaAI_Recommended_Document_Template.xlsx",
    )
