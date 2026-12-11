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
