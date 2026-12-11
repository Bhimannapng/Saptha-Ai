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
