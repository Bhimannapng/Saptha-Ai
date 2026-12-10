"""PostgreSQL schema, connection pooling, and repository operations."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from typing import Any, Iterator

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import (
    BRANCH_OPTIONS,
    SECTION_OPTIONS,
    SECTIONS_BY_BRANCH,
    SEMESTER_OPTIONS,
    canonicalize_branch,
    canonicalize_section,
)
from app.services.ai_engine import normalize_hhmm
from app.services.storage import StorageService


SCHEMA_DDL: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id UUID PRIMARY KEY,
        firebase_uid TEXT UNIQUE NOT NULL,
        email TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('student', 'admin')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_login_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS student_profiles (
        id UUID PRIMARY KEY,
        user_id UUID UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        full_name TEXT NOT NULL,
        branch TEXT NOT NULL,
        semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
        section TEXT NOT NULL,
        srn TEXT UNIQUE NOT NULL,
        admission_year INTEGER,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_student_profiles_branch_sem_sec
    ON student_profiles (branch, semester, section);
    """,
    """
    CREATE TABLE IF NOT EXISTS uploaded_documents (
        id UUID PRIMARY KEY,
        doc_category TEXT NOT NULL CHECK (doc_category IN ('timetable', 'exam_seating')),
        title TEXT NOT NULL,
        original_filename TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        file_size_bytes INTEGER NOT NULL,
        sha256_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('uploaded', 'processing', 'review_ready', 'published', 'failed', 'archived')),
        error_message TEXT,
        uploaded_by UUID NOT NULL REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_uploaded_documents_cat_created
    ON uploaded_documents (doc_category, created_at DESC);
    """,
    """
    CREATE TABLE IF NOT EXISTS document_files (
        document_id UUID PRIMARY KEY REFERENCES uploaded_documents(id) ON DELETE CASCADE,
        content BYTEA NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS document_versions (
        id UUID PRIMARY KEY,
        document_id UUID NOT NULL REFERENCES uploaded_documents(id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL DEFAULT 1,
        scope_summary TEXT,
        is_active BOOLEAN NOT NULL DEFAULT FALSE,
        published_by UUID REFERENCES users(id),
        published_at TIMESTAMPTZ
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS document_processing_jobs (
        id UUID PRIMARY KEY,
        document_id UUID NOT NULL REFERENCES uploaded_documents(id) ON DELETE CASCADE,
        model_used TEXT,
        status TEXT NOT NULL,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        flagged_count INTEGER NOT NULL DEFAULT 0,
        warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
        error_message TEXT,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS timetable_entries (
        id UUID PRIMARY KEY,
        version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        academic_term TEXT,
        branch TEXT NOT NULL,
        semester INTEGER NOT NULL DEFAULT 1,
        section TEXT NOT NULL,
        day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
        subject_name TEXT NOT NULL,
        subject_code TEXT,
        start_time TIME NOT NULL,
        end_time TIME NOT NULL,
        classroom TEXT,
        faculty TEXT,
        confidence TEXT NOT NULL DEFAULT 'high',
        needs_review BOOLEAN NOT NULL DEFAULT FALSE,
        review_note TEXT,
        is_active BOOLEAN NOT NULL DEFAULT FALSE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_timetable_active_lookup
    ON timetable_entries (is_active, branch, semester, section, day_of_week, start_time);
    """,
    """
    CREATE TABLE IF NOT EXISTS exam_seating_entries (
        id UUID PRIMARY KEY,
        version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        exam_name TEXT,
        exam_date DATE,
        start_time TIME,
        end_time TIME,
        srn TEXT NOT NULL,
        student_name TEXT,
        subject_name TEXT,
        subject_code TEXT,
        room_number TEXT,
        seat_number TEXT,
        block_or_floor TEXT,
        confidence TEXT NOT NULL DEFAULT 'high',
        needs_review BOOLEAN NOT NULL DEFAULT FALSE,
        review_note TEXT,
        is_active BOOLEAN NOT NULL DEFAULT FALSE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_exam_seating_active_srn
    ON exam_seating_entries (is_active, srn, exam_date);
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_usage_logs (
        id UUID PRIMARY KEY,
        user_id UUID REFERENCES users(id) ON DELETE SET NULL,
        feature TEXT NOT NULL,
        model TEXT NOT NULL,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS admin_audit_logs (
        id UUID PRIMARY KEY,
        admin_uid TEXT NOT NULL,
        admin_email TEXT NOT NULL,
        action TEXT NOT NULL,
        target_id TEXT,
        details JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS system_config (
        key TEXT PRIMARY KEY,
        value JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
]


def _serialize_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Convert UUID/date/time/datetime values into JSON-friendly Python primitives."""
    if row is None:
        return None
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, uuid.UUID):
            out[k] = str(v)
        elif isinstance(v, time):
            out[k] = v.strftime("%H:%M")
        elif isinstance(v, date) and not isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


