"""Tests for HybridStorageService (S3 + BYTEA fallback), /documents/ingest-local, cost control, and academic calendar."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from app.services.storage import HybridStorageService, StorageService


class FakePGStorage(StorageService):
    """In-memory mock representing legacy PostgresStorageService BYTEA fallback."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str | None:
        self.blobs[document_id] = data
        return None

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        return self.blobs[document_id]

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        self.blobs.pop(document_id, None)


class FakeS3Storage:
    """In-memory mock representing Neon Object Storage (S3)."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str:
        storage_key = f"documents/{document_id}/{filename or 'document'}"
        self.objects[storage_key] = data
        return storage_key

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        assert storage_key is not None
        return self.objects[storage_key]

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        if storage_key:
            self.objects.pop(storage_key, None)


def test_hybrid_storage_routes_s3_and_legacy_bytea_fallback() -> None:
    pg = FakePGStorage()
    s3 = FakeS3Storage()
    hybrid = HybridStorageService(primary_s3=s3, fallback_pg=pg)  # type: ignore[arg-type]

    assert hybrid.active_provider_name == "neon_s3"
    key = hybrid.save_bytes("doc-s3", b"%PDF-hello", "application/pdf", "notice.pdf")
    assert key == "documents/doc-s3/notice.pdf"
    assert s3.objects[key] == b"%PDF-hello"
    assert "doc-s3" not in pg.blobs

    # Legacy BYTEA record retrieval falls back cleanly when storage_key is None
    pg.save_bytes("legacy-doc", b"legacy-data")
    assert hybrid.get_bytes("legacy-doc", storage_key=None) == b"legacy-data"
    assert hybrid.get_bytes("doc-s3", storage_key=key) == b"%PDF-hello"

    # Delete removes cleanly from active S3 or legacy PG
    hybrid.delete_bytes("doc-s3", storage_key=key)
    hybrid.delete_bytes("legacy-doc", storage_key=None)
    assert key not in s3.objects
    assert "legacy-doc" not in pg.blobs


def test_local_ingest_endpoint_review_publish_and_calendar_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_saptha_ai import FakeAIEngine, InMemoryRepo
    from app.config import Settings
    from app.main import create_app
    from app.services.chat_service import clear_qa_cache
    from fastapi.testclient import TestClient

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "student": {"uid": "fb_stu", "email": "s@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)

    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer student"}
    client.put(
        "/api/student/profile",
        headers=stu_h,
        json={"full_name": "Kiran", "branch": "CSE", "semester": 3, "section": "CSE01", "srn": "25SUUBECS0211"},
    )

    extraction_payload: dict[str, Any] = {
        "detected_category": "academic_calendar",
        "classification_confidence": "high",
        "processing_source": "local_mac",
        "processing_duration_ms": 42,
        "page_or_sheet_count": 1,
        "extracted_chars": 180,
        "ocr_chars": 0,
        "ocr_confidence_avg": None,
        "unreadable_sections": [],
        "warnings": [],
        "extracted_tables": [{"source_sheet": "Calendar", "rows": [["Date", "Event"], ["2026-12-25", "Christmas Holiday"]]}],
        "raw_extracted_text": "Date | Event\n2026-12-25 | Christmas Holiday",
        "chunks": [{"chunk_index": 0, "chunk_text": "2026-12-25 | Christmas Holiday", "extraction_method": "text", "source_sheet": "Calendar"}],
        "timetable_entries": [],
        "exam_seating_entries": [],
        "academic_calendar_entries": [
            {
                "event_title": "Christmas Holiday",
                "event_type": "holiday",
                "start_date": "2026-12-25",
                "end_date": "2026-12-25",
                "source_sheet": "Calendar",
                "source_row": 2,
                "confidence": "high",
                "needs_review": False,
            }
        ],
        "universal_records": [],
        "summary_text": "Locally extracted 1 academic calendar holiday.",
    }
    csv_bytes = b"Date,Event\n2026-12-25,Christmas Holiday\n"

    # Student token cannot ingest locally processed docs
    forbidden = client.post(
        "/api/admin/documents/ingest-local",
        headers=stu_h,
        data={"title": "Odd 2026 Calendar", "extraction_json": json.dumps(extraction_payload)},
        files={"file": ("cal.csv", csv_bytes, "text/csv")},
    )
    assert forbidden.status_code == 403

    # Admin ingests local extract -> saved as review_ready, NEVER auto-published, 0 AI calls
    res = client.post(
        "/api/admin/documents/ingest-local",
        headers=admin_h,
        data={"title": "Odd 2026 Calendar", "extraction_json": json.dumps(extraction_payload)},
        files={"file": ("cal.csv", csv_bytes, "text/csv")},
    )
    assert res.status_code == 200
    doc = res.json()["document"]
    assert doc["status"] == "review_ready"
    assert doc["processing_source"] == "local_mac"
    assert len(doc["academic_calendar_entries"]) == 1
    assert ai.calls == 0

    # Duplicate upload reuses existing record with 0 extra cost
    dup = client.post(
        "/api/admin/documents/ingest-local",
        headers=admin_h,
        data={"title": "Odd 2026 Calendar Copy", "extraction_json": json.dumps(extraction_payload)},
        files={"file": ("cal.csv", csv_bytes, "text/csv")},
    )
    assert dup.status_code == 200
    assert dup.json()["extraction"]["duplicate_reused"] is True

    # Review edit + publish calendar
    edit_res = client.put(
        f"/api/admin/documents/{doc['id']}/review",
        headers=admin_h,
        json={
            "doc_category": "academic_calendar",
            "academic_calendar_entries": [
                {
                    "event_title": "Winter Break Holiday",
                    "event_type": "holiday",
                    "start_date": "2026-12-25",
                    "end_date": "2026-12-26",
                    "needs_review": False,
                }
            ],
        },
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["academic_calendar_entries"][0]["event_title"] == "Winter Break Holiday"

    pub_res = client.post(f"/api/admin/documents/{doc['id']}/publish", headers=admin_h)
    assert pub_res.status_code == 200
    assert pub_res.json()["document"]["status"] == "published"

    # Student calendar query answers directly from published DB records with 0 Gemini calls!
    ask = client.post("/api/student/ask", headers=stu_h, json={"question": "When are the university holidays?"})
    assert ask.status_code == 200
    ans = ask.json()
    assert ans["used_ai"] is False
    assert "Winter Break Holiday" in ans["answer"]
    assert ai.calls == 0

    # Gemini fallback rejects confirm=false safely
    reject_fb = client.post(f"/api/admin/documents/{doc['id']}/gemini-fallback?confirm=false", headers=admin_h)
    assert reject_fb.status_code == 400
    assert ai.calls == 0


def test_cloud_universal_seating_layout_map_unnest_and_room_only_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_saptha_ai import FakeAIEngine, InMemoryRepo
    from app.config import Settings
    from app.db import _EXAM_SEATING_UNNEST_COLS, _bulk_insert_unnest
    from app.main import create_app
    from app.services.ai_engine import AIResult
    from app.services.chat_service import clear_qa_cache
    from app.services.deterministic_records import extract_exam_seating_deterministically
    from fastapi.testclient import TestClient

    # 1. Verify plain-text room-block + banner extraction handles cloud PDFs cleanly
    plain_pdf_text = (
        "School of Engineering\n"
        "III - IA-II\n"
        "Date: 11-12-2026\n"
        "Time: 2:00 PM - 3:30 PM\n"
        "25BECSE305\n"
        "Database Management System\n"
        "A309 2 3CSE04\n"
        "25SUUBECS0210, 25SUUBECS0211\n"
    )
    det_rows = extract_exam_seating_deterministically(
        file_type="pdf",
        data=b"",
        text=plain_pdf_text,
        srn_regex=r"^\d{2}[A-Z]{3,6}\d{3,4}[A-Z0-9]*$",
    )
    assert len(det_rows) == 2
    r_0210 = next(r for r in det_rows if r["srn"] == "25SUUBECS0210")
    assert r_0210["room_number"] == "A309"
    assert r_0210["seat_number"] is None
    assert r_0210["exam_date"] == "2026-12-11"
    assert r_0210["start_time"] == "14:00"
    assert r_0210["end_time"] == "15:30"
    assert r_0210["subject_code"] == "25BECSE305"

    # 2. Verify PostgreSQL UNNEST helper transposes tuples into typed array parameters cleanly
    captured_sql: list[tuple[str, tuple[Any, ...]]] = []

    class _FakeCur:
        def execute(self, sql: str, params: tuple[Any, ...]) -> None:
            captured_sql.append((sql, params))

    sample_row = tuple(
        ["id-1", "ver-1", "III - IA-II", "2026-12-11", "14:00", "15:30", "25SUUBECS0210", None, "DBMS", "25BECSE305", "A309", None, "Section 3CSE04", "Page 1", 17, None, "high", False, None]
    )
    _bulk_insert_unnest(_FakeCur(), "exam_seating_entries", _EXAM_SEATING_UNNEST_COLS, [sample_row], trailing_const={"is_active": "FALSE"})
    assert len(captured_sql) == 1
    assert "UNNEST(" in captured_sql[0][0]
    assert "SELECT *, FALSE FROM UNNEST" in captured_sql[0][0]
    assert len(captured_sql[0][1]) == len(_EXAM_SEATING_UNNEST_COLS)
    assert captured_sql[0][1][6] == ["25SUUBECS0210"]

    # 3. Verify compact ~300-token TableLayoutMap Gemini fallback + room-only student answer formatting
    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    ai.layout_calls = 0

    def fake_infer_layout(banner_text: str, sample_rows: list[list[Any]]) -> AIResult:
        ai.calls += 1
        ai.layout_calls += 1
        return AIResult(
            data={
                "header_row_index": 0,
                "srn_col": 1,
                "room_col": 0,
                "seat_col": None,
                "name_col": None,
                "count_col": None,
                "section_col": None,
                "date_col": None,
                "time_col": None,
                "subject_col": None,
                "subject_code_col": None,
                "block_col": None,
                "exam_name": "IA-II",
                "exam_date": "2026-12-11",
                "start_time": "14:00",
                "end_time": "15:30",
                "subject_name": "Database Management System",
                "subject_code": "25BECSE305",
            },
            model_used="gemini-2.5-flash-lite",
            input_tokens=210,
            output_tokens=65,
            estimated_cost_usd=0.00004,
            latency_ms=40,
        )

    ai.infer_exam_seating_layout = fake_infer_layout  # type: ignore[attr-defined]
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "student": {"uid": "fb_stu", "email": "s@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)
    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer student"}

    client.put(
        "/api/student/profile",
        headers=stu_h,
        json={"full_name": "Aarav", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
    )

    # Also explicitly test invoking compact TableLayoutMap ~300-token gemini-fallback!
    custom_csv = b"Loc,Id\nA309,CAND00210\n"
    up2 = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "exam_seating", "title": "Custom ID Sheet", "allow_gemini_fallback": "false"},
        files={"file": ("custom.csv", custom_csv, "text/csv")},
    )
    assert up2.status_code == 200
    assert up2.json()["document"]["status"] == "awaiting_cloud_ai"
    assert ai.calls == 0

    fb = client.post(
        f"/api/admin/documents/{up2.json()['document']['id']}/gemini-fallback?confirm=true",
        headers=admin_h,
    )
    assert fb.status_code == 200
    fb_body = fb.json()
    assert ai.layout_calls == 1
    assert fb_body["extraction"]["extraction_mode"] == "gemini_layout_map"
    assert fb_body["document"]["entries"][0]["srn"] == "CAND00210"
    assert fb_body["document"]["entries"][0]["room_number"] == "A309"

    # Publish clean local ingest with room A309 & seat_number=None and verify student response omits "Seat TBA"
    ing = client.post(
        "/api/admin/documents/ingest-local",
        headers=admin_h,
        data={
            "title": "IA 2 Room Sheet",
            "extraction_json": json.dumps({
                "detected_category": "exam_seating",
                "classification_confidence": "high",
                "processing_source": "local_mac",
                "processing_duration_ms": 15,
                "page_or_sheet_count": 1,
                "extracted_chars": 120,
                "ocr_chars": 0,
                "warnings": [],
                "extracted_tables": [],
                "chunks": [],
                "timetable_entries": [],
                "exam_seating_entries": det_rows,
                "academic_calendar_entries": [],
                "universal_records": [],
                "summary_text": "2 rows",
            }),
        },
        files={"file": ("seating.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert ing.status_code == 200
    doc_seat_id = ing.json()["document"]["id"]
    pub = client.post(f"/api/admin/documents/{doc_seat_id}/publish", headers=admin_h)
    assert pub.status_code == 200

    ask = client.post("/api/student/ask", headers=stu_h, json={"question": "Where is my exam seat?"})
    assert ask.status_code == 200
    answer = ask.json()["answer"]
    assert "A309" in answer
    assert "Room allotment" in answer
    assert "Seat TBA" not in answer


def test_universal_document_management_privacy_isolation_and_hybrid_search(monkeypatch) -> None:
    """Verify template download, title mismatch, proctor lookup, SRN privacy locker, IST exam date filter, archive/replace, and 0-token search."""
    from datetime import timedelta
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from app.services.chat_service import clear_qa_cache
    from app.services.schedule_engine import get_ist_now
    from tests.test_saptha_ai import FakeAIEngine, InMemoryRepo

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "stu_a": {"uid": "fb_stu_a", "email": "a@gmail.com", "email_verified": True},
        "stu_b": {"uid": "fb_stu_b", "email": "b@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)
    admin_h = {"Authorization": "Bearer admin"}
    stu_a_h = {"Authorization": "Bearer stu_a"}
    stu_b_h = {"Authorization": "Bearer stu_b"}

    client.put(
        "/api/student/profile",
        headers=stu_a_h,
        json={"full_name": "Aarav Sharma", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
    )
    client.put(
        "/api/student/profile",
        headers=stu_b_h,
        json={"full_name": "Diya Rao", "branch": "CSE", "semester": 3, "section": "CSE02", "srn": "25SUUBECS0999"},
    )

    # 1. Optional Recommended Template Download (admin only)
    assert client.get("/api/admin/template?format=xlsx", headers=stu_a_h).status_code == 403
    tpl_x = client.get("/api/admin/template?format=xlsx", headers=admin_h)
    assert tpl_x.status_code == 200
    assert tpl_x.content[:2] == b"PK"
    tpl_d = client.get("/api/admin/template?format=docx", headers=admin_h)
    assert tpl_d.status_code == 200
    assert tpl_d.content[:2] == b"PK"

    # 2. Title-vs-Content Mismatch triggers needs_review
    mismatch_csv = b"SRN,Room,Seat\n25SUUBECS0210,A309,B-14\n"
    mis_res = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "CSE 04 Proctor Details", "allow_gemini_fallback": "false"},
        files={"file": ("upload.csv", mismatch_csv, "text/csv")},
    )
    assert mis_res.status_code == 200
    mis_doc = mis_res.json()["document"]
    assert mis_doc["status"] == "needs_review"
    assert mis_doc["mismatch_warning"]

    # 3. Proctor Directory -> auto-detect + approve -> publish -> 0-token section-scoped lookup
    proctor_csv = (
        b"Proctor Name,Department,Section,Email,Phone,Office\n"
        b"Dr. Kavitha R,CSE,CSE 04,kavitha@snpsu.edu.in,9845012345,Block A Cabin 204\n"
        b"Prof. Mahesh K,CSE,CSE 02,mahesh@snpsu.edu.in,9845099999,Block B Room 105\n"
    )
    up_proc = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "CSE 04 & 02 Proctor Directory", "description": "Department faculty mentors"},
        files={"file": ("proctors.csv", proctor_csv, "text/csv")},
    )
    assert up_proc.status_code == 200
    proc_doc = up_proc.json()["document"]
    assert proc_doc["doc_category"] == "proctor_directory"
    assert len(proc_doc["search_questions"]) >= 1

    appr = client.post(f"/api/admin/documents/{proc_doc['id']}/approve", headers=admin_h)
    assert appr.status_code == 200
    assert appr.json()["document"]["status"] == "approved"

    pub_proc = client.post(f"/api/admin/documents/{proc_doc['id']}/publish", headers=admin_h)
    assert pub_proc.status_code == 200
    assert pub_proc.json()["document"]["status"] == "published"

    ask_proc = client.post("/api/student/ask", headers=stu_a_h, json={"question": "Who is my proctor?"})
    assert ask_proc.status_code == 200
    assert ask_proc.json()["used_ai"] is False
    assert "Kavitha" in ask_proc.json()["answer"]
    assert "Block A Cabin 204" in ask_proc.json()["answer"]
    assert "Mahesh" not in ask_proc.json()["answer"]

    # 4. Private Student Locker (`student_records`) strict SRN privacy isolation
    fee_csv = (
        b"SRN,Student Name,Fee Status,Pending Amount,As Of Date\n"
        b"25SUUBECS0210,Aarav Sharma,Pending,Rs. 18500,2026-12-10\n"
        b"25SUUBECS0999,Diya Rao,Paid,0,2026-12-10\n"
    )
    up_fee = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Pending Tuition Fees List Dec 2026"},
        files={"file": ("fees.csv", fee_csv, "text/csv")},
    )
    assert up_fee.status_code == 200
    fee_doc = up_fee.json()["document"]
    assert len(fee_doc["student_records"]) == 2
    client.post(f"/api/admin/documents/{fee_doc['id']}/publish", headers=admin_h)

    ask_fee_a = client.post("/api/student/ask", headers=stu_a_h, json={"question": "What are my pending college fees?"})
    assert ask_fee_a.status_code == 200
    assert ask_fee_a.json()["used_ai"] is False
    assert "18500" in ask_fee_a.json()["answer"]

    ask_fee_b = client.post("/api/student/ask", headers=stu_b_h, json={"question": "What are my pending fees for 25SUUBECS0210?"})
    assert ask_fee_b.status_code == 200
    assert "18500" not in ask_fee_b.json()["answer"]
    assert "Paid" in ask_fee_b.json()["answer"]

    # 5. Exam Seating strict IST date filter ("today ia seating" vs "tomor ia seatng")
    tmrw_iso = (get_ist_now(settings.app_timezone).date() + timedelta(days=1)).isoformat()
    seat_csv = (
        "Exam,Date,Time,SRN,Room,Seat,Subject\n"
        f"IA-2,{tmrw_iso},14:00,25SUUBECS0210,B205,C-09,Data Structures\n"
    ).encode("utf-8")
    up_seat = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "exam_seating", "title": "Tomorrow IA Seating"},
        files={"file": ("ia_tmrw.csv", seat_csv, "text/csv")},
    )
    client.post(f"/api/admin/documents/{up_seat.json()['document']['id']}/publish", headers=admin_h)

    ask_today = client.post("/api/student/ask", headers=stu_a_h, json={"question": "today ia seating"})
    ask_tomor = client.post("/api/student/ask", headers=stu_a_h, json={"question": "tomor ia seatng"})
    assert ask_today.status_code == 200 and ask_tomor.status_code == 200
    assert "No exam seating is scheduled for **Today" in ask_today.json()["answer"]
    assert "B205" in ask_tomor.json()["answer"]

    # 6. Pre-DB greeting + off-topic refusal + Archive & Replace workflow
    g_res = client.post("/api/student/ask", headers=stu_a_h, json={"question": "hii"})
    assert g_res.json()["used_ai"] is False
    o_res = client.post("/api/student/ask", headers=stu_a_h, json={"question": "Who will win the cricket match tomorrow?"})
    assert o_res.json()["used_ai"] is False
    assert "Saptha AI" in o_res.json()["answer"]

    # Replace proctor doc -> archives v1 safely and stages replacement doc cleanly, then publish & archive v2
    rep_csv = (
        b"Proctor Name,Department,Section,Email,Office\n"
        b"Dr. Meera N,CSE,CSE 04,meera@snpsu.edu.in,Block C 301\n"
    )
    rep_res = client.post(
        f"/api/admin/documents/{proc_doc['id']}/replace",
        headers=admin_h,
        data={"doc_category": "proctor_directory", "title": "CSE 04 Proctor Updated"},
        files={"file": ("proctors_v2.csv", rep_csv, "text/csv")},
    )
    assert rep_res.status_code == 200
    rep_doc_id = rep_res.json()["document"]["id"]
    assert rep_doc_id != proc_doc["id"]
    assert client.get(f"/api/admin/documents/{proc_doc['id']}", headers=admin_h).json()["status"] == "archived"

    client.post(f"/api/admin/documents/{rep_doc_id}/publish", headers=admin_h)
    ask_proc_v2 = client.post("/api/student/ask", headers=stu_a_h, json={"question": "Who is my procter?"})
    assert "Meera" in ask_proc_v2.json()["answer"]
    assert "Kavitha" not in ask_proc_v2.json()["answer"]

    arch_res = client.post(f"/api/admin/documents/{rep_doc_id}/archive", headers=admin_h)
    assert arch_res.status_code == 200
    assert arch_res.json()["document"]["status"] == "archived"
    assert arch_res.json()["document"]["is_published"] is False
    assert ai.calls == 0


def test_c1_dynamic_category_auto_enrich_arbitrary_table_and_graceful_fallback(monkeypatch) -> None:
    """Verify Option C1 auto-creates unseen categories (bus_schedule), keeps deterministic rows, and falls back to generic Python if Gemini fails."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from app.services.chat_service import _detect_doc_category_hints, clear_qa_cache
    from tests.test_saptha_ai import FakeAIEngine, InMemoryRepo

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "stu": {"uid": "fb_stu", "email": "s@gmail.com", "email_verified": True},
        "stu_b": {"uid": "fb_stu_b", "email": "sb@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)
    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer stu"}
    stu_b_h = {"Authorization": "Bearer stu_b"}

    client.put(
        "/api/student/profile",
        headers=stu_h,
        json={"full_name": "Aarav", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
    )
    client.put(
        "/api/student/profile",
        headers=stu_b_h,
        json={"full_name": "Diya", "branch": "CSE", "semester": 3, "section": "CSE02", "srn": "25SUUBECS0999"},
    )

    # 1. Unseen College Bus Routes CSV -> Gemini auto-invents 'bus_schedule' category slug + search questions while preserving generic table rows!
    bus_csv = (
        b"Route No,Boarding Point,Pickup Time,Driver Phone\n"
        b"Route 4,Hebbal Ring Road,7:45 AM,9845077889\n"
        b"Route 9,Yelahanka New Town,8:00 AM,9845077990\n"
    )
    up_bus = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "College Bus Routes Odd 2026"},
        files={"file": ("bus_routes.csv", bus_csv, "text/csv")},
    )
    assert up_bus.status_code == 200
    bus_body = up_bus.json()
    assert bus_body["extraction"]["extraction_mode"] == "hybrid_c1_auto_enrich"
    bus_doc = bus_body["document"]
    assert bus_doc["doc_category"] == "bus_schedule"
    assert len(bus_doc["universal_records"]) == 2
    assert bus_doc["universal_records"][0]["details"]["Boarding Point"] == "Hebbal Ring Road"
    assert len(bus_doc["search_questions"]) >= 3

    client.post(f"/api/admin/documents/{bus_doc['id']}/publish", headers=admin_h)
    live_cat = repo.get_published_search_catalog()
    assert "bus_schedule" in _detect_doc_category_hints("What time does the Hebbal bus leave?", catalog=live_cat)

    ask_bus = client.post("/api/student/ask", headers=stu_h, json={"question": "What time does the Hebbal bus leave?"})
    assert ask_bus.status_code == 200
    assert ask_bus.json()["source_type"] == "university_records"
    assert ask_bus.json()["used_ai"] is False
    assert "Hebbal" in ask_bus.json()["answer"]
    assert "7:45" in ask_bus.json()["answer"]

    ask_bus_open = client.post("/api/student/ask", headers=stu_h, json={"question": "Summarize and compare all bus routes and boarding points"})
    assert ask_bus_open.status_code == 200
    assert ask_bus_open.json()["source_type"] == "hybrid"
    assert ask_bus_open.json()["used_ai"] is True

    # 1b. Dynamic unseen SRN personal sheet ("Bus Pass Status 2026") -> auto-matched with 0 AI & isolated per SRN!
    bus_pass_csv = (
        b"SRN,Bus Route,Pass Status,Valid Till\n"
        b"25SUUBECS0210,Route 4,Active,2027-05-30\n"
    )
    up_bp = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Bus Pass Status 2026"},
        files={"file": ("bus_pass.csv", bus_pass_csv, "text/csv")},
    )
    assert up_bp.status_code == 200
    bp_doc = up_bp.json()["document"]
    assert len(bp_doc["student_records"]) == 1
    client.post(f"/api/admin/documents/{bp_doc['id']}/publish", headers=admin_h)

    ask_bp = client.post("/api/student/ask", headers=stu_h, json={"question": "Check my bus pass status"})
    assert ask_bp.status_code == 200
    assert ask_bp.json()["used_ai"] is False
    assert "Active" in ask_bp.json()["answer"]
    assert "Route 4" in ask_bp.json()["answer"]

    ask_bp_b = client.post("/api/student/ask", headers=stu_b_h, json={"question": "Check my bus pass status"})
    assert "Route 4" not in ask_bp_b.json()["answer"]

    # 2. Gemini outage during upload of unseen general TXT -> falls back gracefully to generic Python extraction (status == review_ready)
    ai.fail_mode = True
    hostel_txt = b"SAPTHAGIRI HOSTEL RULES\nCurfew Time: 10:00 PM\nMess Breakfast: 7:30 AM to 9:00 AM\nWarden Cabin: Block H-101\n"
    up_hostel = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Boys Hostel Rules & Mess Timings"},
        files={"file": ("hostel.txt", hostel_txt, "text/plain")},
    )
    assert up_hostel.status_code == 200
    h_doc = up_hostel.json()["document"]
    assert h_doc["status"] == "review_ready"
    q_txt = " | ".join(q["question_text"] for q in h_doc["search_questions"]).lower()
    assert "curfew time" in q_txt or "warden cabin" in q_txt



