"""End-to-end automated tests for Saptha AI backend (auth, RBAC, parsing, schedules, AI fallback)."""

from __future__ import annotations

import io
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, canonicalize_branch, canonicalize_section
from app.main import create_app
from app.models import (
    ExamSeatingEntryExtracted,
    ExamSeatingExtractionResult,
    TimetableEntryExtracted,
    TimetableExtractionResult,
    UniversalDocumentAnalysis,
    UniversalRecordExtracted,
)
from app.services.ai_engine import AIResult, GeminiServiceError
from app.services.chat_service import clear_qa_cache
from app.services.file_parser import extract_xlsx_tables
from app.services.schedule_engine import compute_timetable_snapshot


class InMemoryStorage:
    """In-memory replacement for PostgresStorageService in unit tests."""

    def __init__(self) -> None:
        self._blobs: dict[str, bytes] = {}

    def save_bytes(self, document_id: str, data: bytes) -> None:
        self._blobs[document_id] = data

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        return self._blobs[document_id]

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
        self._blobs.pop(document_id, None)


class InMemoryRepo:
    """Full in-memory repository implementing PostgresRepository contract for fast testing."""

    def __init__(self, srn_regex: str) -> None:
        self.srn_regex = srn_regex
        self.storage = InMemoryStorage()
        self.users: dict[str, dict[str, Any]] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.versions: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.timetable_entries: list[dict[str, Any]] = []
        self.exam_seating_entries: list[dict[str, Any]] = []
        self.academic_calendar_entries: list[dict[str, Any]] = []
        self.universal_records: list[dict[str, Any]] = []
        self.student_records: list[dict[str, Any]] = []
        self.document_search_index: list[dict[str, Any]] = []
        self.document_chunks: list[dict[str, Any]] = []
        self.usage_logs: list[dict[str, Any]] = []
        self.audit_logs: list[dict[str, Any]] = []

    def find_duplicate_document_by_hash(self, sha256_hash: str) -> dict[str, Any] | None:
        for d in self.documents.values():
            if d["sha256_hash"] == sha256_hash and d["status"] in ("extraction_completed", "needs_review", "review_ready", "approved", "published"):
                return dict(d)
        return None

    def get_srn_regex(self, fallback: str) -> str:
        return self.srn_regex or fallback

    def update_srn_regex(self, pattern: str) -> None:
        self.srn_regex = pattern

    def upsert_user(self, firebase_uid: str, email: str, role: str) -> dict[str, Any]:
        for u in self.users.values():
            if u["firebase_uid"] == firebase_uid:
                u["email"] = email
                u["role"] = role
                return u
        uid = str(uuid.uuid4())
        user = {"id": uid, "firebase_uid": firebase_uid, "email": email, "role": role}
        self.users[uid] = user
        return user

    def get_student_profile(self, user_id: str) -> dict[str, Any] | None:
        return self.profiles.get(user_id)

    def save_student_profile(
        self,
        user_id: str,
        full_name: str,
        branch: str,
        semester: int,
        section: str,
        srn: str,
        admission_year: int | None,
    ) -> dict[str, Any]:
        for uid, p in self.profiles.items():
            if p["srn"] == srn and uid != user_id:
                raise ValueError("This SRN is already registered to another student account.")
        prof = {
            "id": self.profiles.get(user_id, {}).get("id") or str(uuid.uuid4()),
            "user_id": user_id,
            "full_name": full_name,
            "branch": branch,
            "semester": semester,
            "section": section,
            "srn": srn,
            "admission_year": admission_year,
            "updated_at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
        }
        self.profiles[user_id] = prof
        return prof

    def create_document_record(
        self,
        doc_category: str,
        title: str,
        original_filename: str,
        mime_type: str,
        file_size_bytes: int,
        sha256_hash: str,
        uploaded_by: str,
        file_bytes: bytes,
        file_format: str | None = None,
        processing_source: str = "cloud",
        description: str | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
    ) -> dict[str, Any]:
        doc_id = str(uuid.uuid4())
        ver_id = str(uuid.uuid4())
        now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        doc = {
            "id": doc_id,
            "doc_category": doc_category,
            "title": title,
            "description": description,
            "department": canonicalize_branch(department) if department else None,
            "semester": semester,
            "section": canonicalize_section(section, branch=department) if section else None,
            "academic_year": academic_year,
            "effective_date": None,
            "mismatch_warning": None,
            "structured_payload": {},
            "original_filename": original_filename,
            "mime_type": mime_type,
            "file_format": file_format,
            "summary_text": None,
            "classification_confidence": "high",
            "storage_provider": "memory",
            "storage_key": None,
            "processing_source": processing_source,
            "page_or_sheet_count": None,
            "extracted_chars": 0,
            "ocr_chars": 0,
            "ocr_confidence_avg": None,
            "unreadable_sections": [],
            "extracted_tables": [],
            "raw_extracted_text": "",
            "processing_duration_ms": 0,
            "file_size_bytes": file_size_bytes,
            "sha256_hash": sha256_hash,
            "status": "uploaded",
            "error_message": None,
            "uploaded_by": uploaded_by,
            "created_at": now,
            "updated_at": now,
            "version_id": ver_id,
        }
        self.documents[doc_id] = doc
        self.versions[ver_id] = {
            "id": ver_id,
            "document_id": doc_id,
            "version_number": 1,
            "is_active": False,
            "published_at": None,
        }
        self.storage.save_bytes(doc_id, file_bytes)
        return dict(doc)

    def set_document_status(self, doc_id: str, status: str, error_message: str | None = None) -> None:
        self.documents[doc_id]["status"] = status
        self.documents[doc_id]["error_message"] = error_message

    def update_document_classification(
        self,
        doc_id: str,
        doc_category: str,
        confidence: str = "high",
        summary_text: str | None = None,
    ) -> None:
        self.documents[doc_id]["doc_category"] = doc_category
        self.documents[doc_id]["classification_confidence"] = confidence
        if summary_text is not None:
            self.documents[doc_id]["summary_text"] = summary_text

    def _save_chunks(self, doc_id: str, version_id: str, chunks: list[dict[str, Any]] | None) -> int:
        self.document_chunks = [c for c in self.document_chunks if c["version_id"] != version_id]
        for idx, c in enumerate(chunks or []):
            if (c.get("chunk_text") or "").strip():
                self.document_chunks.append(
                    {
                        **c,
                        "id": str(uuid.uuid4()),
                        "document_id": doc_id,
                        "version_id": version_id,
                        "chunk_index": int(c.get("chunk_index", idx)),
                        "is_active": False,
                    }
                )
        return len([c for c in self.document_chunks if c["version_id"] == version_id])

    def _save_student_records(self, version_id: str, records: list[dict[str, Any]] | None) -> int:
        self.student_records = [r for r in self.student_records if r["version_id"] != version_id]
        for r in records or []:
            srn = (r.get("srn") or "").replace(" ", "").upper()
            if not srn:
                continue
            self.student_records.append({**r, "id": r.get("id") or str(uuid.uuid4()), "version_id": version_id, "srn": srn, "is_active": False})
        return len([r for r in self.student_records if r["version_id"] == version_id])

    def _save_search_questions(self, doc_id: str, version_id: str, doc_category: str, qs: list[dict[str, Any]] | None) -> int:
        self.document_search_index = [q for q in self.document_search_index if q["version_id"] != version_id]
        for q in qs or []:
            self.document_search_index.append({
                "rule_spec": {},
                **q,
                "id": q.get("id") or str(uuid.uuid4()),
                "document_id": doc_id,
                "version_id": version_id,
                "doc_category": q.get("doc_category") or doc_category,
                "is_active": False,
            })
        return len([q for q in self.document_search_index if q["version_id"] == version_id])

    def save_timetable_extraction(
        self,
        doc_id: str,
        version_id: str,
        model_used: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
        warnings: list[str],
        entries: list[dict[str, Any]],
        fallback_semester: int = 1,
        chunks: list[dict[str, Any]] | None = None,
        summary_text: str | None = None,
        search_questions: list[dict[str, Any]] | None = None,
        mismatch_warning: str | None = None,
        structured_payload: dict[str, Any] | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
        effective_date: str | None = None,
    ) -> dict[str, Any]:
        self.timetable_entries = [e for e in self.timetable_entries if e["version_id"] != version_id]
        seen = set()
        count = 0
        flagged = 0
        for e in entries:
            branch = canonicalize_branch(e.get("branch")) or "UNSPECIFIED"
            section = canonicalize_section(e.get("section"), branch=branch) or "CSE01"
            semester = int(e.get("semester") or fallback_semester)
            key = (branch, semester, section, e["day_of_week"], e["start_time"], e["end_time"], e["subject_name"].lower())
            if key in seen:
                continue
            seen.add(key)
            if e.get("needs_review"):
                flagged += 1
            self.timetable_entries.append(
                {
                    **e,
                    "id": str(uuid.uuid4()),
                    "version_id": version_id,
                    "branch": branch,
                    "semester": semester,
                    "section": section,
                    "is_active": False,
                }
            )
            count += 1
        c_cnt = self._save_chunks(doc_id, version_id, chunks)
        self.jobs[doc_id] = {
            "model_used": model_used,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost_usd,
            "flagged_count": flagged,
            "warnings": warnings,
        }
        if search_questions is not None:
            self._save_search_questions(doc_id, version_id, "timetable", search_questions)
        self.documents[doc_id].update({
            "status": "needs_review" if mismatch_warning else "review_ready",
            "mismatch_warning": mismatch_warning,
            "structured_payload": structured_payload or self.documents[doc_id].get("structured_payload") or {},
            "department": canonicalize_branch(department) if department else self.documents[doc_id].get("department"),
            "semester": semester or self.documents[doc_id].get("semester"),
            "section": canonicalize_section(section, branch=department) if section else self.documents[doc_id].get("section"),
            "academic_year": academic_year or self.documents[doc_id].get("academic_year"),
            "effective_date": effective_date or self.documents[doc_id].get("effective_date"),
        })
        self.documents[doc_id]["error_message"] = None
        if summary_text:
            self.documents[doc_id]["summary_text"] = summary_text
        return {"entry_count": count, "flagged_count": flagged, "chunk_count": c_cnt}

    def save_exam_seating_extraction(
        self,
        doc_id: str,
        version_id: str,
        model_used: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
        warnings: list[str],
        entries: list[dict[str, Any]],
        chunks: list[dict[str, Any]] | None = None,
        summary_text: str | None = None,
        search_questions: list[dict[str, Any]] | None = None,
        mismatch_warning: str | None = None,
        structured_payload: dict[str, Any] | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
        effective_date: str | None = None,
    ) -> dict[str, Any]:
        self.exam_seating_entries = [e for e in self.exam_seating_entries if e["version_id"] != version_id]
        count = 0
        flagged = 0
        for e in entries:
            if e.get("needs_review"):
                flagged += 1
            self.exam_seating_entries.append(
                {
                    **e,
                    "id": str(uuid.uuid4()),
                    "version_id": version_id,
                    "srn": e["srn"].replace(" ", "").upper(),
                    "is_active": False,
                }
            )
            count += 1
        c_cnt = self._save_chunks(doc_id, version_id, chunks)
        self.jobs[doc_id] = {
            "model_used": model_used,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost_usd,
            "flagged_count": flagged,
            "warnings": warnings,
        }
        if search_questions is not None:
            self._save_search_questions(doc_id, version_id, "exam_seating", search_questions)
        self.documents[doc_id].update({
            "status": "needs_review" if mismatch_warning else "review_ready",
            "mismatch_warning": mismatch_warning,
            "structured_payload": structured_payload or self.documents[doc_id].get("structured_payload") or {},
            "department": canonicalize_branch(department) if department else self.documents[doc_id].get("department"),
            "semester": semester or self.documents[doc_id].get("semester"),
            "section": canonicalize_section(section, branch=department) if section else self.documents[doc_id].get("section"),
            "academic_year": academic_year or self.documents[doc_id].get("academic_year"),
            "effective_date": effective_date or self.documents[doc_id].get("effective_date"),
        })
        self.documents[doc_id]["error_message"] = None
        if summary_text:
            self.documents[doc_id]["summary_text"] = summary_text
        return {"entry_count": count, "flagged_count": flagged, "chunk_count": c_cnt}

    def save_universal_extraction(
        self,
        doc_id: str,
        version_id: str,
        doc_category: str,
        classification_confidence: str,
        summary_text: str,
        model_used: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
        warnings: list[str],
        records: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        student_records: list[dict[str, Any]] | None = None,
        search_questions: list[dict[str, Any]] | None = None,
        mismatch_warning: str | None = None,
        structured_payload: dict[str, Any] | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
        effective_date: str | None = None,
    ) -> dict[str, Any]:
        self.universal_records = [r for r in self.universal_records if r["version_id"] != version_id]
        flagged = 0
        for r in records:
            if r.get("needs_review"):
                flagged += 1
            self.universal_records.append(
                {
                    **r,
                    "id": str(r.get("id") or uuid.uuid4()),
                    "version_id": version_id,
                    "doc_category": doc_category,
                    "is_active": False,
                }
            )
        sr_cnt = self._save_student_records(version_id, student_records)
        q_cnt = self._save_search_questions(doc_id, version_id, doc_category, search_questions)
        c_cnt = self._save_chunks(doc_id, version_id, chunks)
        self.jobs[doc_id] = {
            "model_used": model_used,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost_usd,
            "flagged_count": flagged,
            "warnings": warnings,
        }
        self.documents[doc_id].update(
            {
                "doc_category": doc_category,
                "classification_confidence": classification_confidence,
                "summary_text": summary_text,
                "status": "needs_review" if mismatch_warning else "review_ready",
                "mismatch_warning": mismatch_warning,
                "structured_payload": structured_payload or self.documents[doc_id].get("structured_payload") or {},
                "department": canonicalize_branch(department) if department else self.documents[doc_id].get("department"),
                "semester": semester or self.documents[doc_id].get("semester"),
                "section": canonicalize_section(section, branch=department) if section else self.documents[doc_id].get("section"),
                "academic_year": academic_year or self.documents[doc_id].get("academic_year"),
                "effective_date": effective_date or self.documents[doc_id].get("effective_date"),
                "error_message": None,
            }
        )
        return {"entry_count": len(records) + sr_cnt, "chunk_count": c_cnt, "flagged_count": flagged, "search_question_count": q_cnt}

    def save_local_ingest_extraction(
        self,
        doc_id: str,
        version_id: str,
        doc_category: str,
        classification_confidence: str,
        summary_text: str,
        processing_source: str,
        page_or_sheet_count: int,
        extracted_chars: int,
        ocr_chars: int,
        ocr_confidence_avg: float | None,
        unreadable_sections: list[dict[str, Any]],
        extracted_tables: list[dict[str, Any]],
        raw_extracted_text: str,
        processing_duration_ms: int,
        warnings: list[str],
        timetable_entries: list[dict[str, Any]],
        exam_seating_entries: list[dict[str, Any]],
        academic_calendar_entries: list[dict[str, Any]],
        universal_records: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        ocr_engine_used: str | None = None,
        student_records: list[dict[str, Any]] | None = None,
        search_questions: list[dict[str, Any]] | None = None,
        mismatch_warning: str | None = None,
        structured_payload: dict[str, Any] | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
        effective_date: str | None = None,
    ) -> dict[str, Any]:
        self.timetable_entries = [e for e in self.timetable_entries if e["version_id"] != version_id]
        self.exam_seating_entries = [e for e in self.exam_seating_entries if e["version_id"] != version_id]
        self.academic_calendar_entries = [e for e in self.academic_calendar_entries if e["version_id"] != version_id]
        self.universal_records = [r for r in self.universal_records if r["version_id"] != version_id]
        flagged = 0
        entry_count = 0
        if doc_category == "timetable" and timetable_entries:
            res = self.save_timetable_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=processing_source,
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=0.0,
                warnings=warnings,
                entries=timetable_entries,
                chunks=chunks,
                summary_text=summary_text,
            )
            entry_count = res["entry_count"]
            flagged = res["flagged_count"]
        elif doc_category == "exam_seating" and exam_seating_entries:
            res = self.save_exam_seating_extraction(
                doc_id=doc_id,
                version_id=version_id,
                model_used=processing_source,
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=0.0,
                warnings=warnings,
                entries=exam_seating_entries,
                chunks=chunks,
                summary_text=summary_text,
            )
            entry_count = res["entry_count"]
            flagged = res["flagged_count"]
        elif doc_category == "academic_calendar" and academic_calendar_entries:
            for e in academic_calendar_entries:
                if e.get("needs_review"):
                    flagged += 1
                self.academic_calendar_entries.append({**e, "id": str(uuid.uuid4()), "version_id": version_id, "is_active": False})
            entry_count = len(academic_calendar_entries)
        if doc_category not in ("timetable", "exam_seating") and universal_records:
            for r in universal_records:
                if r.get("needs_review"):
                    flagged += 1
                self.universal_records.append({**r, "id": str(r.get("id") or uuid.uuid4()), "version_id": version_id, "doc_category": doc_category, "is_active": False})
            entry_count += len(universal_records)

        sr_cnt = self._save_student_records(version_id, student_records)
        self._save_search_questions(doc_id, version_id, doc_category, search_questions)
        entry_count += sr_cnt
        c_cnt = self._save_chunks(doc_id, version_id, chunks)
        self.jobs[doc_id] = {
            "model_used": processing_source + (f" ({ocr_engine_used})" if ocr_engine_used else ""),
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "flagged_count": flagged,
            "warnings": warnings,
        }
        self.documents[doc_id].update({
            "doc_category": doc_category,
            "classification_confidence": classification_confidence,
            "summary_text": summary_text,
            "processing_source": processing_source,
            "page_or_sheet_count": page_or_sheet_count,
            "extracted_chars": extracted_chars,
            "ocr_chars": ocr_chars,
            "ocr_confidence_avg": ocr_confidence_avg,
            "unreadable_sections": unreadable_sections,
            "extracted_tables": extracted_tables,
            "raw_extracted_text": raw_extracted_text,
            "processing_duration_ms": processing_duration_ms,
            "status": "needs_review" if mismatch_warning else "review_ready",
            "mismatch_warning": mismatch_warning,
            "structured_payload": structured_payload or self.documents[doc_id].get("structured_payload") or {},
            "department": canonicalize_branch(department) if department else self.documents[doc_id].get("department"),
            "semester": semester or self.documents[doc_id].get("semester"),
            "section": canonicalize_section(section, branch=department) if section else self.documents[doc_id].get("section"),
            "academic_year": academic_year or self.documents[doc_id].get("academic_year"),
            "effective_date": effective_date or self.documents[doc_id].get("effective_date"),
            "error_message": None,
        })
        return {"entry_count": entry_count, "chunk_count": c_cnt, "flagged_count": flagged}

    def list_documents(self, doc_category: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        docs = list(self.documents.values())
        if doc_category:
            docs = [d for d in docs if d["doc_category"] == doc_category]
        out = []
        for d in docs[offset : offset + limit]:
            ver = self.versions[d["version_id"]]
            job = self.jobs.get(d["id"], {})
            out.append(
                {
                    **d,
                    "version_number": ver["version_number"],
                    "is_published": ver["is_active"],
                    "published_at": ver["published_at"],
                    "flagged_count": job.get("flagged_count"),
                    "model_used": job.get("model_used"),
                }
            )
        return out

    def get_document_detail(self, doc_id: str) -> dict[str, Any] | None:
        d = self.documents.get(doc_id)
        if not d:
            return None
        ver = self.versions[d["version_id"]]
        if d["doc_category"] == "timetable":
            entries = [e for e in self.timetable_entries if e["version_id"] == ver["id"]]
            cal_entries: list[dict[str, Any]] = []
            urecs = []
        elif d["doc_category"] == "exam_seating":
            entries = [e for e in self.exam_seating_entries if e["version_id"] == ver["id"]]
            cal_entries = []
            urecs = []
        elif d["doc_category"] == "academic_calendar":
            entries = []
            cal_entries = [e for e in self.academic_calendar_entries if e["version_id"] == ver["id"]]
            urecs = [r for r in self.universal_records if r["version_id"] == ver["id"]]
        else:
            entries = []
            cal_entries = []
            urecs = [r for r in self.universal_records if r["version_id"] == ver["id"]]
        chunks = [c for c in self.document_chunks if c["version_id"] == ver["id"]]
        s_recs = [r for r in self.student_records if r["version_id"] == ver["id"]]
        s_qs = [q for q in self.document_search_index if q["version_id"] == ver["id"]]
        return {
            **d,
            "version_number": ver["version_number"],
            "is_published": ver["is_active"],
            "published_at": ver["published_at"],
            "job": self.jobs.get(doc_id),
            "entries": entries,
            "academic_calendar_entries": cal_entries,
            "universal_records": urecs,
            "student_records": s_recs,
            "search_questions": s_qs,
            "chunks": chunks,
        }

    def replace_draft_entries(
        self,
        doc_id: str,
        doc_category: str,
        version_id: str,
        timetable_entries: list[dict[str, Any]] | None,
        exam_seating_entries: list[dict[str, Any]] | None,
        universal_records: list[dict[str, Any]] | None = None,
        new_doc_category: str | None = None,
        academic_calendar_entries: list[dict[str, Any]] | None = None,
        student_records: list[dict[str, Any]] | None = None,
        search_questions: list[dict[str, Any]] | None = None,
        description: str | None = None,
        department: str | None = None,
        semester: int | None = None,
        section: str | None = None,
        academic_year: str | None = None,
        effective_date: str | None = None,
    ) -> None:
        effective = new_doc_category or doc_category
        if new_doc_category:
            self.documents[doc_id]["doc_category"] = new_doc_category
        if effective == "timetable" and timetable_entries is not None:
            self.timetable_entries = [e for e in self.timetable_entries if e["version_id"] != version_id]
            for e in timetable_entries:
                canon_branch = canonicalize_branch(e["branch"])
                self.timetable_entries.append(
                    {
                        **e,
                        "id": e.get("id") or str(uuid.uuid4()),
                        "version_id": version_id,
                        "branch": canon_branch,
                        "section": canonicalize_section(e["section"], branch=canon_branch),
                        "is_active": False,
                    }
                )
        elif effective == "exam_seating" and exam_seating_entries is not None:
            self.exam_seating_entries = [e for e in self.exam_seating_entries if e["version_id"] != version_id]
            for e in exam_seating_entries:
                self.exam_seating_entries.append(
                    {
                        **e,
                        "id": e.get("id") or str(uuid.uuid4()),
                        "version_id": version_id,
                        "srn": e["srn"].replace(" ", "").upper(),
                        "is_active": False,
                    }
                )
        elif effective == "academic_calendar" and academic_calendar_entries is not None:
            self.academic_calendar_entries = [e for e in self.academic_calendar_entries if e["version_id"] != version_id]
            for e in academic_calendar_entries:
                self.academic_calendar_entries.append(
                    {**e, "id": e.get("id") or str(uuid.uuid4()), "version_id": version_id, "is_active": False}
                )
        elif universal_records is not None:
            self.universal_records = [r for r in self.universal_records if r["version_id"] != version_id]
            for r in universal_records:
                self.universal_records.append(
                    {**r, "id": r.get("id") or str(uuid.uuid4()), "version_id": version_id, "is_active": False}
                )
        if student_records is not None:
            self._save_student_records(version_id, student_records)
        if search_questions is not None:
            self._save_search_questions(doc_id, version_id, effective, search_questions)
        if description is not None:
            self.documents[doc_id]["description"] = description
        if department is not None:
            self.documents[doc_id]["department"] = canonicalize_branch(department)
        if semester is not None:
            self.documents[doc_id]["semester"] = semester
        if section is not None:
            self.documents[doc_id]["section"] = canonicalize_section(section, branch=department)
        if academic_year is not None:
            self.documents[doc_id]["academic_year"] = academic_year
        if effective_date is not None:
            self.documents[doc_id]["effective_date"] = effective_date
        self.documents[doc_id]["mismatch_warning"] = None

    def approve_document(self, doc_id: str, admin_user_id: str) -> dict[str, Any]:
        d = self.documents.get(doc_id)
        if not d:
            raise ValueError("Document not found.")
        d["status"] = "approved"
        d["mismatch_warning"] = None
        d["approved_at"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        return {"id": doc_id, "status": "approved", "approved_at": d["approved_at"]}

    def archive_document(self, doc_id: str) -> dict[str, Any]:
        d = self.documents.get(doc_id)
        if not d:
            raise ValueError("Document not found.")
        ver_id = d["version_id"]
        for lst in (
            self.timetable_entries,
            self.exam_seating_entries,
            self.academic_calendar_entries,
            self.universal_records,
            self.student_records,
            self.document_chunks,
            self.document_search_index,
        ):
            for item in lst:
                if item.get("version_id") == ver_id:
                    item["is_active"] = False
        self.versions[ver_id]["is_active"] = False
        d["status"] = "archived"
        d["archived_at"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        return {"id": doc_id, "status": "archived", "archived_at": d["archived_at"]}

    def publish_document(
        self,
        doc_id: str,
        admin_user_id: str,
        override_branch: str | None = None,
        override_semester: int | None = None,
        override_section: str | None = None,
        override_exam_name: str | None = None,
        replace_previous_exam: bool = True,
        override_category: str | None = None,
    ) -> dict[str, Any]:
        d = self.documents.get(doc_id)
        if not d:
            raise ValueError("Document not found.")
        ver_id = d["version_id"]
        doc_category = override_category or d["doc_category"]
        d["doc_category"] = doc_category
        if doc_category == "timetable":
            ver_rows = [e for e in self.timetable_entries if e["version_id"] == ver_id]
            if not ver_rows:
                raise ValueError("Cannot publish an empty timetable.")
            scopes = {(r["branch"], r["semester"], r["section"]) for r in ver_rows}
            for e in self.timetable_entries:
                if (e["branch"], e["semester"], e["section"]) in scopes and e["version_id"] != ver_id:
                    e["is_active"] = False
                elif e["version_id"] == ver_id:
                    e["is_active"] = True
                    e["needs_review"] = False
        elif doc_category == "exam_seating":
            ver_rows = [e for e in self.exam_seating_entries if e["version_id"] == ver_id]
            if not ver_rows:
                raise ValueError("Cannot publish an empty exam seating sheet.")
            if replace_previous_exam:
                for e in self.exam_seating_entries:
                    if e["version_id"] != ver_id:
                        e["is_active"] = False
                for other_id, other in self.documents.items():
                    if other["doc_category"] == "exam_seating" and other_id != doc_id and other["status"] == "published":
                        other["status"] = "archived"
                        self.versions[other["version_id"]]["is_active"] = False
            for e in self.exam_seating_entries:
                if e["version_id"] == ver_id:
                    e["is_active"] = True
                    e["needs_review"] = False
        else:
            for e in self.academic_calendar_entries:
                if e["version_id"] == ver_id:
                    e["is_active"] = True
            for r in self.universal_records:
                if r["version_id"] == ver_id:
                    r["is_active"] = True
        for c in self.document_chunks:
            if c["version_id"] == ver_id:
                c["is_active"] = True
        for r in self.student_records:
            if r["version_id"] == ver_id:
                r["is_active"] = True
        for q in self.document_search_index:
            if q["version_id"] == ver_id:
                q["is_active"] = True

        self.versions[ver_id]["is_active"] = True
        self.versions[ver_id]["published_at"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        d["status"] = "published"
        d["mismatch_warning"] = None
        return {"document_id": doc_id, "version_id": ver_id, "status": "published"}

    def delete_document(self, doc_id: str) -> bool:
        d = self.documents.pop(doc_id, None)
        if not d:
            return False
        ver_id = d["version_id"]
        self.timetable_entries = [e for e in self.timetable_entries if e["version_id"] != ver_id]
        self.exam_seating_entries = [e for e in self.exam_seating_entries if e["version_id"] != ver_id]
        self.academic_calendar_entries = [e for e in self.academic_calendar_entries if e["version_id"] != ver_id]
        self.universal_records = [r for r in self.universal_records if r["version_id"] != ver_id]
        self.student_records = [r for r in self.student_records if r["version_id"] != ver_id]
        self.document_search_index = [q for q in self.document_search_index if q["version_id"] != ver_id]
        self.document_chunks = [c for c in self.document_chunks if c["version_id"] != ver_id]
        self.storage.delete_bytes(doc_id, storage_key=d.get("storage_key"))
        return True

    def get_active_student_records_for_srn(self, srn: str) -> list[dict[str, Any]]:
        norm = srn.replace(" ", "").upper()
        out = []
        for r in self.student_records:
            if r.get("is_active") and r.get("srn") == norm:
                ver = self.versions.get(r["version_id"], {})
                doc_id = ver.get("document_id", "")
                doc = self.documents.get(doc_id, {})
                out.append({**r, "document_id": doc_id, "document_title": doc.get("title", "Student Record"), "doc_category": doc.get("doc_category", "unclassified"), "version_number": 1})
        return out

    def get_published_search_catalog(self) -> dict[str, Any]:
        titles = [d["title"] for d in self.documents.values() if d.get("status") == "published" and d.get("title")]
        cats = {d.get("doc_category") for d in self.documents.values() if d.get("status") == "published" and d.get("doc_category")}
        cues = [f"{q.get('question_text', '')} {q.get('keywords_text', '')}".strip() for q in self.document_search_index if q.get("is_active")]
        cat_buckets: dict[str, list[str]] = {}
        for d in self.documents.values():
            if d.get("status") == "published" and d.get("doc_category"):
                cat_buckets.setdefault(d["doc_category"], []).append(d.get("title", ""))
        for q in self.document_search_index:
            if q.get("is_active") and q.get("doc_category"):
                cat_buckets.setdefault(q["doc_category"], []).append(f"{q.get('question_text', '')} {q.get('keywords_text', '')}")
        category_docs = {c: " ".join(parts).lower() for c, parts in cat_buckets.items()}
        return {"titles": titles, "categories": cats, "question_cues": cues, "category_docs": category_docs}

    def search_universal_context(
        self,
        query: str,
        branch: str,
        semester: int,
        section: str,
        limit_records: int = 10,
        limit_chunks: int = 8,
        doc_category_hints: set[str] | None = None,
    ) -> dict[str, Any]:
        import re as _re
        stopwords = {
            "what", "when", "where", "who", "which", "how", "is", "are", "was", "were",
            "my", "our", "the", "for", "of", "in", "on", "to", "at", "by", "do", "does",
            "did", "can", "could", "would", "please", "tell", "show", "give", "me",
            "about", "with", "from", "any", "this", "that", "today", "tomorrow", "hey",
        }
        tokens = [
            t.lower()
            for t in _re.findall(r"[a-zA-Z0-9]+", query or "")
            if len(t) >= 2 and t.lower() not in stopwords
        ] or [t.lower() for t in _re.findall(r"[a-zA-Z0-9]+", query or "") if len(t) >= 2]
        matched_chunks = []
        sources: list[dict[str, Any]] = []
        search_hits = []
        for q in self.document_search_index:
            if not q.get("is_active"):
                continue
            q_low = (q.get("question_text", "") + " " + q.get("keywords_text", "")).lower()
            overlap = sum(1 for t in tokens if t in q_low)
            if overlap > 0:
                doc = self.documents.get(q["document_id"], {})
                search_hits.append({**q, "score": overlap, "document_title": doc.get("title", "Doc"), "version_number": 1})
        search_hits.sort(key=lambda x: x.get("score", 0), reverse=True)
        target_rec_ids = {str(h["target_record_id"]) for h in search_hits if h.get("target_record_id")}
        hit_doc_ids = {str(h["document_id"]) for h in search_hits if h.get("document_id")}
        for c in self.document_chunks:
            if not c.get("is_active"):
                continue
            if c.get("extraction_method") == "srn_locked_table":
                continue
            txt_low = (c["chunk_text"] + " " + (c.get("heading") or "")).lower()
            if any(t in txt_low for t in tokens) or c["document_id"] in hit_doc_ids:
                doc = self.documents.get(c["document_id"], {})
                loc = f"Page {c['source_page']}" if c.get("source_page") else (f"Slide {c['source_slide']}" if c.get("source_slide") else None)
                matched_chunks.append({"document_title": doc.get("title", "Doc"), "doc_category": doc.get("doc_category", "unclassified"), "source_location": loc, "text": c["chunk_text"]})
                sources.append({"document_id": c["document_id"], "title": doc.get("title", "Doc"), "doc_category": doc.get("doc_category", "unclassified"), "version_number": 1, "source_location": loc})
        cal_records = []
        for e in self.academic_calendar_entries:
            if e.get("is_active"):
                ver = self.versions.get(e["version_id"], {})
                doc_id = ver.get("document_id", "")
                doc = self.documents.get(doc_id, {})
                cal_records.append({
                    "record_type": "academic_calendar",
                    "title": e.get("event_title"),
                    "event_date": str(e.get("start_date") or ""),
                    "details": {"event_type": e.get("event_type"), "end_date": str(e.get("end_date") or "")},
                    "summary_text": e.get("details") or e.get("event_title"),
                    "source_row": e.get("source_row"),
                    "document_id": doc_id,
                    "document_title": doc.get("title", "Academic Calendar"),
                    "version_number": 1,
                })
        canon_b = canonicalize_branch(branch)
        canon_s = canonicalize_section(section, branch=canon_b)
        scored_univ: list[tuple[float, dict[str, Any]]] = []
        for r in self.universal_records:
            if not r.get("is_active"):
                continue
            if r.get("branch") and canonicalize_branch(r["branch"]) != canon_b:
                continue
            if r.get("section") and canonicalize_section(r["section"], branch=canon_b) != canon_s:
                continue
            ver = self.versions.get(r["version_id"], {})
            doc_id = ver.get("document_id", "")
            doc = self.documents.get(doc_id, {})
            rec_item = {**r, "document_id": doc_id, "document_title": doc.get("title", "Document"), "version_number": 1}
            blob = f"{r.get('title') or ''} {r.get('summary_text') or ''} {r.get('details') or ''}".lower()
            tok_score = sum(1.0 for t in tokens if t in blob)
            sc = (3.5 if str(r.get("id") or "") in target_rec_ids else 0.0) + (1.2 if doc_id in hit_doc_ids else 0.0) + tok_score
            scored_univ.append((sc, rec_item))
        scored_univ.sort(key=lambda x: x[0], reverse=True)
        matched_records = cal_records + [item for _, item in scored_univ]
        for mr in matched_records:
            did = mr.get("document_id", "")
            if did and not any(s["document_id"] == did for s in sources):
                sources.append({"document_id": did, "title": mr.get("document_title", "Document"), "doc_category": mr.get("doc_category", "unclassified"), "version_number": 1})
        return {"records": matched_records[:limit_records], "chunks": matched_chunks[:limit_chunks], "search_hits": search_hits, "sources": sources, "conflicts": []}

    def get_active_timetable_for_student(self, branch: str, semester: int, section: str) -> list[dict[str, Any]]:
        b = canonicalize_branch(branch)
        s = canonicalize_section(section, branch=b)
        out = []
        for e in self.timetable_entries:
            if e["is_active"] and e["branch"] == b and int(e["semester"]) == semester and e["section"] == s:
                doc_id = self.versions[e["version_id"]]["document_id"]
                doc = self.documents[doc_id]
                out.append({**e, "document_id": doc_id, "document_title": doc["title"], "version_number": 1})
        return out

    def get_active_exam_seating_for_srn(self, srn: str) -> list[dict[str, Any]]:
        norm = srn.replace(" ", "").upper()
        out = []
        for e in self.exam_seating_entries:
            if e["is_active"] and e["srn"] == norm:
                doc_id = self.versions[e["version_id"]]["document_id"]
                doc = self.documents[doc_id]
                out.append({**e, "document_id": doc_id, "document_title": doc["title"], "version_number": 1})
        return out

    def log_ai_usage(self, **kwargs: Any) -> None:
        self.usage_logs.append(kwargs)

    def log_admin_action(self, **kwargs: Any) -> None:
        self.audit_logs.append(kwargs)

    def get_usage_summary(self, usd_to_inr: float) -> dict[str, Any]:
        usd = sum(x["estimated_cost_usd"] for x in self.usage_logs)
        return {
            "totals": {
                "calls": len(self.usage_logs),
                "input_tokens": sum(x["input_tokens"] for x in self.usage_logs),
                "output_tokens": sum(x["output_tokens"] for x in self.usage_logs),
                "estimated_cost_usd": usd,
                "estimated_cost_inr": round(usd * usd_to_inr, 4),
            },
            "recent": self.usage_logs,
        }

    def list_audit_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        return self.audit_logs[:limit]


class FakeAIEngine:
    """Deterministic fake Gemini engine for fast offline test execution."""

    def __init__(self, fail_mode: bool = False) -> None:
        self.fail_mode = fail_mode
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    def extract_timetable(self, parsed: Any, branch_hint: str | None = None, semester_hint: int | None = None, section_hint: str | None = None) -> AIResult:
        self.calls += 1
        if self.fail_mode:
            raise GeminiServiceError("Simulated Gemini API outage")
        return AIResult(
            data=TimetableExtractionResult(
                entries=[
                    TimetableEntryExtracted(
                        branch=branch_hint or "CSE",
                        semester=semester_hint or 3,
                        section=section_hint or "CSE01",
                        day_of_week=0,
                        subject_name="Data Structures",
                        subject_code="BCS301",
                        start_time="10:00",
                        end_time="11:00",
                        classroom="Room 204",
                        faculty="Dr. Kavitha",
                        confidence="high",
                        needs_review=False,
                    )
                ]
            ),
            model_used="gemini-3.8-flash",
            input_tokens=420,
            output_tokens=120,
            estimated_cost_usd=0.0007,
            latency_ms=350,
        )

    def extract_exam_seating(self, parsed: Any, exam_name_hint: str | None = None) -> AIResult:
        if self.fail_mode:
            raise GeminiServiceError("Simulated Gemini API outage")
        return AIResult(
            data=ExamSeatingExtractionResult(
                entries=[
                    ExamSeatingEntryExtracted(
                        exam_name=exam_name_hint or "End Sem Dec 2026",
                        exam_date="2026-12-15",
                        start_time="09:30",
                        end_time="12:30",
                        srn="25SUUBECS0210",
                        student_name="Aarav Sharma",
                        subject_name="Data Structures",
                        room_number="LH-302",
                        seat_number="B-14",
                    )
                ]
            ),
            model_used="gemini-3.8-flash",
            input_tokens=300,
            output_tokens=90,
            estimated_cost_usd=0.0005,
            latency_ms=280,
        )

    def ocr_image_or_pdf(self, data: bytes, mime_type: str, filename: str) -> AIResult:
        self.calls += 1
        if self.fail_mode:
            raise GeminiServiceError("Simulated Gemini OCR outage")
        return AIResult(
            data=f"OCR Extracted Notice from {filename}: Holiday on 2026-12-25.",
            model_used="gemini-3.5-flash-lite",
            input_tokens=150,
            output_tokens=30,
            estimated_cost_usd=0.0001,
            latency_ms=200,
        )

    def classify_and_structure_document(
        self,
        filename: str,
        title: str,
        text_preview: str,
        hint_category: str | None = None,
        description: str | None = None,
        compact: bool = False,
    ) -> AIResult:
        if self.fail_mode:
            raise GeminiServiceError("Simulated Gemini classification outage")
        t_low = f"{title} {text_preview[:500]}".lower()
        cat = hint_category if hint_category and hint_category != "auto" and hint_category != "unclassified" else "university_notice"
        if "bus" in t_low or "route" in t_low:
            cat = "bus_schedule"
        elif "hostel" in t_low or "mess" in t_low:
            cat = "hostel_rules"
        elif "scholarship" in t_low:
            cat = "scholarship_policy"
        return AIResult(
            data=UniversalDocumentAnalysis(
                detected_category=cat,
                title_matches_content=True,
                mismatch_reason=None,
                subject_and_purpose=f"Structured summary of {title}",
                records=[
                    UniversalRecordExtracted(
                        record_type=cat,
                        title=title,
                        summary_text=text_preview[:180],
                    )
                ],
                generated_search_questions=[
                    f"What are the details in {title}?",
                    f"Show {cat.replace('_', ' ')} rules from {title}",
                ],
            ),
            model_used="gemini-3.5-flash-lite",
            input_tokens=200,
            output_tokens=60,
            estimated_cost_usd=0.0002,
            latency_ms=220,
        )

    def answer_student_question(
        self,
        question: str,
        student_profile: dict[str, Any],
        timetable_context: dict[str, Any],
        seating_context: dict[str, Any],
        universal_context: dict[str, Any] | None = None,
    ) -> AIResult:
        if self.fail_mode:
            raise GeminiServiceError("Simulated Gemini outage")
        return AIResult(
            data=f"Verified answer for {student_profile['full_name']}: You have Data Structures in Room 204.",
            model_used="gemini-3.5-flash-lite",
            input_tokens=200,
            output_tokens=40,
            estimated_cost_usd=0.00016,
            latency_ms=190,
        )


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CSE_3A"
    ws.append(["Day", "09:00-10:00", "10:00-11:00"])
    ws.append(["Monday", "Data Structures Lab(Room 204)", ""])
    ws.merge_cells("B2:C2")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def test_env(monkeypatch: pytest.MonkeyPatch):
    clear_qa_cache()
    settings = Settings(database_url="", gemini_api_key="test-key", admin_email_allowlist="bhimanna2006@gmail.com")
    repo = InMemoryRepo(srn_regex=settings.srn_regex)
    ai = FakeAIEngine()
    app = create_app(custom_repo=repo, custom_ai_engine=ai)

    tokens = {
        "student1": {"uid": "fb_student_1", "email": "aarav@gmail.com", "email_verified": True},
        "student2": {"uid": "fb_student_2", "email": "priya@gmail.com", "email_verified": True},
        "admin": {"uid": "fb_admin_1", "email": "bhimanna2006@gmail.com", "email_verified": True},
        "unverified_admin": {"uid": "fb_spoof", "email": "bhimanna2006@gmail.com", "email_verified": False},
    }

    def fake_verify(token: str, _settings: Settings) -> dict[str, Any]:
        if token not in tokens:
            raise ValueError("Invalid token")
        return tokens[token]

    monkeypatch.setattr("app.security.auth.verify_firebase_id_token", fake_verify)
    client = TestClient(app)
    return client, repo, ai


def test_unauthenticated_and_rbac_security(test_env):
    client, _repo, _ai = test_env
    # Missing token -> 401
    assert client.get("/api/auth/me").status_code == 401
    # Student trying admin login -> 403
    r = client.get("/api/auth/me?mode=admin", headers={"Authorization": "Bearer student1"})
    assert r.status_code == 403
    # Unverified email trying admin login -> 403
    r_unv = client.get("/api/auth/me?mode=admin", headers={"Authorization": "Bearer unverified_admin"})
    assert r_unv.status_code == 403
    # Student hitting admin upload/list endpoints -> 403
    assert client.get("/api/admin/documents", headers={"Authorization": "Bearer student1"}).status_code == 403
    assert client.get("/api/admin/usage", headers={"Authorization": "Bearer student1"}).status_code == 403


def test_forced_profile_setup_and_srn_validation(test_env):
    client, _repo, _ai = test_env
    headers = {"Authorization": "Bearer student1"}

    # Before profile setup, student cannot ask questions; catalog carries Option A sections_by_branch
    me = client.get("/api/auth/me?mode=student", headers=headers).json()
    assert me["user"]["profile_completed"] is False
    assert me["catalog"]["sections_by_branch"]["CSE"][0] == "CSE01"
    assert me["catalog"]["sections_by_branch"]["CSE"][24] == "CSE25"
    assert client.post("/api/student/ask", headers=headers, json={"question": "What is my next class?"}).status_code == 403

    # Invalid SRN rejected
    bad_srn = client.put(
        "/api/student/profile",
        headers=headers,
        json={"full_name": "Aarav Sharma", "branch": "CSE", "semester": 3, "section": "CSE01", "srn": "INVALID123"},
    )
    assert bad_srn.status_code == 422

    # Mismatched branch & section rejected (ECE student cannot pick CSE01; out-of-range CSE36 rejected)
    bad_sec = client.put(
        "/api/student/profile",
        headers=headers,
        json={"full_name": "Aarav Sharma", "branch": "ECE", "semester": 3, "section": "CSE01", "srn": "25SUUBECS0210"},
    )
    assert bad_sec.status_code == 422

    bad_range = client.put(
        "/api/student/profile",
        headers=headers,
        json={"full_name": "Aarav Sharma", "branch": "CSE", "semester": 3, "section": "CSE36", "srn": "25SUUBECS0210"},
    )
    assert bad_range.status_code == 422

    # Valid profile accepted (with space normalization + branch alias + section normalization)
    good = client.put(
        "/api/student/profile",
        headers=headers,
        json={"full_name": "Aarav Sharma", "branch": "AIML", "semester": 3, "section": "cseaiml01", "srn": "25suubecs0210"},
    )
    assert good.status_code == 200
    body = good.json()
    assert body["branch"] == "CSE (AI & ML)"
    assert body["section"] == "CSEAIML01"
    assert body["srn"] == "25SUUBECS0210"

    # Subsequent login sees completed profile
    me2 = client.get("/api/auth/me", headers=headers).json()
    assert me2["user"]["profile_completed"] is True


def test_admin_upload_review_publish_version_isolation_and_student_queries(test_env):
    client, repo, _ai = test_env
    admin_h = {"Authorization": "Bearer admin"}
    s1_h = {"Authorization": "Bearer student1"}
    s2_h = {"Authorization": "Bearer student2"}

    # Setup student1 (CSE Sem 3 CSE01) and student2 (CSE Sem 3 CSE02)
    client.put(
        "/api/student/profile",
        headers=s1_h,
        json={"full_name": "Aarav Sharma", "branch": "CSE", "semester": 3, "section": "CSE01", "srn": "25SUUBECS0210"},
    )
    client.put(
        "/api/student/profile",
        headers=s2_h,
        json={"full_name": "Priya Nair", "branch": "CSE", "semester": 3, "section": "CSE02", "srn": "24SUUBEADS142"},
    )

    # Reject spoofed/invalid file upload (.exe disguised as .pdf)
    bad_upload = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Fake File"},
        files={"file": ("evil.pdf", b"MZ\x90\x00notapdf", "application/pdf")},
    )
    assert bad_upload.status_code == 400

    # Reject corrupted PDF
    corrupt_pdf = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Corrupt PDF"},
        files={"file": ("broken.pdf", b"%PDF-1.4 broken binary content", "application/pdf")},
    )
    assert corrupt_pdf.status_code == 422

    # Verify Excel merged cell propagation locally
    xlsx_bytes = _make_xlsx_bytes()
    xlsx_text = extract_xlsx_tables(xlsx_bytes)
    assert xlsx_text.count("Data Structures Lab") == 2  # merged across B2:C2

    # Upload valid timetable XLSX
    up = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "CSE Sem 3 CSE01 Odd 2026", "branch_hint": "CSE", "semester_hint": "3", "section_hint": "CSE01"},
        files={"file": ("tt_cse_01.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert up.status_code == 200
    doc_id = up.json()["document"]["id"]
    assert up.json()["document"]["status"] == "review_ready"

    # Before publishing, student1 must NOT see unpublished draft!
    ask_before = client.post("/api/student/ask", headers=s1_h, json={"question": "What is my next class?"}).json()
    assert ask_before["source_type"] == "unavailable"

    # Admin publishes
    pub = client.post(f"/api/admin/documents/{doc_id}/publish", headers=admin_h)
    assert pub.status_code == 200
    assert pub.json()["document"]["status"] == "published"

    # Student1 sees Data Structures; Student2 (Sec B) does NOT!
    ask_s1 = client.post("/api/student/ask", headers=s1_h, json={"question": "What is my next class?"}).json()
    assert ask_s1["used_ai"] is False
    assert "Data Structures" in ask_s1["answer"]
    assert "Room 204" in ask_s1["answer"]

    ask_s2 = client.post("/api/student/ask", headers=s2_h, json={"question": "What is my next class?"}).json()
    assert ask_s2["source_type"] == "unavailable"

    # Upload & publish Exam Seating CSV
    csv_bytes = b"SRN,Name,Room,Seat\n25SUUBECS0210,Aarav Sharma,LH-302,B-14\n"
    up_exam = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "exam_seating", "title": "End Sem Dec 2026 Seating"},
        files={"file": ("seating.csv", csv_bytes, "text/csv")},
    )
    assert up_exam.status_code == 200
    exam_doc_id = up_exam.json()["document"]["id"]
    client.post(f"/api/admin/documents/{exam_doc_id}/publish", headers=admin_h)

    # Student1 finds seat; Student2 is told unavailable
    seat_s1 = client.post("/api/student/ask", headers=s1_h, json={"question": "Where is my exam seat?"}).json()
    assert "LH-302" in seat_s1["answer"]
    assert "B-14" in seat_s1["answer"]

    seat_s2 = client.post("/api/student/ask", headers=s2_h, json={"question": "Where is my exam seat?"}).json()
    assert seat_s2["source_type"] == "unavailable"

    # Natural language question uses Gemini fallback path
    nl = client.post("/api/student/ask", headers=s1_h, json={"question": "Who teaches my Data Structures lecture?"}).json()
    assert nl["used_ai"] is True
    assert "Room 204" in nl["answer"]


def test_timetable_ist_time_math_and_gemini_failure_graceful(test_env):
    client, _repo, ai = test_env
    admin_h = {"Authorization": "Bearer admin"}

    # Verify IST schedule math during class, after college day, and on Sunday
    entries = [
        {"day_of_week": 0, "start_time": "10:00", "end_time": "11:00", "subject_name": "Data Structures", "classroom": "Room 204", "document_id": "d1", "document_title": "TT", "version_number": 1},
        {"day_of_week": 0, "start_time": "11:15", "end_time": "12:15", "subject_name": "OS", "classroom": "Room 205", "document_id": "d1", "document_title": "TT", "version_number": 1},
    ]
    ist = ZoneInfo("Asia/Kolkata")
    during = compute_timetable_snapshot(entries, now_override=datetime(2026, 12, 7, 10, 20, tzinfo=ist))
    assert during["current_class"]["subject_name"] == "Data Structures"
    assert during["current_class"]["minutes_remaining"] == 40
    assert during["next_class"]["subject_name"] == "OS"

    after = compute_timetable_snapshot(entries, now_override=datetime(2026, 12, 7, 18, 0, tzinfo=ist))
    assert after["current_class"] is None
    assert after["next_class"]["subject_name"] == "Data Structures"
    assert "Monday" in after["next_class_when"]

    # 1. Default upload of scanned/blank PDF NEVER silently invokes Gemini -> awaiting_cloud_ai with 0 calls
    ai.fail_mode = True
    from pypdf import PdfWriter
    pdf_buf = io.BytesIO()
    pw = PdfWriter()
    pw.add_blank_page(width=200, height=200)
    pw.write(pdf_buf)
    res_pending = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Outage Test"},
        files={"file": ("tt.pdf", pdf_buf.getvalue(), "application/pdf")},
    )
    assert res_pending.status_code == 200
    assert res_pending.json()["document"]["status"] == "awaiting_cloud_ai"
    assert ai.calls == 0

    # 2. Explicit Gemini fallback triggers Gemini call; outage returns clean 502 and marks failed
    res = client.post(
        f"/api/admin/documents/{res_pending.json()['document']['id']}/gemini-fallback?confirm=true",
        headers=admin_h,
    )
    assert res.status_code == 502
    assert ai.calls == 1
    docs = client.get("/api/admin/documents", headers=admin_h).json()["documents"]
    assert any(d["title"] == "Outage Test" and d["status"] == "failed" for d in docs)


