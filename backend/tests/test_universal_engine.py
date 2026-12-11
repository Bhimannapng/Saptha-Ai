"""Comprehensive tests for Universal Document Intelligence, Domain Guard, Fast Paths, and SNPSU Excel parsing."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import docx
import openpyxl
from pptx import Presentation
from pypdf import PdfWriter
import pytest
import xlwt

from tests.test_saptha_ai import test_env  # noqa: F401

from app.services.classifier import classify_document_deterministically
from app.services.domain_guard import OFF_TOPIC_POLITE_REPLY, evaluate_question_domain
from app.services.file_parser import (
    DocumentValidationError,
    prepare_document_for_extraction,
    validate_upload_file,
)
from app.services.xlsx_timetable_adapter import extract_timetable_deterministically


REAL_WORKBOOK_PATH = Path(
    "/Users/bhimanna/.gemini/antigravity/brain/b82e14c4-0634-4371-a4e3-021f6f0bb1b0/.user_uploaded/media_1796919449914_71671828.xlsx"
)


def _make_docx_bytes() -> bytes:
    d = docx.Document()
    d.add_heading("CSE 3rd Semester Data Structures Syllabus", level=1)
    d.add_paragraph("Course Code: 25BECSE303. Credits: 4.")
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Module"
    table.cell(0, 1).text = "Topics"
    table.cell(1, 0).text = "Module 1"
    table.cell(1, 1).text = "Stacks, Queues, Linked Lists"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Academic Calendar Overview 2026-27"
    slide.placeholders[1].text = "Odd Semester Commencement: 09 July 2026\nCIE-1 Exam Starts: 18 September 2026"
    slide.notes_slide.notes_text_frame.text = "Approved by Academic Council SNPSU"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _make_pdf_with_text_bytes() -> bytes:
    # Build minimal valid PDF containing selectable Helvetica text
    content = b"BT /F1 12 Tf 72 720 Td (UNIVERSITY NOTICE: Holiday declared on 15 Aug 2026 for Independence Day.) Tj ET"
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(content)} >> stream\n".encode("ascii") + content + b"\nendstream endobj\n",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF".encode("ascii"))
    return out.getvalue()


def test_universal_formats_validation_and_chunk_traceability() -> None:
    max_bytes = 10 * 1024 * 1024

    # DOCX
    docx_parsed = prepare_document_for_extraction("syllabus.docx", _make_docx_bytes(), max_bytes)
    assert docx_parsed.file_type == "docx"
    assert "25BECSE303" in docx_parsed.text_representation
    assert "Stacks, Queues, Linked Lists" in docx_parsed.text_representation
    assert len(docx_parsed.chunks) >= 1

    # PPTX
    pptx_parsed = prepare_document_for_extraction("calendar.pptx", _make_pptx_bytes(), max_bytes)
    assert pptx_parsed.file_type == "pptx"
    assert pptx_parsed.slide_count == 1
    assert "Academic Council SNPSU" in pptx_parsed.text_representation
    assert pptx_parsed.chunks[0].source_slide == 1

    # TXT
    txt_parsed = prepare_document_for_extraction(
        "circular.txt", b"CIRCULAR Ref No 42: Campus library stays open until 8 PM.", max_bytes
    )
    assert txt_parsed.file_type == "txt"
    assert "Campus library" in txt_parsed.text_representation

    # RTF
    rtf_bytes = rb"{\rtf1\ansi\deff0 {\fonttbl {\f0 Arial;}} University Rules and Regulations apply to all students.}"
    rtf_parsed = prepare_document_for_extraction("rules.rtf", rtf_bytes, max_bytes)
    assert rtf_parsed.file_type == "rtf"
    assert "University Rules" in rtf_parsed.text_representation

    # PDF text extraction
    pdf_parsed = prepare_document_for_extraction("notice.pdf", _make_pdf_with_text_bytes(), max_bytes)
    assert pdf_parsed.file_type == "pdf"
    assert pdf_parsed.needs_ocr is False
    assert "Holiday declared on 15 Aug 2026" in pdf_parsed.text_representation
    assert pdf_parsed.chunks[0].source_page == 1

    # Legacy .xls spreadsheet extraction + deterministic timetable
    wb_xls = xlwt.Workbook()
    ws_xls = wb_xls.add_sheet("Timetable")
    ws_xls.write(0, 0, "Day/Time")
    ws_xls.write(0, 1, "09:00 to 10:00")
    ws_xls.write(1, 0, "MON")
    ws_xls.write(1, 1, "Operating Systems(LH-102)")
    xls_buf = io.BytesIO()
    wb_xls.save(xls_buf)
    xls_bytes = xls_buf.getvalue()
    xls_parsed = prepare_document_for_extraction("legacy.xls", xls_bytes, max_bytes)
    assert xls_parsed.file_type == "xls"
    assert "Operating Systems" in xls_parsed.text_representation
    xls_tt = extract_timetable_deterministically("xls", xls_bytes, branch_hint="CSE", semester_hint=3, section_hint="CSE01")
    assert xls_tt.handled is True
    assert xls_tt.entries[0]["classroom"] == "LH-102"

    # Images flagged for OCR
    png_parsed = prepare_document_for_extraction("scan.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, max_bytes)
    assert png_parsed.needs_ocr is True
    assert png_parsed.mime_type == "image/png"
    assert validate_upload_file("photo.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 16, max_bytes)[0] == "jpg"
    assert validate_upload_file("card.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 12, max_bytes)[0] == "webp"

    # Legacy .doc/.ppt & macro/script rejections
    with pytest.raises(DocumentValidationError, match="Legacy binary .doc"):
        validate_upload_file("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", max_bytes)
    with pytest.raises(DocumentValidationError, match="Legacy binary .ppt"):
        validate_upload_file("old.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", max_bytes)
    with pytest.raises(DocumentValidationError, match="active script"):
        validate_upload_file("malicious.pdf", b"%PDF-1.7\n/Launch /Action", max_bytes)

    # Macro binary inside .xlsx blocked
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/vbaProject.bin", b"macro-payload")
    with pytest.raises(DocumentValidationError, match="Macro-enabled"):
        validate_upload_file("macro.xlsx", buf.getvalue(), max_bytes)


def test_deterministic_classifier_and_domain_guard() -> None:
    c_tt = classify_document_deterministically("sem3.xlsx", "Sem 3 Timetable", "Day/Time\nMON\nTea Break\nCourse Allocation", "auto")
    assert c_tt.category == "timetable"
    assert c_tt.needs_ai_classification is False

    c_syl = classify_document_deterministically("ds.docx", "DS Syllabus", "Syllabus Module 1 Course Outcomes Text Books", "auto")
    assert c_syl.category == "syllabus"
    assert c_syl.needs_ai_classification is False

    c_ambig = classify_document_deterministically("scan01.png", "Page 1", "", "auto")
    assert c_ambig.needs_ai_classification is True

    # Domain guard: greetings, valid queries, dynamic subjects, off-topic
    assert evaluate_question_domain("Hi Saptha AI").category == "greeting"
    assert evaluate_question_domain("What subject do I have at 11:30 AM tomorrow?").category == "university"
    assert evaluate_question_domain("Explain 25BECSE301 syllabus", known_subjects={"Probability and Statistical Methods", "25BECSE301"}).category == "university"
    assert evaluate_question_domain("Who will win the cricket match?").reply == OFF_TOPIC_POLITE_REPLY
    assert evaluate_question_domain("Write a random story").reply == OFF_TOPIC_POLITE_REPLY
    assert evaluate_question_domain("What is the weather today?").reply == OFF_TOPIC_POLITE_REPLY
    assert evaluate_question_domain("Write python code for binary search").reply == OFF_TOPIC_POLITE_REPLY


def test_snpsu_real_workbook_deterministic_extraction_and_fast_paths(test_env) -> None:
    if not REAL_WORKBOOK_PATH.exists():
        pytest.skip("Real workbook file not present on host.")

    raw = REAL_WORKBOOK_PATH.read_bytes()
    res = extract_timetable_deterministically("xlsx", raw)
    assert res.handled is True
    assert res.sheets_inspected == 1
    assert len(res.sections_detected) == 30
    assert res.sections_detected[0] == "CSE01"
    assert res.sections_detected[-1] == "CSE30"
    assert len(res.entries) == 808

    # Spot check 3CSE04 (Monday Period 1 COA in A601 & Tuesday 09:00-11:00 merged Lab)
    cse04 = [e for e in res.entries if e["section"] == "CSE04"]
    assert len(cse04) == 27
    mon_first = next(e for e in cse04 if e["day_of_week"] == 0 and e["start_time"] == "09:00")
    assert mon_first["subject_name"] == "Computer Organization and Architecture"
    assert mon_first["subject_code"] == "25BECSE304"
    assert mon_first["classroom"] == "A601"
    assert mon_first["source_cell"] == "B109"

    tue_lab = next(e for e in cse04 if e["day_of_week"] == 1 and e["start_time"] == "09:00")
    assert tue_lab["end_time"] == "11:00"
    assert "B1: A305" in (tue_lab["classroom"] or "")
    assert tue_lab["source_cell"] == "B110:C110"

    # End-to-end API upload + publish of the real workbook with ZERO Gemini calls
    client, _repo, ai = test_env
    ai.fail_mode = True  # Must succeed even when Gemini is down!
    admin_h = {"Authorization": "Bearer admin"}
    s1_h = {"Authorization": "Bearer student1"}
    client.put(
        "/api/student/profile",
        headers=s1_h,
        json={"full_name": "Bhimanna", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
    )

    up = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "CSE Sem 3 Official Timetable"},
        files={"file": ("III_Time_Table.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert up.status_code == 200
    body = up.json()
    assert body["extraction"]["extraction_mode"] == "deterministic"
    assert body["extraction"]["entry_count"] == 808
    doc_id = body["document"]["id"]

    # Duplicate upload returns reused doc cleanly without re-creating
    dup = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Duplicate Upload"},
        files={"file": ("III_Time_Table.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert dup.status_code == 200
    assert dup.json()["extraction"]["duplicate_reused"] is True

    # Publish & query time-slot + weekday + off-topic with Gemini disabled
    pub = client.post(f"/api/admin/documents/{doc_id}/publish", headers=admin_h)
    assert pub.status_code == 200

    # Fast-path time slot query on Monday at 11:30 AM -> OOP (25BECSE302)
    q_time = client.post("/api/student/ask", headers=s1_h, json={"question": "What subject do I have at 11:30 AM on Monday?"})
    assert q_time.status_code == 200
    ans_time = q_time.json()
    assert ans_time["used_ai"] is False
    assert "Object Oriented Programming" in ans_time["answer"]
    assert "A601" in ans_time["answer"]

    # Off-topic query blocked cleanly with 0 AI calls even when Gemini is failing
    q_off = client.post("/api/student/ask", headers=s1_h, json={"question": "Who will win a cricket match?"})
    assert q_off.status_code == 200
    assert q_off.json()["answer"] == OFF_TOPIC_POLITE_REPLY
    assert q_off.json()["used_ai"] is False


def test_universal_document_end_to_end_lifecycle(test_env) -> None:
    client, _repo, _ai = test_env
    admin_h = {"Authorization": "Bearer admin"}
    s1_h = {"Authorization": "Bearer student1"}
    client.put(
        "/api/student/profile",
        headers=s1_h,
        json={"full_name": "Aarav", "branch": "CSE", "semester": 3, "section": "CSE01", "srn": "25SUUBECS0210"},
    )

    up_docx = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "DS Syllabus"},
        files={"file": ("ds_syllabus.docx", _make_docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert up_docx.status_code == 200
    doc_data = up_docx.json()["document"]
    assert doc_data["doc_category"] == "syllabus"
    assert len(doc_data["chunks"]) >= 1

    pub = client.post(f"/api/admin/documents/{doc_data['id']}/publish", headers=admin_h)
    assert pub.status_code == 200

    ask = client.post("/api/student/ask", headers=s1_h, json={"question": "What modules are in my Data Structures syllabus?"})
    assert ask.status_code == 200
    assert ask.json()["source_type"] == "hybrid"
    assert any(r["title"] == "DS Syllabus" for r in ask.json()["references"])

    # Scanned image upload waits in awaiting_cloud_ai (0 silent Gemini calls) until explicit fallback opt-in
    up_img = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Notice Photo"},
        files={"file": ("notice.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "image/png")},
    )
    assert up_img.status_code == 200
    img_doc_id = up_img.json()["document"]["id"]
    assert up_img.json()["document"]["status"] == "awaiting_cloud_ai"
    assert up_img.json()["extraction"]["gemini_recommendation"]["recommended"] is True

    # Explicit Cloud Gemini fallback opt-in runs Vision OCR cleanly
    ocr_fb = client.post(f"/api/admin/documents/{img_doc_id}/gemini-fallback?confirm=true", headers=admin_h)
    assert ocr_fb.status_code == 200
    assert ocr_fb.json()["document"]["status"] == "review_ready"
    assert ocr_fb.json()["document"]["chunks"][0]["chunk_text"].startswith("OCR Extracted Notice")