def test_future_unseen_student_docs_isolation_no_wrong_fallback_and_zero_pii_enrich(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure unseen personal topics never leak unrelated records (e.g. Proctor) and support zero-PII header enrich."""
    from fastapi.testclient import TestClient
    from test_saptha_ai import FakeAIEngine, InMemoryRepo
    from app.config import Settings
    from app.main import create_app
    from app.models import UniversalDocumentAnalysis
    from app.services.ai_engine import AIResult
    from app.services.chat_service import clear_qa_cache

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    captured_previews: list[str] = []

    def _spy_classify(
        filename: str,
        title: str,
        text_preview: str,
        hint_category: str | None = None,
        description: str | None = None,
        compact: bool = False,
    ) -> AIResult:
        captured_previews.append(text_preview)
        return AIResult(
            data=UniversalDocumentAnalysis(
                detected_category="academic_performance",
                subject_and_purpose="Header-only enriched semester academic summary.",
                records=[],
                generated_search_questions=[
                    "What is my SGPA in Sem 3 Academic Summary?",
                    "Did I pass Sem 3 Academic Summary?",
                ],
            ),
            model_used="gemini-2.5-flash-lite",
            input_tokens=45,
            output_tokens=20,
            estimated_cost_usd=0.0,
            latency_ms=10,
        )

    ai.classify_and_structure_document = _spy_classify  # type: ignore[method-assign]
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "student": {"uid": "fb_stu_gen", "email": "stu@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm_gen", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)

    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer student"}
    assert (
        client.put(
            "/api/student/profile",
            headers=stu_h,
            json={"full_name": "Kiran", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
        ).status_code
        == 200
    )

    # 1. Publish Proctor Details + Timetable + Exam Seating first
    proctor_csv = (
        "SRN,Proctor Name,Proctor Phone,Office\n"
        "25SUUBECS0210,Prof. Suresh Hegde,+91 97413 89230,Block C 102\n"
    ).encode("utf-8")
    r_proc = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "CSE 04 proctor details"},
        files={"file": ("proctor.csv", proctor_csv, "text/csv")},
    )
    assert r_proc.status_code == 200
    proc_doc_id = r_proc.json()["document"]["id"]
    assert client.post(f"/api/admin/documents/{proc_doc_id}/publish", headers=admin_h).status_code == 200

    # Asking for unseen personal/campus topics when ONLY Proctor exists must NEVER leak Proctor and must spend 0 AI calls
    ai_calls_before = ai.calls
    for missing_q in ("Hey my result", "What is my SGPA?", "What is my library fine?", "Check my hostel dues"):
        resp = client.post("/api/student/ask", headers=stu_h, json={"question": missing_q})
        assert resp.status_code == 200
        data = resp.json()
        assert data["source_type"] == "unavailable"
        assert data["used_ai"] is False
        assert "Suresh Hegde" not in data["answer"]
        assert "proctor" not in data["answer"].lower()
    assert ai.calls == ai_calls_before

    # 2. Upload an unseen SRN-protected document ("3 Sem Performance") WITHOUT publishing yet (approved only)
    perf_csv = (
        "SRN,Name,25CS301,SGPA,Outcome\n"
        "25SUUBECS0210,Kiran,86,8.75,CLEAR\n"
        "25SUUBECS0999,Other,41,6.10,CLEAR\n"
    ).encode("utf-8")
    r_perf = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Sem 3 Academic Summary"},
        files={"file": ("sem3_summary.csv", perf_csv, "text/csv")},
    )
    assert r_perf.status_code == 200
    perf_doc = r_perf.json()["document"]
    perf_id = perf_doc["id"]

    # Zero-PII header-only auto-enrich must have run for the unseen unclassified SRN doc without sending SRN PII
    assert len(captured_previews) == 1
    assert "25SUUBECS0210" not in captured_previews[0]
    assert "25SUUBECS0999" not in captured_previews[0]
    assert "8.75" not in captured_previews[0]
    assert "6.10" not in captured_previews[0]
    assert "Kiran" not in captured_previews[0]
    assert "SGPA" in captured_previews[0]
    assert perf_doc["doc_category"] == "academic_performance"

    # Approve (Hold) MUST NOT publish live to students yet
    assert client.post(f"/api/admin/documents/{perf_id}/approve", headers=admin_h).status_code == 200
    r_unpub = client.post("/api/student/ask", headers=stu_h, json={"question": "Hey my result"})
    assert r_unpub.status_code == 200
    assert r_unpub.json()["source_type"] == "unavailable"
    assert "Suresh Hegde" not in r_unpub.json()["answer"]

    # 3. Publish live -> now student gets ONLY their SGPA/result record, while "Who is my proctor?" stays separate
    assert client.post(f"/api/admin/documents/{perf_id}/publish", headers=admin_h).status_code == 200

    r_res = client.post("/api/student/ask", headers=stu_h, json={"question": "Hey my result"})
    assert r_res.status_code == 200
    assert "8.75" in r_res.json()["answer"]
    assert "6.10" not in r_res.json()["answer"]
    assert "Suresh Hegde" not in r_res.json()["answer"]

    r_sgpa = client.post("/api/student/ask", headers=stu_h, json={"question": "What is my SGPA?"})
    assert r_sgpa.status_code == 200
    assert "8.75" in r_sgpa.json()["answer"]
    assert "Suresh Hegde" not in r_sgpa.json()["answer"]

    r_proctor = client.post("/api/student/ask", headers=stu_h, json={"question": "Who is my proctor?"})
    assert r_proctor.status_code == 200
    assert "Suresh Hegde" in r_proctor.json()["answer"]
    assert "8.75" not in r_proctor.json()["answer"]

    # Unrelated still-missing topic stays unavailable cleanly
    r_lib = client.post("/api/student/ask", headers=stu_h, json={"question": "What is my library fine?"})
    assert r_lib.status_code == 200
    assert r_lib.json()["source_type"] == "unavailable"
    assert "Suresh Hegde" not in r_lib.json()["answer"]
    assert "8.75" not in r_lib.json()["answer"]



def test_v070_wide_personal_sheet_all_columns_2stage_linked_search_and_scoped_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify v0.7.0: full >8 columns in personal records, 0-token key-value/rule answers, and trimmed Gemini prompts."""
    from fastapi.testclient import TestClient
    from test_saptha_ai import FakeAIEngine, InMemoryRepo
    from app.config import Settings
    from app.main import create_app
    from app.services.ai_engine import GeminiAIEngine
    from app.services.chat_service import clear_qa_cache

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "student": {"uid": "fb_stu_70", "email": "s70@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm_70", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)
    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer student"}

    assert (
        client.put(
            "/api/student/profile",
            headers=stu_h,
            json={"full_name": "Kiran", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
        ).status_code
        == 200
    )

    # 1. Wide 12-column marks sheet (more than old 8-column cutoff)
    wide_csv = (
        "SRN,Student Name,25CS301,25CS302,25CS303,25CS304,25CS305,25CS306,25CS307,Total,SGPA,Outcome\n"
        "25SUUBECS0210,Kiran,81,84,79,88,90,92,95,609,8.95,CLEAR\n"
    ).encode("utf-8")
    r_res = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Sem 3 Detailed Grade Sheet"},
        files={"file": ("grades.csv", wide_csv, "text/csv")},
    )
    assert r_res.status_code == 200
    res_doc_id = r_res.json()["document"]["id"]
    assert client.post(f"/api/admin/documents/{res_doc_id}/publish", headers=admin_h).status_code == 200

    # Asking about 10th/11th columns (25CS307, SGPA) must NOT truncate after column 8!
    ask_res = client.post("/api/student/ask", headers=stu_h, json={"question": "What is my SGPA and 25CS307 mark?"})
    assert ask_res.status_code == 200
    ans_txt = ask_res.json()["answer"]
    assert ask_res.json()["used_ai"] is False
    assert "95" in ans_txt
    assert "8.95" in ans_txt
    assert "81" in ans_txt
    assert "609" in ans_txt
    # Asked field emphasized before trailing subjects
    assert "**SGPA:** 8.95" in ans_txt or "**Sgpa:** 8.95" in ans_txt

    # 2. Notice with Key-Value table + bullet deadlines/rules (0-token factual lookup + trimmed Gemini explain)
    import io
    from docx import Document

    doc = Document()
    doc.add_heading("SNPSU Hostel Guidelines", level=1)
    doc.add_paragraph("Hostel Registration Deadline: 2026-12-24")
    doc.add_paragraph("- Caution Deposit of ₹5,000 is mandatory at check-in.")
    doc.add_paragraph("- Hostel main gate curfew timing is 9:30 PM on all working days.")
    kv = doc.add_table(rows=2, cols=2)
    kv.cell(0, 0).text = "Warden Contact"
    kv.cell(0, 1).text = "+91 9845011223"
    buf = io.BytesIO()
    doc.save(buf)

    r_hostel = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "auto", "title": "Hostel Rules Circular"},
        files={
            "file": (
                "hostel_rules.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert r_hostel.status_code == 200
    hostel_doc = r_hostel.json()["document"]
    h_rec_ids = {r["id"] for r in hostel_doc["universal_records"]}
    assert any(q.get("target_record_id") in h_rec_ids for q in hostel_doc["search_questions"])
    assert client.post(f"/api/admin/documents/{hostel_doc['id']}/publish", headers=admin_h).status_code == 200

    # Factual lookup answered directly via extracted rules/KV facts with 0 Gemini tokens
    ai_before = ai.calls
    q_dep = client.post("/api/student/ask", headers=stu_h, json={"question": "How much is the caution deposit?"})
    assert q_dep.status_code == 200
    assert q_dep.json()["used_ai"] is False
    assert "5,000" in q_dep.json()["answer"]

    q_warden = client.post("/api/student/ask", headers=stu_h, json={"question": "What is the warden contact?"})
    assert q_warden.status_code == 200
    assert q_warden.json()["used_ai"] is False
    assert "9845011223" in q_warden.json()["answer"]
    assert ai.calls == ai_before

    # 3. Verify real GeminiAIEngine prompt scoping strips irrelevant timetable & seating JSON
    captured_prompts: list[str] = []

    class _DummyResp:
        text = "Hostel curfew is 9:30 PM and caution deposit is ₹5,000."
        usage_metadata = None

    real_ai = GeminiAIEngine(settings)
    monkeypatch.setattr(
        real_ai,
        "_call_with_fallback",
        lambda primary, secondary, prompt, cfg: (captured_prompts.append(prompt) or _DummyResp(), "gemini-3.5-flash-lite", 15),
    )
    real_ai.answer_student_question(
        question="Explain hostel rules and curfew",
        student_profile={"full_name": "Kiran", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
        timetable_context={
            "ist_readable": "Friday, 11 Dec 2026, 08:30 PM IST",
            "today_day_name": "Friday",
            "has_timetable": True,
            "current_class": None,
            "next_class": None,
            "next_class_when": None,
            "today_classes": [{"subject": "Operating Systems"}],
            "tomorrow_classes": [],
        },
        seating_context={"has_seating": True, "today": [], "upcoming": [], "all_entries": [{"room": "B304"}]},
        universal_context={
            "records": [{"title": "Caution Deposit", "summary_text": "₹5,000 mandatory"}],
            "chunks": [{"text": "Curfew 9:30 PM"}],
            "search_hits": [],
        },
    )
    assert len(captured_prompts) == 1
    assert "timetable_summary" not in captured_prompts[0]
    assert "exam_seating_summary" not in captured_prompts[0]
    assert "Caution Deposit" in captured_prompts[0]


def test_v080_auto_rule_cards_timetable_gemini_fallback_and_typos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify v0.8.0 Gemini timetable fallback auto-generates paired Rule Cards, 0-token subject/faculty Q&A, typos, and open-ended synthesis routing."""
    import base64
    from fastapi.testclient import TestClient
    from test_saptha_ai import FakeAIEngine, InMemoryRepo

    from app.config import Settings
    from app.main import create_app
    from app.models import TimetableEntryExtracted, TimetableExtractionResult
    from app.services.ai_engine import AIResult
    from app.services.chat_service import clear_qa_cache

    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)

    class _PhotoTimetableAI(FakeAIEngine):
        def extract_timetable(self, parsed, branch_hint=None, semester_hint=None, section_hint=None):
            self.calls += 1
            return AIResult(
                data=TimetableExtractionResult(
                    document_branch_hint="CSE",
                    document_semester_hint=3,
                    document_section_hint="CSE04",
                    entries=[
                        TimetableEntryExtracted(
                            branch="CSE",
                            semester=3,
                            section="CSE04",
                            day_of_week=2,
                            subject_name="Artificial Intelligence (AI)",
                            subject_code="25BECSE307",
                            start_time="09:00",
                            end_time="10:00",
                            classroom="A603",
                            faculty="Rachana R",
                            confidence="high",
                            needs_review=False,
                        ),
                        TimetableEntryExtracted(
                            branch="CSE",
                            semester=3,
                            section="CSE04",
                            day_of_week=0,
                            subject_name="Computer Networks (CN)",
                            subject_code="25BECSE306",
                            start_time="10:00",
                            end_time="11:00",
                            classroom="A601",
                            faculty="Dr Asha PN",
                            confidence="high",
                            needs_review=False,
                        ),
                    ],
                ),
                model_used="gemini-2.5-flash",
                input_tokens=500,
                output_tokens=180,
                estimated_cost_usd=0.0004,
                latency_ms=310,
            )

    ai = _PhotoTimetableAI()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)
    tokens = {
        "stu": {"uid": "fb_stu", "email": "kiran@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_adm", "email": "bhimanna2006@gmail.com", "email_verified": True},
    }
    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", lambda tok, _s: tokens[tok])
    client = TestClient(app)
    admin_h = {"Authorization": "Bearer admin"}
    stu_h = {"Authorization": "Bearer stu"}

    assert client.put(
        "/api/student/profile",
        headers=stu_h,
        json={"full_name": "Kiran Kumar", "branch": "CSE", "semester": 3, "section": "CSE04", "srn": "25SUUBECS0210"},
    ).status_code == 200

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ZkAAAAASUVORK5CYII="
    )
    up = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "CSE 04 TIMETABLE"},
        files={"file": ("cse04.png", tiny_png, "image/png")},
    )
    assert up.status_code == 200
    doc_id = up.json()["document"]["id"]
    assert up.json()["document"]["status"] == "awaiting_cloud_ai"

    # Explicit Cloud Gemini fallback on image timetable MUST populate full subject/faculty/room Rule Cards (not just 4!)
    fb = client.post(f"/api/admin/documents/{doc_id}/gemini-fallback?confirm=true", headers=admin_h)
    assert fb.status_code == 200
    fb_doc = fb.json()["document"]
    assert len(fb_doc["search_questions"]) >= 8
    assert any((q.get("rule_spec") or {}).get("engine") == "auto_rule_card" for q in fb_doc["search_questions"])

    assert client.post(f"/api/admin/documents/{doc_id}/publish", headers=admin_h).status_code == 200
    ai_before = ai.calls

    # 1. Exact subject teacher / acronym / room lookups run at 0 AI tokens via Auto Rule Cards
    for q_text, expected in (
        ("Who teaches Artificial Intelligence?", "Rachana R"),
        ("Who teaches AI?", "Rachana R"),
        ("Which classroom is Artificial Intelligence in?", "A603"),
        ("When do I have Computer Networks?", "Dr Asha PN"),
    ):
        ans = client.post("/api/student/ask", headers=stu_h, json={"question": q_text})
        assert ans.status_code == 200
        body = ans.json()
        assert body["used_ai"] is False
        assert body["source_type"] == "university_records"
        assert expected in body["answer"]

    # 2. Student typo "tommor claess" normalizes cleanly and runs through live Timetable Clock Engine (0 AI)
    typo_res = client.post("/api/student/ask", headers=stu_h, json={"question": "tommor claess"})
    assert typo_res.status_code == 200
    assert typo_res.json()["used_ai"] is False
    assert typo_res.json()["source_type"] == "university_records"
    assert ai.calls == ai_before

    # 3. Open-ended explanation / study request still routes cleanly to Gemini ("hybrid")
    prep = client.post(
        "/api/student/ask",
        headers=stu_h,
        json={"question": "Summarize and explain how I should prepare for Artificial Intelligence lectures"},
    )
    assert prep.status_code == 200
    assert prep.json()["used_ai"] is True
    assert prep.json()["source_type"] == "hybrid"