def test_timetable_and_exam_version_replacement_does_not_mix_old_and_new(test_env):
    client, repo, _ai = test_env
    admin_h = {"Authorization": "Bearer admin"}
    s1_h = {"Authorization": "Bearer student1"}

    client.put(
        "/api/student/profile",
        headers=s1_h,
        json={"full_name": "Aarav Sharma", "branch": "CSE", "semester": 3, "section": "CSE01", "srn": "25SUUBECS0210"},
    )

    # Publish Timetable v1
    up1 = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Timetable v1", "branch_hint": "CSE", "semester_hint": "3", "section_hint": "CSE01"},
        files={"file": ("v1.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    doc1_id = up1.json()["document"]["id"]
    client.post(f"/api/admin/documents/{doc1_id}/publish", headers=admin_h)

    # Upload Timetable v2 (distinct bytes to test version update) and edit subject to "Operating Systems" in Room 310
    up2 = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "timetable", "title": "Timetable v2", "branch_hint": "CSE", "semester_hint": "3", "section_hint": "CSE01", "allow_duplicate": "true"},
        files={"file": ("v2.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    doc2_id = up2.json()["document"]["id"]
    client.put(
        f"/api/admin/documents/{doc2_id}/review",
        headers=admin_h,
        json={
            "timetable_entries": [
                {
                    "branch": "CSE",
                    "semester": 3,
                    "section": "CSE01",
                    "day_of_week": 0,
                    "subject_name": "Operating Systems",
                    "start_time": "10:00",
                    "end_time": "11:00",
                    "classroom": "Room 310",
                    "needs_review": False,
                }
            ]
        },
    )
    client.post(f"/api/admin/documents/{doc2_id}/publish", headers=admin_h)

    # Only Operating Systems in Room 310 must be active; old Data Structures v1 must be deactivated!
    active_tt = repo.get_active_timetable_for_student("CSE", 3, "CSE01")
    assert len(active_tt) == 1
    assert active_tt[0]["subject_name"] == "Operating Systems"
    assert active_tt[0]["classroom"] == "Room 310"

    # Exam seating v1 -> v2 replacement archives v1
    csv1 = b"SRN,Room,Seat\n25SUUBECS0210,OLD-101,A-01\n"
    ex1 = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "exam_seating", "title": "Midterm Old"},
        files={"file": ("ex1.csv", csv1, "text/csv")},
    ).json()["document"]["id"]
    client.post(f"/api/admin/documents/{ex1}/publish", headers=admin_h)

    ex2 = client.post(
        "/api/admin/documents/upload",
        headers=admin_h,
        data={"doc_category": "exam_seating", "title": "Endsem New", "allow_duplicate": "true"},
        files={"file": ("ex2.csv", csv1, "text/csv")},
    ).json()["document"]["id"]
    client.put(
        f"/api/admin/documents/{ex2}/review",
        headers=admin_h,
        json={
            "exam_seating_entries": [
                {
                    "exam_name": "End Sem",
                    "exam_date": "2026-12-20",
                    "srn": "25SUUBECS0210",
                    "room_number": "NEW-505",
                    "seat_number": "C-09",
                    "needs_review": False,
                }
            ]
        },
    )
    client.post(f"/api/admin/documents/{ex2}/publish", headers=admin_h)

    active_seating = repo.get_active_exam_seating_for_srn("25SUUBECS0210")
    assert len(active_seating) == 1
    assert active_seating[0]["room_number"] == "NEW-505"