class PostgresStorageService(StorageService):
    """Stores private uploaded document binaries inside PostgreSQL BYTEA."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def save_bytes(self, document_id: str, data: bytes) -> None:
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO document_files (document_id, content)
                VALUES (%s, %s)
                ON CONFLICT (document_id) DO UPDATE SET content = EXCLUDED.content
                """,
                (document_id, data),
            )
            conn.commit()

    def get_bytes(self, document_id: str) -> bytes:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT content FROM document_files WHERE document_id = %s",
                (document_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError(f"Stored file bytes missing for document {document_id}")
            return bytes(row["content"])

    def delete_bytes(self, document_id: str) -> None:
        with self._db.connection() as conn:
            conn.execute("DELETE FROM document_files WHERE document_id = %s", (document_id,))
            conn.commit()


class DatabaseManager:
    """Manages PostgreSQL connection pool and schema migrations."""

    def __init__(self, database_url: str, default_srn_regex: str) -> None:
        self._database_url = database_url
        self._default_srn_regex = default_srn_regex
        self._pool: ConnectionPool | None = None

    def open(self) -> None:
        """Open connection pool and ensure schema & default system config exist."""
        if not self._database_url:
            raise RuntimeError("DATABASE_URL is not configured.")
        self._pool = ConnectionPool(
            conninfo=self._database_url,
            min_size=0,
            max_size=5,
            max_idle=240.0,
            max_lifetime=1800.0,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": 15},
        )
        self.init_schema()

    def close(self) -> None:
        """Close the PostgreSQL connection pool."""
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    @contextmanager
    def connection(self) -> Iterator[Any]:
        """Yield a pooled database connection."""
        if self._pool is None:
            raise RuntimeError("Database pool is not initialized.")
        with self._pool.connection() as conn:
            yield conn

    def ping(self) -> bool:
        """Verify database connectivity."""
        with self.connection() as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

    def init_schema(self) -> None:
        """Create tables, indexes, and default configurable system_config."""
        with self.connection() as conn:
            for ddl in SCHEMA_DDL:
                conn.execute(ddl)
            defaults = {
                "srn_regex": {"pattern": self._default_srn_regex},
                "academic_catalog": {
                    "branches": BRANCH_OPTIONS,
                    "semesters": SEMESTER_OPTIONS,
                    "sections": SECTION_OPTIONS,
                    "sections_by_branch": SECTIONS_BY_BRANCH,
                },
            }
            for key, val in defaults.items():
                if key == "academic_catalog":
                    conn.execute(
                        """
                        INSERT INTO system_config (key, value, updated_at)
                        VALUES (%s, %s::jsonb, NOW())
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                        """,
                        (key, json.dumps(val)),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO system_config (key, value)
                        VALUES (%s, %s::jsonb)
                        ON CONFLICT (key) DO NOTHING
                        """,
                        (key, json.dumps(val)),
                    )
            conn.commit()


class PostgresRepository:
    """Data access layer for users, profiles, documents, schedules, and logs."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self.storage = PostgresStorageService(db)

    def get_srn_regex(self, fallback: str) -> str:
        """Return configurable SRN regex from system_config."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT value FROM system_config WHERE key = 'srn_regex'"
            ).fetchone()
            if row and isinstance(row["value"], dict) and row["value"].get("pattern"):
                return str(row["value"]["pattern"])
            return fallback

    def update_srn_regex(self, pattern: str) -> None:
        """Persist updated SRN validation pattern."""
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO system_config (key, value, updated_at)
                VALUES ('srn_regex', %s::jsonb, NOW())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                """,
                (json.dumps({"pattern": pattern}),),
            )
            conn.commit()

    def upsert_user(self, firebase_uid: str, email: str, role: str) -> dict[str, Any]:
        """Insert or update authenticated user keyed permanently by firebase_uid."""
        with self._db.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO users (id, firebase_uid, email, role, created_at, last_login_at)
                VALUES (%s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (firebase_uid) DO UPDATE
                SET email = EXCLUDED.email, role = EXCLUDED.role, last_login_at = NOW()
                RETURNING id, firebase_uid, email, role, created_at, last_login_at
                """,
                (str(uuid.uuid4()), firebase_uid, email, role),
            ).fetchone()
            conn.commit()
            return _serialize_row(row)  # type: ignore[return-value]

    def get_student_profile(self, user_id: str) -> dict[str, Any] | None:
        """Fetch student profile for a user UUID."""
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, full_name, branch, semester, section, srn, admission_year, updated_at
                FROM student_profiles
                WHERE user_id = %s
                """,
                (user_id,),
            ).fetchone()
            return _serialize_row(row)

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
        """Create or update a student profile; rejects duplicate SRN owned by another user."""
        with self._db.connection() as conn:
            conflict = conn.execute(
                "SELECT user_id FROM student_profiles WHERE srn = %s AND user_id <> %s",
                (srn, user_id),
            ).fetchone()
            if conflict:
                raise ValueError("This SRN is already registered to another student account.")
            row = conn.execute(
                """
                INSERT INTO student_profiles (
                    id, user_id, full_name, branch, semester, section, srn, admission_year, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (user_id) DO UPDATE
                SET full_name = EXCLUDED.full_name,
                    branch = EXCLUDED.branch,
                    semester = EXCLUDED.semester,
                    section = EXCLUDED.section,
                    srn = EXCLUDED.srn,
                    admission_year = EXCLUDED.admission_year,
                    updated_at = NOW()
                RETURNING id, user_id, full_name, branch, semester, section, srn, admission_year, updated_at
                """,
                (str(uuid.uuid4()), user_id, full_name, branch, semester, section, srn, admission_year),
            ).fetchone()
            conn.commit()
            return _serialize_row(row)  # type: ignore[return-value]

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
    ) -> dict[str, Any]:
        """Create document metadata, initial version row, and store binary file safely."""
        doc_id = str(uuid.uuid4())
        ver_id = str(uuid.uuid4())
        with self._db.connection() as conn:
            doc_row = conn.execute(
                """
                INSERT INTO uploaded_documents (
                    id, doc_category, title, original_filename, mime_type,
                    file_size_bytes, sha256_hash, status, uploaded_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'uploaded', %s)
                RETURNING id, doc_category, title, original_filename, mime_type,
                          file_size_bytes, sha256_hash, status, error_message, created_at, updated_at
                """,
                (doc_id, doc_category, title, original_filename, mime_type, file_size_bytes, sha256_hash, uploaded_by),
            ).fetchone()
            conn.execute(
                "INSERT INTO document_files (document_id, content) VALUES (%s, %s)",
                (doc_id, file_bytes),
            )
            conn.execute(
                "INSERT INTO document_versions (id, document_id, version_number, is_active) VALUES (%s, %s, 1, FALSE)",
                (ver_id, doc_id),
            )
            conn.commit()
            result = _serialize_row(doc_row) or {}
            result["version_id"] = ver_id
            return result

    def set_document_status(self, doc_id: str, status: str, error_message: str | None = None) -> None:
        """Update document processing status and optional error detail."""
        with self._db.connection() as conn:
            conn.execute(
                """
                UPDATE uploaded_documents
                SET status = %s, error_message = %s, updated_at = NOW()
                WHERE id = %s
                """,
                (status, error_message, doc_id),
            )
            conn.commit()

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
    ) -> dict[str, Any]:
        """Store deduplicated draft timetable rows and processing job telemetry."""
        seen: set[tuple[Any, ...]] = set()
        deduped: list[dict[str, Any]] = []
        flagged = 0
        for e in entries:
            branch = canonicalize_branch(e.get("branch")) or "UNSPECIFIED"
            section = canonicalize_section(e.get("section"), branch=branch) or canonicalize_section("01", branch=branch) or "CSE01"
            semester = int(e.get("semester") or fallback_semester)
            day = int(e["day_of_week"])
            start = e["start_time"]
            end = e["end_time"]
            subj = (e.get("subject_name") or "").strip()
            key = (branch, semester, section, day, start, end, subj.lower())
            if not subj or key in seen:
                continue
            seen.add(key)
            if e.get("needs_review"):
                flagged += 1
            deduped.append({**e, "branch": branch, "semester": semester, "section": section, "subject_name": subj})

        with self._db.connection() as conn:
            conn.execute("DELETE FROM timetable_entries WHERE version_id = %s", (version_id,))
            for e in deduped:
                conn.execute(
                    """
                    INSERT INTO timetable_entries (
                        id, version_id, academic_term, branch, semester, section, day_of_week,
                        subject_name, subject_code, start_time, end_time, classroom, faculty,
                        confidence, needs_review, review_note, is_active
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::time, %s::time, %s, %s, %s, %s, %s, FALSE)
                    """,
                    (
                        str(uuid.uuid4()),
                        version_id,
                        e.get("academic_term"),
                        e["branch"],
                        e["semester"],
                        e["section"],
                        e["day_of_week"],
                        e["subject_name"],
                        e.get("subject_code"),
                        e["start_time"],
                        e["end_time"],
                        e.get("classroom"),
                        e.get("faculty"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    ),
                )
            conn.execute(
                """
                INSERT INTO document_processing_jobs (
                    id, document_id, model_used, status, input_tokens, output_tokens,
                    estimated_cost_usd, flagged_count, warnings, completed_at
                )
                VALUES (%s, %s, %s, 'completed', %s, %s, %s, %s, %s::jsonb, NOW())
                """,
                (
                    str(uuid.uuid4()),
                    doc_id,
                    model_used,
                    input_tokens,
                    output_tokens,
                    estimated_cost_usd,
                    flagged,
                    json.dumps(warnings),
                ),
            )
            conn.execute(
                "UPDATE uploaded_documents SET status = 'review_ready', error_message = NULL, updated_at = NOW() WHERE id = %s",
                (doc_id,),
            )
            conn.commit()
        return {"entry_count": len(deduped), "flagged_count": flagged}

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
    ) -> dict[str, Any]:
        """Store deduplicated draft exam seating rows and processing telemetry."""
        seen: set[tuple[Any, ...]] = set()
        deduped: list[dict[str, Any]] = []
        flagged = 0
        for e in entries:
            srn = (e.get("srn") or "").replace(" ", "").upper()
            exam_date_val = e.get("exam_date") or None
            start = e.get("start_time") or None
            subj = (e.get("subject_name") or "").strip() or None
            key = (srn, exam_date_val, start, (subj or "").lower())
            if not srn or key in seen:
                continue
            seen.add(key)
            if e.get("needs_review"):
                flagged += 1
            deduped.append({**e, "srn": srn, "exam_date": exam_date_val, "start_time": start, "subject_name": subj})

        with self._db.connection() as conn:
            conn.execute("DELETE FROM exam_seating_entries WHERE version_id = %s", (version_id,))
            for e in deduped:
                conn.execute(
                    """
                    INSERT INTO exam_seating_entries (
                        id, version_id, exam_name, exam_date, start_time, end_time,
                        srn, student_name, subject_name, subject_code, room_number,
                        seat_number, block_or_floor, confidence, needs_review, review_note, is_active
                    )
                    VALUES (%s, %s, %s, %s::date, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                    """,
                    (
                        str(uuid.uuid4()),
                        version_id,
                        e.get("exam_name"),
                        e.get("exam_date"),
                        e.get("start_time"),
                        e.get("end_time"),
                        e["srn"],
                        e.get("student_name"),
                        e.get("subject_name"),
                        e.get("subject_code"),
                        e.get("room_number"),
                        e.get("seat_number"),
                        e.get("block_or_floor"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    ),
                )
            conn.execute(
                """
                INSERT INTO document_processing_jobs (
                    id, document_id, model_used, status, input_tokens, output_tokens,
                    estimated_cost_usd, flagged_count, warnings, completed_at
                )
                VALUES (%s, %s, %s, 'completed', %s, %s, %s, %s, %s::jsonb, NOW())
                """,
                (
                    str(uuid.uuid4()),
                    doc_id,
                    model_used,
                    input_tokens,
                    output_tokens,
                    estimated_cost_usd,
                    flagged,
                    json.dumps(warnings),
                ),
            )
            conn.execute(
                "UPDATE uploaded_documents SET status = 'review_ready', error_message = NULL, updated_at = NOW() WHERE id = %s",
                (doc_id,),
            )
            conn.commit()
        return {"entry_count": len(deduped), "flagged_count": flagged}

    def list_documents(self, doc_category: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        """List uploaded documents with latest version & job summary (no binary bytes fetched)."""
        with self._db.connection() as conn:
            where = "WHERE d.doc_category = %s" if doc_category else ""
            params: list[Any] = [doc_category] if doc_category else []
            params.extend([limit, offset])
            rows = conn.execute(
                f"""
                SELECT d.id, d.doc_category, d.title, d.original_filename, d.mime_type,
                       d.file_size_bytes, d.status, d.error_message, d.created_at, d.updated_at,
                       v.id AS version_id, v.version_number, v.is_active AS is_published, v.published_at,
                       (SELECT flagged_count FROM document_processing_jobs j
                        WHERE j.document_id = d.id ORDER BY j.started_at DESC LIMIT 1) AS flagged_count,
                       (SELECT model_used FROM document_processing_jobs j
                        WHERE j.document_id = d.id ORDER BY j.started_at DESC LIMIT 1) AS model_used
                FROM uploaded_documents d
                LEFT JOIN document_versions v ON v.document_id = d.id
                {where}
                ORDER BY d.created_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            ).fetchall()
            return [_serialize_row(r) for r in rows]  # type: ignore[misc]

    def get_document_detail(self, doc_id: str) -> dict[str, Any] | None:
        """Fetch document metadata, latest job warnings, and draft/published rows."""
        with self._db.connection() as conn:
            doc = conn.execute(
                """
                SELECT d.id, d.doc_category, d.title, d.original_filename, d.mime_type,
                       d.file_size_bytes, d.status, d.error_message, d.created_at, d.updated_at,
                       v.id AS version_id, v.version_number, v.is_active AS is_published, v.published_at
                FROM uploaded_documents d
                LEFT JOIN document_versions v ON v.document_id = d.id
                WHERE d.id = %s
                LIMIT 1
                """,
                (doc_id,),
            ).fetchone()
            if not doc:
                return None
            job = conn.execute(
                """
                SELECT model_used, input_tokens, output_tokens, estimated_cost_usd, flagged_count, warnings, completed_at
                FROM document_processing_jobs
                WHERE document_id = %s ORDER BY started_at DESC LIMIT 1
                """,
                (doc_id,),
            ).fetchone()
            ver_id = doc["version_id"]
            entries: list[dict[str, Any]] = []
            if doc["doc_category"] == "timetable":
                rows = conn.execute(
                    """
                    SELECT * FROM timetable_entries WHERE version_id = %s
                    ORDER BY branch, semester, section, day_of_week, start_time
                    """,
                    (ver_id,),
                ).fetchall()
                entries = [_serialize_row(r) for r in rows]  # type: ignore[misc]
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM exam_seating_entries WHERE version_id = %s
                    ORDER BY exam_date NULLS LAST, room_number, seat_number, srn
                    """,
                    (ver_id,),
                ).fetchall()
                entries = [_serialize_row(r) for r in rows]  # type: ignore[misc]
            result = _serialize_row(doc) or {}
            result["job"] = _serialize_row(job)
            result["entries"] = entries
            return result

    def replace_draft_entries(
        self,
        doc_id: str,
        doc_category: str,
        version_id: str,
        timetable_entries: list[dict[str, Any]] | None,
        exam_seating_entries: list[dict[str, Any]] | None,
    ) -> None:
        """Save admin edits on extracted rows before publishing."""
        with self._db.connection() as conn:
            if doc_category == "timetable" and timetable_entries is not None:
                conn.execute("DELETE FROM timetable_entries WHERE version_id = %s", (version_id,))
                for e in timetable_entries:
                    canon_branch = canonicalize_branch(e["branch"])
                    conn.execute(
                        """
                        INSERT INTO timetable_entries (
                            id, version_id, academic_term, branch, semester, section, day_of_week,
                            subject_name, subject_code, start_time, end_time, classroom, faculty,
                            confidence, needs_review, review_note, is_active
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::time, %s::time, %s, %s, 'high', %s, %s, FALSE)
                        """,
                        (
                            e.get("id") or str(uuid.uuid4()),
                            version_id,
                            e.get("academic_term"),
                            canon_branch,
                            int(e.get("semester") or 1),
                            canonicalize_section(e["section"], branch=canon_branch),
                            int(e["day_of_week"]),
                            e["subject_name"].strip(),
                            e.get("subject_code"),
                            normalize_hhmm(e["start_time"]) or e["start_time"],
                            normalize_hhmm(e["end_time"]) or e["end_time"],
                            e.get("classroom"),
                            e.get("faculty"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        ),
                    )
            elif doc_category == "exam_seating" and exam_seating_entries is not None:
                conn.execute("DELETE FROM exam_seating_entries WHERE version_id = %s", (version_id,))
                for e in exam_seating_entries:
                    conn.execute(
                        """
                        INSERT INTO exam_seating_entries (
                            id, version_id, exam_name, exam_date, start_time, end_time,
                            srn, student_name, subject_name, subject_code, room_number,
                            seat_number, block_or_floor, confidence, needs_review, review_note, is_active
                        )
                        VALUES (%s, %s, %s, %s::date, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, 'high', %s, %s, FALSE)
                        """,
                        (
                            e.get("id") or str(uuid.uuid4()),
                            version_id,
                            e.get("exam_name"),
                            e.get("exam_date"),
                            normalize_hhmm(e.get("start_time")),
                            normalize_hhmm(e.get("end_time")),
                            e["srn"].replace(" ", "").upper(),
                            e.get("student_name"),
                            e.get("subject_name"),
                            e.get("subject_code"),
                            e.get("room_number"),
                            e.get("seat_number"),
                            e.get("block_or_floor"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        ),
                    )
            conn.execute(
                "UPDATE uploaded_documents SET status = 'review_ready', updated_at = NOW() WHERE id = %s",
                (doc_id,),
            )
            conn.commit()

    def publish_document(
        self,
        doc_id: str,
        admin_user_id: str,
        override_branch: str | None = None,
        override_semester: int | None = None,
        override_section: str | None = None,
        override_exam_name: str | None = None,
        replace_previous_exam: bool = True,
    ) -> dict[str, Any]:
        """Atomically publish extracted rows and archive superseded active rows."""
        with self._db.connection() as conn:
            doc = conn.execute(
                """
                SELECT d.id, d.doc_category, v.id AS version_id
                FROM uploaded_documents d
                JOIN document_versions v ON v.document_id = d.id
                WHERE d.id = %s
                """,
                (doc_id,),
            ).fetchone()
            if not doc:
                raise ValueError("Document not found.")
            ver_id = doc["version_id"]

            if doc["doc_category"] == "timetable":
                if override_branch or override_semester or override_section:
                    conn.execute(
                        """
                        UPDATE timetable_entries
                        SET branch = COALESCE(%s, branch),
                            semester = COALESCE(%s, semester),
                            section = COALESCE(%s, section)
                        WHERE version_id = %s
                        """,
                        (
                            canonicalize_branch(override_branch) if override_branch else None,
                            override_semester,
                            canonicalize_section(override_section, branch=override_branch) if override_section else None,
                            ver_id,
                        ),
                    )
                scopes = conn.execute(
                    "SELECT DISTINCT branch, semester, section FROM timetable_entries WHERE version_id = %s",
                    (ver_id,),
                ).fetchall()
                if not scopes:
                    raise ValueError("Cannot publish an empty timetable. Add at least one entry first.")
                for s in scopes:
                    conn.execute(
                        """
                        UPDATE timetable_entries
                        SET is_active = FALSE
                        WHERE is_active = TRUE AND branch = %s AND semester = %s AND section = %s AND version_id <> %s
                        """,
                        (s["branch"], s["semester"], s["section"], ver_id),
                    )
                conn.execute(
                    "UPDATE timetable_entries SET is_active = TRUE, needs_review = FALSE WHERE version_id = %s",
                    (ver_id,),
                )
            else:
                if override_exam_name:
                    conn.execute(
                        "UPDATE exam_seating_entries SET exam_name = %s WHERE version_id = %s",
                        (override_exam_name, ver_id),
                    )
                count_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM exam_seating_entries WHERE version_id = %s",
                    (ver_id,),
                ).fetchone()
                if not count_row or count_row["cnt"] == 0:
                    raise ValueError("Cannot publish an empty exam seating sheet.")
                if replace_previous_exam:
                    conn.execute(
                        "UPDATE exam_seating_entries SET is_active = FALSE WHERE is_active = TRUE AND version_id <> %s",
                        (ver_id,),
                    )
                    conn.execute(
                        """
                        UPDATE document_versions v
                        SET is_active = FALSE
                        FROM uploaded_documents d
                        WHERE v.document_id = d.id AND d.doc_category = 'exam_seating' AND v.id <> %s
                        """,
                        (ver_id,),
                    )
                    conn.execute(
                        """
                        UPDATE uploaded_documents
                        SET status = 'archived', updated_at = NOW()
                        WHERE doc_category = 'exam_seating' AND status = 'published' AND id <> %s
                        """,
                        (doc_id,),
                    )
                conn.execute(
                    "UPDATE exam_seating_entries SET is_active = TRUE, needs_review = FALSE WHERE version_id = %s",
                    (ver_id,),
                )

            conn.execute(
                """
                UPDATE document_versions
                SET is_active = TRUE, published_by = %s, published_at = NOW()
                WHERE id = %s
                """,
                (admin_user_id, ver_id),
            )
            conn.execute(
                "UPDATE uploaded_documents SET status = 'published', updated_at = NOW() WHERE id = %s",
                (doc_id,),
            )
            conn.commit()
            return {"document_id": doc_id, "version_id": str(ver_id), "status": "published"}

    def delete_document(self, doc_id: str) -> bool:
        """Delete document, stored file bytes, versions, and extracted rows cleanly."""
        with self._db.connection() as conn:
            cur = conn.execute("DELETE FROM uploaded_documents WHERE id = %s", (doc_id,))
            conn.commit()
            return cur.rowcount > 0

    def get_active_timetable_for_student(self, branch: str, semester: int, section: str) -> list[dict[str, Any]]:
        """Return only active published timetable rows for a student's branch, semester, and section."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT t.*, d.id AS document_id, d.title AS document_title, d.doc_category, v.version_number
                FROM timetable_entries t
                JOIN document_versions v ON v.id = t.version_id
                JOIN uploaded_documents d ON d.id = v.document_id
                WHERE t.is_active = TRUE
                  AND t.branch = %s
                  AND t.semester = %s
                  AND t.section = %s
                ORDER BY t.day_of_week ASC, t.start_time ASC
                """,
                (canonicalize_branch(branch), semester, canonicalize_section(section, branch=branch)),
            ).fetchall()
            return [_serialize_row(r) for r in rows]  # type: ignore[misc]

    def get_active_exam_seating_for_srn(self, srn: str) -> list[dict[str, Any]]:
        """Return only active published exam seating records matching the student's exact SRN."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT e.*, d.id AS document_id, d.title AS document_title, d.doc_category, v.version_number
                FROM exam_seating_entries e
                JOIN document_versions v ON v.id = e.version_id
                JOIN uploaded_documents d ON d.id = v.document_id
                WHERE e.is_active = TRUE AND e.srn = %s
                ORDER BY e.exam_date ASC NULLS LAST, e.start_time ASC NULLS LAST
                """,
                (srn.replace(" ", "").upper(),),
            ).fetchall()
            return [_serialize_row(r) for r in rows]  # type: ignore[misc]

    def log_ai_usage(
        self,
        user_id: str | None,
        feature: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
        latency_ms: int,
    ) -> None:
        """Record Gemini token usage and estimated cost."""
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    id, user_id, feature, model, input_tokens, output_tokens, estimated_cost_usd, latency_ms
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), user_id, feature, model, input_tokens, output_tokens, estimated_cost_usd, latency_ms),
            )
            conn.commit()

    def log_admin_action(
        self,
        admin_uid: str,
        admin_email: str,
        action: str,
        target_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Record administrative action into audit log."""
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO admin_audit_logs (id, admin_uid, admin_email, action, target_id, details)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                """,
                (str(uuid.uuid4()), admin_uid, admin_email, action, target_id, json.dumps(details or {})),
            )
            conn.commit()

    def get_usage_summary(self, usd_to_inr: float) -> dict[str, Any]:
        """Aggregate Gemini token counts and estimated costs."""
        with self._db.connection() as conn:
            totals = conn.execute(
                """
                SELECT COUNT(*) AS calls,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
                FROM ai_usage_logs
                """
            ).fetchone()
            recent = conn.execute(
                """
                SELECT feature, model, input_tokens, output_tokens, estimated_cost_usd, latency_ms, created_at
                FROM ai_usage_logs ORDER BY created_at DESC LIMIT 20
                """
            ).fetchall()
            t = _serialize_row(totals) or {}
            usd = float(t.get("estimated_cost_usd", 0.0))
            t["estimated_cost_inr"] = round(usd * usd_to_inr, 4)
            return {"totals": t, "recent": [_serialize_row(r) for r in recent]}

    def list_audit_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        """Fetch recent admin audit log events."""
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM admin_audit_logs ORDER BY created_at DESC LIMIT %s",
                (limit,),
            ).fetchall()
            return [_serialize_row(r) for r in rows]  # type: ignore[misc]
