"""Tests for the Saptha AI Secure Local Processor (auth, Chrome PNA CORS, multi-format adapters, OCR)."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile

import docx
import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pptx import Presentation

from app.main import create_local_app
from app.security import LocalAdminIdentity


def _make_xlsx_with_hidden_sheet() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CSE_3_A"
    ws.append(["School of Computer Science & Engineering"])
    ws.append(["Academic Year: 2026-27", "Semester: 3", "Section: 3CSE01", "Class Room: A504"])
    ws.append(["Course Code", "Course Name", "", "", "Short Code", "Faculty Name"])
    ws.append(["25BECSE301", "Data Structures", "", "", "DS", "Dr. Rao"])
    ws.append(["Day/Time", "9:00 - 10:00", "10:00 - 11:00"])
    ws.append(["Monday", "DS", "DS(A504)"])
    hidden = wb.create_sheet("Hidden_Staff_Notes")
    hidden.sheet_state = "hidden"
    hidden.append(["Notice", "Lab room shifted to A505 on Friday"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_text_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "SAPTHAGIRI NPS UNIVERSITY\nNOTICE\nClasses for 3rd Semester resume on 2026-08-10.")
    out = doc.tobytes()
    doc.close()
    return out


def _make_notice_png_bytes(text: str = "UNIVERSITY NOTICE HOLIDAY 2026") -> bytes:
    img = Image.new("RGB", (900, 260), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 90), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf_bytes() -> bytes:
    png = _make_notice_png_bytes("SCANNED EXAM NOTICE 25SUUBECS0210 ROOM 302")
    doc = pymupdf.open()
    page = doc.new_page(width=900, height=300)
    page.insert_image(pymupdf.Rect(0, 20, 900, 280), stream=png)
    out = doc.tobytes()
    doc.close()
    return out


def _make_docx_bytes() -> bytes:
    d = docx.Document()
    d.add_heading("Module 1: Trees and Graphs", level=1)
    d.add_paragraph("Syllabus covers Binary Search Trees, AVL Trees, and Dijkstra's shortest path algorithm.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Lecture 1: Operating Systems"
    slide.placeholders[1].text = "Process scheduling algorithms and deadlock prevention."
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


@pytest.fixture
def local_client(monkeypatch: pytest.MonkeyPatch):
    pairing_token = "test-pairing-secret-123456"
    app = create_local_app(custom_pairing_token=pairing_token)

    def fake_verify(token: str, _settings):
        if token == "valid-admin-jwt":
            return LocalAdminIdentity(uid="admin-1", email="bhimanna2006@gmail.com")
        if token == "student-jwt":
            raise PermissionError("Account is not an authorised Saptha AI administrator.")
        raise ValueError("Bad token")

    monkeypatch.setattr("app.security.verify_firebase_admin_token", fake_verify)
    return TestClient(app), pairing_token


def test_local_health_cors_and_security_guards(local_client) -> None:
    client, tok = local_client

    # Health check returns Mac hardware + OCR + disabled Ollama state
    h = client.get("/local/health")
    assert h.status_code == 200
    body = h.json()
    assert body["running"] is True
    assert body["ollama"]["enabled"] is False

    # Chrome Private Network Access preflight allowed ONLY for approved origin
    pna_ok = client.options(
        "/local/process",
        headers={"Origin": "https://saptha-ai-snpsu.web.app", "Access-Control-Request-Private-Network": "true"},
    )
    assert pna_ok.status_code == 204
    assert pna_ok.headers["access-control-allow-private-network"] == "true"

    pna_evil = client.options(
        "/local/process",
        headers={"Origin": "https://evil-site.example", "Access-Control-Request-Private-Network": "true"},
    )
    assert pna_evil.status_code == 403

    # Missing/wrong pairing token rejected even with valid Admin JWT
    bad_tok = client.post(
        "/local/verify",
        headers={"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": "wrong-token"},
    )
    assert bad_tok.status_code == 401

    # Non-admin JWT rejected cleanly with 403 even with valid pairing token
    non_admin = client.post(
        "/local/verify",
        headers={"Authorization": "Bearer student-jwt", "X-Local-Pairing-Token": tok},
    )
    assert non_admin.status_code == 403

    # Valid Origin + Admin JWT + Pairing Token accepted
    ok = client.post(
        "/local/verify",
        headers={
            "Origin": "https://saptha-ai-snpsu.web.app",
            "Authorization": "Bearer valid-admin-jwt",
            "X-Local-Pairing-Token": tok,
        },
    )
    assert ok.status_code == 200
    assert ok.json()["paired"] is True
    assert ok.json()["admin_email"] == "bhimanna2006@gmail.com"


def test_local_extraction_all_supported_formats_and_validation(local_client) -> None:
    client, tok = local_client
    hdrs = {"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": tok}

    # 1. Multi-sheet XLSX including hidden sheet inspection & zero-cost local recommendation
    r_xlsx = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "timetable", "title": "CSE 3A"},
        files={"file": ("tt.xlsx", _make_xlsx_with_hidden_sheet(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_xlsx.status_code == 200
    j_xlsx = r_xlsx.json()
    assert len(j_xlsx["timetable_entries"]) >= 2
    assert any("Hidden worksheet" in w and "inspected" in w for w in j_xlsx["warnings"])
    assert j_xlsx["gemini_recommendation"]["recommended"] is False

    # 2. Digital PDF notice
    r_pdf = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Resume Notice"},
        files={"file": ("notice.pdf", _make_text_pdf(), "application/pdf")},
    )
    assert r_pdf.status_code == 200
    assert r_pdf.json()["detected_category"] == "university_notice"
    assert r_pdf.json()["extracted_chars"] > 40

    # 3. Scanned PDF OCR via Apple Vision + Tesseract
    r_scan = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Scanned Exam Notice"},
        files={"file": ("scanned.pdf", _make_scanned_pdf_bytes(), "application/pdf")},
    )
    assert r_scan.status_code == 200
    assert r_scan.json()["ocr_chars"] > 0

    # 4. Image OCR (.png)
    r_png = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Notice Image"},
        files={"file": ("img.png", _make_notice_png_bytes(), "image/png")},
    )
    assert r_png.status_code == 200
    assert r_png.json()["ocr_chars"] > 0

    # 5. DOCX syllabus
    r_docx = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "DS Syllabus"},
        files={"file": ("syllabus.docx", _make_docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r_docx.status_code == 200
    assert r_docx.json()["detected_category"] == "syllabus"

    # 6. PPTX presentation
    r_pptx = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "subject_notes", "title": "OS Deck"},
        files={"file": ("os.pptx", _make_pptx_bytes(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
    )
    assert r_pptx.status_code == 200
    assert "Process scheduling" in r_pptx.json()["raw_extracted_text"]

    # 7. CSV Exam Seating
    r_csv = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "exam_seating", "title": "CIE Seating"},
        files={"file": ("seat.csv", b"SRN,Name,Room,Seat\n25SUUBECS0210,Aarav,LH-302,B-14\n", "text/csv")},
    )
    assert r_csv.status_code == 200
    assert r_csv.json()["exam_seating_entries"][0]["srn"] == "25SUUBECS0210"
    assert r_csv.json()["exam_seating_entries"][0]["room_number"] == "LH-302"

    # 8. TXT & RTF academic calendar / circular
    r_rtf = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "academic_calendar", "title": "Odd Sem Dates"},
        files={"file": ("cal.rtf", rb"{\rtf1\ansi Academic Calendar: 2026-12-25 Christmas Holiday}", "application/rtf")},
    )
    assert r_rtf.status_code == 200
    assert len(r_rtf.json()["academic_calendar_entries"]) == 1

    # 9. macOS .doc conversion via /usr/bin/textutil (when present)
    with tempfile.TemporaryDirectory() as tmpdir:
        txt_path = os.path.join(tmpdir, "sample.txt")
        doc_path = os.path.join(tmpdir, "sample.doc")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("Sapthagiri NPS University Circular: Semester exams start Dec 2026.")
        proc = subprocess.run(["/usr/bin/textutil", "-convert", "doc", "-output", doc_path, txt_path], capture_output=True)
        if proc.returncode == 0 and os.path.exists(doc_path):
            with open(doc_path, "rb") as df:
                doc_bytes = df.read()
            r_doc = client.post(
                "/local/process",
                headers=hdrs,
                data={"doc_category": "circular", "title": "Legacy Word Circular"},
                files={"file": ("sample.doc", doc_bytes, "application/msword")},
            )
            assert r_doc.status_code == 200
            assert "Sapthagiri NPS University Circular" in r_doc.json()["raw_extracted_text"]

    # 10. Legacy .ppt rejected cleanly with helpful conversion message
    r_ppt = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Old Slides"},
        files={"file": ("old.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1test", "application/vnd.ms-powerpoint")},
    )
    assert r_ppt.status_code == 400
    assert ".pptx or .pdf" in r_ppt.json()["detail"]


def _make_multipage_seating_pdf_bytes() -> bytes:
    """Create a bordered 2-page PDF mimicking Page 1 banner+header & Page 2 headerless table + typo SRN."""
    doc = pymupdf.open()

    def draw_table_page(page, rows_spec: list[list[str]], col_xs: list[float], row_h: float = 34.0, top_y: float = 40.0):
        for r_idx, row in enumerate(rows_spec):
            y0 = top_y + r_idx * row_h
            for c_idx, cell in enumerate(row):
                x0, x1 = col_xs[c_idx], col_xs[c_idx + 1]
                page.draw_rect(pymupdf.Rect(x0, y0, x1, y0 + row_h), color=(0, 0, 0), width=0.8)
                page.insert_text((x0 + 4, y0 + 20), cell, fontsize=8.5)

    p1 = doc.new_page(width=760, height=450)
    col_xs = [30, 110, 170, 260, 730]
    p1_rows = [
        ["School of Engineering & Tech", "", "", "III - IA-II"],
        ["Dept. of Computer Science", "Date: 11-12-2026", "", "25BECSE305"],
        ["Room Allotment", "Time: 2:00 PM - 3:30 PM", "", "Database Management System"],
        ["Room", "Count", "Sections", "SRNs"],
        ["A309", "3", "3CSE04", "25SUUBECS0210, 25SUUBECS0211, 25SUUBECS0212"],
    ]
    draw_table_page(p1, p1_rows, col_xs)

    # Page 2 deliberately has NO header row and includes college typo 255UUBECS1624
    p2 = doc.new_page(width=760, height=450)
    p2_rows = [
        ["A604", "3", "3CSE10", "25SUUBECS1622, 25SUUBECS1623, 255UUBECS1624"],
    ]
    draw_table_page(p2, p2_rows, col_xs)

    out = doc.tobytes()
    doc.close()
    return out


def test_universal_exam_seating_banner_multipage_headerless_and_typo_audit(local_client) -> None:
    from app.structured_mappers import extract_exam_seating_smart

    client, tok = local_client
    hdrs = {"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": tok}
    pdf_bytes = _make_multipage_seating_pdf_bytes()

    resp = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "exam_seating", "title": "IA 2 CSE Seating"},
        files={"file": ("3rd_sem_seating.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    entries = body["exam_seating_entries"]
    assert len(entries) == 6

    e_0210 = next(e for e in entries if e["srn"] == "25SUUBECS0210")
    assert e_0210["room_number"] == "A309"
    assert e_0210["exam_date"] == "2026-12-11"
    assert e_0210["start_time"] == "14:00"
    assert e_0210["end_time"] == "15:30"
    assert e_0210["subject_code"] == "25BECSE305"
    assert e_0210["subject_name"] == "Database Management System"
    assert e_0210["exam_name"] == "III - IA-II"
    assert e_0210["needs_review"] is False

    # Page 2 headerless continuation inherited banner & column map and flagged 255UUBECS1624 typo
    e_typo = next(e for e in entries if e["srn"] == "255UUBECS1624")
    assert e_typo["room_number"] == "A604"
    assert e_typo["exam_date"] == "2026-12-11"
    assert e_typo["end_time"] == "15:30"
    assert e_typo["confidence"] == "low"
    assert e_typo["needs_review"] is True
    assert "typo" in (e_typo["review_note"] or "").lower()
    assert any("255UUBECS1624" in w for w in body["warnings"])

    # Also verify SRN range expansion + Count mismatch self-audit deterministically
    rng_entries, rng_warnings = extract_exam_seating_smart(
        tables=[{
            "source_sheet": "Sheet1",
            "start_row": 0,
            "rows": [
                ["Hall", "Strength", "Students"],
                ["LH-101", "5", "25SUUBECS0001 - 25SUUBECS0004"],
            ],
        }],
        text="",
        srn_regex=r"^\d{2}[A-Z]{3,6}\d{3,4}[A-Z0-9]*$",
    )
    assert [e["srn"] for e in rng_entries] == [
        "25SUUBECS0001",
        "25SUUBECS0002",
        "25SUUBECS0003",
        "25SUUBECS0004",
    ]
    assert all(e["room_number"] == "LH-101" and e["needs_review"] is True for e in rng_entries)
    assert any("Count=5" in w for w in rng_warnings)


def test_universal_proctor_fees_mismatch_and_search_generation(local_client):
    import io
    from openpyxl import Workbook

    client, tok = local_client
    hdrs = {"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": tok}

    # 1. Proctor Directory CSV -> auto-detected as proctor_directory with fact-only search questions
    proctor_csv = (
        "Proctor Name,Department,Section,Email,Phone,Office\n"
        "Dr. Kavitha R,CSE,CSE 04,kavitha@snpsu.edu.in,9845012345,Block A Cabin 204\n"
        "Prof. Mahesh K,CSE,CSE 02,mahesh@snpsu.edu.in,9845099999,Block B Room 105\n"
    ).encode("utf-8")
    r_proc = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "CSE 04 Proctor Details", "description": "Assigned mentors"},
        files={"file": ("proctors.csv", proctor_csv, "text/csv")},
    )
    assert r_proc.status_code == 200
    proc_body = r_proc.json()
    assert proc_body["detected_category"] == "proctor_directory"
    assert not proc_body["mismatch_warning"]
    assert len(proc_body["universal_records"]) >= 2
    questions_blob = " | ".join(q["question_text"] for q in proc_body["search_questions"]).lower()
    assert "proctor" in questions_blob
    assert "kavitha" in questions_blob

    # 2. Private SRN Pending Fees XLSX -> isolated into student_records, never exposed in shared chunks
    wb = Workbook()
    ws = wb.active
    ws.title = "PendingFees"
    ws.append(["SRN", "Student Name", "Fee Status", "Pending Amount", "Due Date"])
    ws.append(["25SUUBECS0210", "Aarav Sharma", "Pending", "18500", "2026-12-20"])
    ws.append(["25SUUBECS0999", "Diya Rao", "Paid", "0", "2026-12-20"])
    buf = io.BytesIO()
    wb.save(buf)
    r_fee = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Pending Tuition Fees Dec 2026"},
        files={"file": ("fees.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_fee.status_code == 200
    fee_body = r_fee.json()
    assert fee_body["detected_category"] == "fee_rules"
    assert len(fee_body["student_records"]) == 2
    srns = {r["srn"] for r in fee_body["student_records"]}
    assert srns == {"25SUUBECS0210", "25SUUBECS0999"}
    chunks_blob = " ".join(c["chunk_text"] for c in fee_body["chunks"])
    assert "25SUUBECS0210" not in chunks_blob
    assert "18500" not in chunks_blob
    assert "srn-protected" in chunks_blob.lower()

    # 3. Title vs Content Mismatch Flagging
    seating_csv = b"SRN,Room,Seat\n25SUUBECS0210,A309,B-14\n25SUUBECS0211,A310,B-15\n"
    r_mis = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "CSE 04 Proctor Contact Details"},
        files={"file": ("mismatch.csv", seating_csv, "text/csv")},
    )
    assert r_mis.status_code == 200
    mis_body = r_mis.json()
    assert mis_body["detected_category"] == "exam_seating"
    assert mis_body["mismatch_warning"]
    assert mis_body["mismatch_warning"] in mis_body["warnings"]

    # 4. Generic Arbitrary Table Extractor on unseen topic ("College Bus Routes.xlsx" — 0 hardcoded bus rules)
    wb_bus = Workbook()
    ws_bus = wb_bus.active
    ws_bus.title = "Routes"
    ws_bus.append(["Route No", "Boarding Point", "Pickup Time", "Driver Phone"])
    ws_bus.append(["Route 4", "Hebbal Ring Road", "7:45 AM", "9845077889"])
    ws_bus.append(["Route 9", "Yelahanka New Town", "8:00 AM", "9845077990"])
    bus_buf = io.BytesIO()
    wb_bus.save(bus_buf)
    r_bus = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "College Bus Routes"},
        files={"file": ("bus_routes.xlsx", bus_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_bus.status_code == 200
    bus_body = r_bus.json()
    assert len(bus_body["universal_records"]) == 2
    assert bus_body["universal_records"][0]["details"]["Boarding Point"] == "Hebbal Ring Road"
    assert bus_body["universal_records"][0]["details"]["Pickup Time"] == "7:45 AM"
    bus_qs = " | ".join(q["question_text"] for q in bus_body["search_questions"]).lower()
    assert "hebbal" in bus_qs or "route 4" in bus_qs



def test_wrapped_srn_header_only_preview_and_column_search_questions(local_client):
    """Future-proof test: wrapped/multiline SRNs, dynamic column search questions, and zero-PII header preview."""
    import io
    from docx import Document
    from app.universal_intelligence import build_compact_ai_preview

    client, tok = local_client
    hdrs = {"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": tok}

    # Build a DOCX containing an unseen student allocation sheet with wrapped multiline SRNs
    doc = Document()
    doc.add_heading("SNPSU Campus Hackathon Allocation", level=1)
    tbl = doc.add_table(rows=4, cols=5)
    headers = ["SRN", "Student Name", "Hackathon Team", "Table No", "Mentor"]
    for c_idx, h in enumerate(headers):
        tbl.cell(0, c_idx).text = h
    rows_data = [
        ["25SUUBECS0\n210", "Bhimanna", "Team Nova", "T-12", "Prof. Rajesh"],
        ["25SUUBECS0\n211", "Kiran", "Team Atlas", "T-14", "Prof. Meena"],
        ["NOTE", "Legend: Bring college ID card", "Report 9 AM", "-", "-"],
    ]
    for r_idx, row_vals in enumerate(rows_data, start=1):
        for c_idx, val in enumerate(row_vals):
            tbl.cell(r_idx, c_idx).text = val

    buf = io.BytesIO()
    doc.save(buf)

    resp = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Hackathon Team Allocation"},
        files={
            "file": (
                "hackathon_teams.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    srns = {r["srn"] for r in body["student_records"]}
    assert srns == {"25SUUBECS0210", "25SUUBECS0211"}

    # Ensure zero SRN PII leaks into shared chunks
    chunks_blob = " ".join(c["chunk_text"] for c in body["chunks"])
    assert "25SUUBECS0210" not in chunks_blob
    assert "25SUUBECS0211" not in chunks_blob
    assert "Team Nova" not in chunks_blob

    # Column-header search questions should cover unseen dynamic columns automatically
    q_blob = " | ".join(q["question_text"] for q in body["search_questions"]).lower()
    assert "hackathon team" in q_blob or "table no" in q_blob

    # Verify zero-PII header-only preview omits every SRN and student row while retaining title + headers
    preview = build_compact_ai_preview(
        title="Hackathon Team Allocation",
        description="Official team list",
        tables=body["extracted_tables"],
        raw_text=body["raw_extracted_text"],
        header_only_pii_safe=True,
    )
    assert "Hackathon Team Allocation" in preview
    assert "SRN Table Schema" in preview
    assert "Columns:" in preview
    assert "Hackathon Team" in preview
    assert "Table No" in preview
    assert "25SUUBECS0210" not in preview
    assert "25SUUBECS0211" not in preview
    assert "Team Nova" not in preview
    assert "Team Atlas" not in preview



def test_v070_key_value_prose_facts_stacked_headers_and_linked_questions(local_client):
    """Verify v0.7.0 Key-Value 2-col table, prose deadline/bullet facts, stacked 2-row headers, and linked search questions."""
    import io
    from docx import Document

    client, tok = local_client
    hdrs = {"Authorization": "Bearer valid-admin-jwt", "X-Local-Pairing-Token": tok}

    doc = Document()
    doc.add_heading("SNPSU Annual Tech Fest Circular", level=1)
    doc.add_paragraph("Registration Deadline: 2026-12-22")
    doc.add_paragraph("- Caution deposit of ₹250 is refundable after attending both sessions.")
    doc.add_paragraph("- Students must carry their university ID card to enter the auditorium.")

    # 2-column Key-Value info box
    kv_tbl = doc.add_table(rows=3, cols=2)
    kv_rows = [
        ["Particulars", "Details"],
        ["Main Venue", "Block B Auditorium"],
        ["Student Helpline", "+91 9876543210"],
    ]
    for ri, rv in enumerate(kv_rows):
        for ci, v in enumerate(rv):
            kv_tbl.cell(ri, ci).text = v

    # Stacked 2-row table headers
    st_tbl = doc.add_table(rows=4, cols=3)
    st_rows = [
        ["Lab", "Sub", "Room"],
        ["Batch", "Code", "No"],
        ["B1", "25CSL36", "CL-204"],
        ["B2", "25CSL37", "CL-205"],
    ]
    for ri, rv in enumerate(st_rows):
        for ci, v in enumerate(rv):
            st_tbl.cell(ri, ci).text = v

    buf = io.BytesIO()
    doc.save(buf)

    resp = client.post(
        "/local/process",
        headers=hdrs,
        data={"doc_category": "auto", "title": "Annual Tech Fest Circular"},
        files={
            "file": (
                "tech_fest.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    urecs = body["universal_records"]
    rec_ids = {r.get("id") for r in urecs if r.get("id")}
    assert len(rec_ids) == len(urecs) and len(urecs) >= 6

    all_summaries = " | ".join(r.get("summary_text", "") for r in urecs)
    assert "Block B Auditorium" in all_summaries
    assert "+91 9876543210" in all_summaries
    assert "2026-12-22" in all_summaries
    assert "₹250" in all_summaries

    # Stacked headers merged cleanly ("Lab Batch", "Sub Code", "Room No")
    stacked_hits = [r for r in urecs if isinstance(r.get("details"), dict) and "Sub Code" in r["details"]]
    assert len(stacked_hits) == 2
    assert stacked_hits[0]["details"]["Lab Batch"] == "B1"
    assert stacked_hits[0]["details"]["Room No"] == "CL-204"

    # Linked synonym-rich search questions point directly via target_record_id
    sqs = body["search_questions"]
    linked_qs = [q for q in sqs if q.get("target_record_id") in rec_ids]
    assert len(linked_qs) >= 5
    q_blob = " | ".join(q["question_text"].lower() for q in sqs)
    assert "how much" in q_blob or "deadline" in q_blob
    assert "where is" in q_blob
    assert "contact" in q_blob
    assert all((q.get("rule_spec") or {}).get("engine") == "auto_rule_card" and (q.get("rule_spec") or {}).get("fields") for q in linked_qs)
