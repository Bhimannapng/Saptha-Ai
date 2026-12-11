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
    UNIVERSAL_DOC_CATEGORIES,
    canonicalize_branch,
    canonicalize_section,
)
from app.services.ai_engine import normalize_hhmm
from app.services.storage import (
    HybridStorageService,
    S3ObjectStorageService,
    StorageService,
)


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
        doc_category TEXT NOT NULL,
        title TEXT NOT NULL,
        original_filename TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        file_size_bytes INTEGER NOT NULL,
        sha256_hash TEXT NOT NULL,
        status TEXT NOT NULL,
        error_message TEXT,
        uploaded_by UUID NOT NULL REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    ALTER TABLE uploaded_documents DROP CONSTRAINT IF EXISTS uploaded_documents_doc_category_check;
    """,
    """
    ALTER TABLE uploaded_documents DROP CONSTRAINT IF EXISTS uploaded_documents_status_check;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS file_format TEXT;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS summary_text TEXT;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS classification_confidence TEXT DEFAULT 'high';
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS storage_provider TEXT DEFAULT 'postgres_bytea';
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS storage_key TEXT;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS processing_source TEXT DEFAULT 'cloud';
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS page_or_sheet_count INTEGER DEFAULT 0;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS extracted_chars INTEGER DEFAULT 0;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS ocr_chars INTEGER DEFAULT 0;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS ocr_confidence_avg DOUBLE PRECISION;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS unreadable_sections JSONB NOT NULL DEFAULT '[]'::jsonb;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS extracted_tables JSONB NOT NULL DEFAULT '[]'::jsonb;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS raw_extracted_text TEXT;
    """,
    """
    ALTER TABLE uploaded_documents ADD COLUMN IF NOT EXISTS processing_duration_ms INTEGER DEFAULT 0;
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_uploaded_documents_sha256 ON uploaded_documents (sha256_hash);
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
    ALTER TABLE timetable_entries ADD COLUMN IF NOT EXISTS source_sheet TEXT;
    """,
    """
    ALTER TABLE timetable_entries ADD COLUMN IF NOT EXISTS source_row INTEGER;
    """,
    """
    ALTER TABLE timetable_entries ADD COLUMN IF NOT EXISTS source_cell TEXT;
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
    ALTER TABLE exam_seating_entries ADD COLUMN IF NOT EXISTS source_sheet TEXT;
    """,
    """
    ALTER TABLE exam_seating_entries ADD COLUMN IF NOT EXISTS source_row INTEGER;
    """,
    """
    ALTER TABLE exam_seating_entries ADD COLUMN IF NOT EXISTS source_cell TEXT;
    """,
    """
    CREATE TABLE IF NOT EXISTS document_chunks (
        id UUID PRIMARY KEY,
        document_id UUID NOT NULL REFERENCES uploaded_documents(id) ON DELETE CASCADE,
        version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        heading TEXT,
        source_sheet TEXT,
        source_page INTEGER,
        source_slide INTEGER,
        source_row INTEGER,
        source_cell TEXT,
        chunk_text TEXT NOT NULL,
        search_vector TSVECTOR GENERATED ALWAYS AS (
            to_tsvector('english', coalesce(heading, '') || ' ' || chunk_text)
        ) STORED,
        is_active BOOLEAN NOT NULL DEFAULT FALSE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_document_chunks_fts ON document_chunks USING GIN (search_vector);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_document_chunks_version ON document_chunks (version_id, chunk_index);
    """,
    """
    ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS extraction_method TEXT DEFAULT 'text';
    """,
    """
    ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS ocr_confidence DOUBLE PRECISION;
    """,
    """
    CREATE TABLE IF NOT EXISTS academic_calendar_entries (
        id UUID PRIMARY KEY,
        version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        event_title TEXT NOT NULL,
        event_type TEXT NOT NULL DEFAULT 'academic',
        start_date DATE,
        end_date DATE,
        branch TEXT,
        semester INTEGER,
        details TEXT,
        source_sheet TEXT,
        source_page INTEGER,
        source_row INTEGER,
        source_cell TEXT,
        confidence TEXT NOT NULL DEFAULT 'high',
        needs_review BOOLEAN NOT NULL DEFAULT FALSE,
        review_note TEXT,
        is_active BOOLEAN NOT NULL DEFAULT FALSE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_academic_calendar_active
    ON academic_calendar_entries (is_active, start_date, branch, semester);
    """,
    """
    CREATE TABLE IF NOT EXISTS university_records (
        id UUID PRIMARY KEY,
        version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        doc_category TEXT NOT NULL,
        record_type TEXT NOT NULL,
        title TEXT NOT NULL,
        branch TEXT,
        semester INTEGER,
        section TEXT,
        event_date TEXT,
        details JSONB NOT NULL DEFAULT '{}'::jsonb,
        summary_text TEXT NOT NULL,
        source_sheet TEXT,
        source_page INTEGER,
        source_slide INTEGER,
        source_row INTEGER,
        source_cell TEXT,
        confidence TEXT NOT NULL DEFAULT 'high',
        needs_review BOOLEAN NOT NULL DEFAULT FALSE,
        review_note TEXT,
        is_active BOOLEAN NOT NULL DEFAULT FALSE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_university_records_active_cat
    ON university_records (is_active, doc_category, branch, semester);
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

    def save_bytes(
        self,
        document_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        filename: str | None = None,
    ) -> str | None:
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
        return None

    def get_bytes(self, document_id: str, storage_key: str | None = None) -> bytes:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT content FROM document_files WHERE document_id = %s",
                (document_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError(f"Stored file bytes missing for document {document_id}")
            return bytes(row["content"])

    def delete_bytes(self, document_id: str, storage_key: str | None = None) -> None:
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
                    "doc_categories": UNIVERSAL_DOC_CATEGORIES,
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
    """Data access layer for users, profiles, documents, schedules, object storage links, and logs."""

    def __init__(
        self,
        db: DatabaseManager,
        s3_storage: S3ObjectStorageService | None = None,
    ) -> None:
        self._db = db
        self.storage = HybridStorageService(
            primary_s3=s3_storage,
            fallback_pg=PostgresStorageService(db),
        )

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

    def find_duplicate_document_by_hash(self, sha256_hash: str) -> dict[str, Any] | None:
        """Find an existing non-failed document with matching SHA-256 hash to prevent duplicate AI processing."""
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT d.id, d.doc_category, d.title, d.original_filename, d.status, d.created_at,
                       v.id AS version_id, v.version_number, v.is_active AS is_published
                FROM uploaded_documents d
                LEFT JOIN document_versions v ON v.document_id = d.id
                WHERE d.sha256_hash = %s AND d.status IN ('review_ready', 'published')
                ORDER BY d.created_at DESC
                LIMIT 1
                """,
                (sha256_hash,),
            ).fetchone()
            return _serialize_row(row)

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
    ) -> dict[str, Any]:
        """Create document metadata, initial version row, and store original binary via provider-independent StorageService."""
        doc_id = str(uuid.uuid4())
        ver_id = str(uuid.uuid4())
        storage_provider = getattr(self.storage, "active_provider_name", "postgres_bytea")
        storage_key: str | None = None
        if storage_provider == "neon_s3":
            storage_key = self.storage.save_bytes(
                doc_id,
                file_bytes,
                content_type=mime_type,
                filename=original_filename,
            )

        with self._db.connection() as conn:
            doc_row = conn.execute(
                """
                INSERT INTO uploaded_documents (
                    id, doc_category, title, original_filename, mime_type, file_format,
                    file_size_bytes, sha256_hash, storage_provider, storage_key,
                    processing_source, status, uploaded_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'uploaded', %s)
                RETURNING id, doc_category, title, original_filename, mime_type, file_format,
                          storage_provider, storage_key, processing_source,
                          file_size_bytes, sha256_hash, status, error_message, created_at, updated_at
                """,
                (
                    doc_id,
                    doc_category,
                    title,
                    original_filename,
                    mime_type,
                    file_format,
                    file_size_bytes,
                    sha256_hash,
                    "neon_s3" if storage_key else "postgres_bytea",
                    storage_key,
                    processing_source,
                    uploaded_by,
                ),
            ).fetchone()
            if not storage_key:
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

    def update_document_classification(
        self,
        doc_id: str,
        doc_category: str,
        confidence: str = "high",
        summary_text: str | None = None,
    ) -> None:
        """Persist auto-detected category and purpose summary."""
        with self._db.connection() as conn:
            conn.execute(
                """
                UPDATE uploaded_documents
                SET doc_category = %s,
                    classification_confidence = %s,
                    summary_text = COALESCE(%s, summary_text),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (doc_category, confidence, summary_text, doc_id),
            )
            conn.commit()

    def _insert_chunks_in_tx(
        self,
        conn: Any,
        doc_id: str,
        version_id: str,
        chunks: list[dict[str, Any]],
        is_active: bool = False,
    ) -> int:
        """Batch-insert extracted document chunks into document_chunks inside an open transaction."""
        conn.execute("DELETE FROM document_chunks WHERE version_id = %s", (version_id,))
        if not chunks:
            return 0
        params = [
            (
                str(uuid.uuid4()),
                doc_id,
                version_id,
                int(c.get("chunk_index", idx)),
                c.get("heading"),
                c.get("source_sheet"),
                c.get("source_page"),
                c.get("source_slide"),
                c.get("source_row"),
                c.get("source_cell"),
                c.get("extraction_method") or "text",
                c.get("ocr_confidence"),
                c["chunk_text"],
                is_active,
            )
            for idx, c in enumerate(chunks)
            if (c.get("chunk_text") or "").strip()
        ]
        if params:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO document_chunks (
                        id, document_id, version_id, chunk_index, heading,
                        source_sheet, source_page, source_slide, source_row, source_cell,
                        extraction_method, ocr_confidence, chunk_text, is_active
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    params,
                )
        return len(params)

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
    ) -> dict[str, Any]:
        """Batch-store deduplicated draft timetable rows, optional chunks, and processing telemetry."""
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
            if deduped:
                rows_params = [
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
                        e.get("source_sheet"),
                        e.get("source_row"),
                        e.get("source_cell"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    )
                    for e in deduped
                ]
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO timetable_entries (
                            id, version_id, academic_term, branch, semester, section, day_of_week,
                            subject_name, subject_code, start_time, end_time, classroom, faculty,
                            source_sheet, source_row, source_cell,
                            confidence, needs_review, review_note, is_active
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                        """,
                        rows_params,
                    )
            chunk_count = self._insert_chunks_in_tx(conn, doc_id, version_id, chunks or [], is_active=False)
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
                """
                UPDATE uploaded_documents
                SET status = 'review_ready',
                    summary_text = COALESCE(%s, summary_text),
                    error_message = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (summary_text, doc_id),
            )
            conn.commit()
        return {"entry_count": len(deduped), "flagged_count": flagged, "chunk_count": chunk_count}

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
    ) -> dict[str, Any]:
        """Batch-store deduplicated draft exam seating rows and processing telemetry."""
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
            if deduped:
                rows_params = [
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
                        e.get("source_sheet"),
                        e.get("source_row"),
                        e.get("source_cell"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    )
                    for e in deduped
                ]
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO exam_seating_entries (
                            id, version_id, exam_name, exam_date, start_time, end_time,
                            srn, student_name, subject_name, subject_code, room_number,
                            seat_number, block_or_floor, source_sheet, source_row, source_cell,
                            confidence, needs_review, review_note, is_active
                        )
                        VALUES (%s, %s, %s, %s::date, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                        """,
                        rows_params,
                    )
            chunk_count = self._insert_chunks_in_tx(conn, doc_id, version_id, chunks or [], is_active=False)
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
                """
                UPDATE uploaded_documents
                SET status = 'review_ready',
                    summary_text = COALESCE(%s, summary_text),
                    error_message = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (summary_text, doc_id),
            )
            conn.commit()
        return {"entry_count": len(deduped), "flagged_count": flagged, "chunk_count": chunk_count}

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
    ) -> dict[str, Any]:
        """Store universal JSONB structured records and searchable document chunks for admin review."""
        flagged = sum(1 for r in records if r.get("needs_review"))
        with self._db.connection() as conn:
            conn.execute("DELETE FROM university_records WHERE version_id = %s", (version_id,))
            if records:
                rec_params = [
                    (
                        str(uuid.uuid4()),
                        version_id,
                        doc_category,
                        r.get("record_type") or "general",
                        (r.get("title") or "Untitled Record")[:240],
                        canonicalize_branch(r.get("branch")) if r.get("branch") else None,
                        int(r["semester"]) if r.get("semester") else None,
                        canonicalize_section(r.get("section"), branch=r.get("branch")) if r.get("section") else None,
                        r.get("event_date"),
                        json.dumps(r.get("details") or {}),
                        (r.get("summary_text") or r.get("title") or "")[:2000],
                        r.get("source_sheet"),
                        r.get("source_page"),
                        r.get("source_slide"),
                        r.get("source_row"),
                        r.get("source_cell"),
                        r.get("confidence", "high"),
                        bool(r.get("needs_review", False)),
                        r.get("review_note"),
                    )
                    for r in records
                ]
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO university_records (
                            id, version_id, doc_category, record_type, title, branch, semester, section,
                            event_date, details, summary_text, source_sheet, source_page, source_slide,
                            source_row, source_cell, confidence, needs_review, review_note, is_active
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                        """,
                        rec_params,
                    )
            chunk_count = self._insert_chunks_in_tx(conn, doc_id, version_id, chunks, is_active=False)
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
                """
                UPDATE uploaded_documents
                SET doc_category = %s,
                    classification_confidence = %s,
                    summary_text = %s,
                    status = 'review_ready',
                    error_message = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (doc_category, confidence_level := classification_confidence, summary_text, doc_id),
            )
            conn.commit()
        return {"entry_count": len(records), "chunk_count": chunk_count, "flagged_count": flagged}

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
    ) -> dict[str, Any]:
        """Store locally extracted audit metadata, tables, chunks, and relational drafts in Neon Postgres."""
        flagged = 0
        with self._db.connection() as conn:
            conn.execute("DELETE FROM timetable_entries WHERE version_id = %s", (version_id,))
            conn.execute("DELETE FROM exam_seating_entries WHERE version_id = %s", (version_id,))
            conn.execute("DELETE FROM academic_calendar_entries WHERE version_id = %s", (version_id,))
            conn.execute("DELETE FROM university_records WHERE version_id = %s", (version_id,))

            entry_count = 0
            if doc_category == "timetable" and timetable_entries:
                seen: set[tuple[Any, ...]] = set()
                tt_params = []
                for e in timetable_entries:
                    branch = canonicalize_branch(e.get("branch")) or "UNSPECIFIED"
                    section = canonicalize_section(e.get("section"), branch=branch) or "CSE01"
                    sem = int(e.get("semester") or 1)
                    subj = (e.get("subject_name") or "").strip()
                    key = (branch, sem, section, int(e["day_of_week"]), e["start_time"], e["end_time"], subj.lower())
                    if not subj or key in seen:
                        continue
                    seen.add(key)
                    if e.get("needs_review"):
                        flagged += 1
                    tt_params.append((
                        str(uuid.uuid4()),
                        version_id,
                        e.get("academic_term"),
                        branch,
                        sem,
                        section,
                        int(e["day_of_week"]),
                        subj,
                        e.get("subject_code"),
                        e["start_time"],
                        e["end_time"],
                        e.get("classroom"),
                        e.get("faculty"),
                        e.get("source_sheet"),
                        e.get("source_row"),
                        e.get("source_cell"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    ))
                if tt_params:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO timetable_entries (
                                id, version_id, academic_term, branch, semester, section, day_of_week,
                                subject_name, subject_code, start_time, end_time, classroom, faculty,
                                source_sheet, source_row, source_cell, confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                            """,
                            tt_params,
                        )
                entry_count = len(tt_params)
            elif doc_category == "exam_seating" and exam_seating_entries:
                ex_params = []
                for e in exam_seating_entries:
                    srn = (e.get("srn") or "").replace(" ", "").upper()
                    if not srn:
                        continue
                    if e.get("needs_review"):
                        flagged += 1
                    ex_params.append((
                        str(uuid.uuid4()),
                        version_id,
                        e.get("exam_name"),
                        e.get("exam_date") or None,
                        e.get("start_time") or None,
                        e.get("end_time") or None,
                        srn,
                        e.get("student_name"),
                        e.get("subject_name"),
                        e.get("subject_code"),
                        e.get("room_number"),
                        e.get("seat_number"),
                        e.get("block_or_floor"),
                        e.get("source_sheet"),
                        e.get("source_row"),
                        e.get("source_cell"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    ))
                if ex_params:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO exam_seating_entries (
                                id, version_id, exam_name, exam_date, start_time, end_time,
                                srn, student_name, subject_name, subject_code, room_number,
                                seat_number, block_or_floor, source_sheet, source_row, source_cell,
                                confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s::date, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                            """,
                            ex_params,
                        )
                entry_count = len(ex_params)
            elif doc_category == "academic_calendar" and academic_calendar_entries:
                cal_params = []
                for e in academic_calendar_entries:
                    if e.get("needs_review"):
                        flagged += 1
                    cal_params.append((
                        str(uuid.uuid4()),
                        version_id,
                        (e.get("event_title") or "Academic Event")[:240],
                        e.get("event_type") or "academic",
                        e.get("start_date") or None,
                        e.get("end_date") or None,
                        canonicalize_branch(e.get("branch")) if e.get("branch") else None,
                        int(e["semester"]) if e.get("semester") else None,
                        e.get("details"),
                        e.get("source_sheet"),
                        e.get("source_page"),
                        e.get("source_row"),
                        e.get("source_cell"),
                        e.get("confidence", "high"),
                        bool(e.get("needs_review", False)),
                        e.get("review_note"),
                    ))
                if cal_params:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO academic_calendar_entries (
                                id, version_id, event_title, event_type, start_date, end_date,
                                branch, semester, details, source_sheet, source_page, source_row,
                                source_cell, confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s::date, %s::date, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                            """,
                            cal_params,
                        )
                entry_count = len(cal_params)
            elif universal_records:
                u_params = []
                for r in universal_records:
                    if r.get("needs_review"):
                        flagged += 1
                    u_params.append((
                        str(uuid.uuid4()),
                        version_id,
                        doc_category,
                        r.get("record_type") or "general",
                        (r.get("title") or "Untitled Record")[:240],
                        canonicalize_branch(r.get("branch")) if r.get("branch") else None,
                        int(r["semester"]) if r.get("semester") else None,
                        canonicalize_section(r.get("section"), branch=r.get("branch")) if r.get("section") else None,
                        r.get("event_date"),
                        json.dumps(r.get("details") or {}),
                        (r.get("summary_text") or r.get("title") or "")[:2000],
                        r.get("source_sheet"),
                        r.get("source_page"),
                        r.get("source_slide"),
                        r.get("source_row"),
                        r.get("source_cell"),
                        r.get("confidence", "high"),
                        bool(r.get("needs_review", False)),
                        r.get("review_note"),
                    ))
                if u_params:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO university_records (
                                id, version_id, doc_category, record_type, title, branch, semester, section,
                                event_date, details, summary_text, source_sheet, source_page, source_slide,
                                source_row, source_cell, confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                            """,
                            u_params,
                        )
                entry_count = len(u_params)

            chunk_count = self._insert_chunks_in_tx(conn, doc_id, version_id, chunks, is_active=False)
            model_label = processing_source + (f" ({ocr_engine_used})" if ocr_engine_used else "")
            conn.execute(
                """
                INSERT INTO document_processing_jobs (
                    id, document_id, model_used, status, input_tokens, output_tokens,
                    estimated_cost_usd, flagged_count, warnings, completed_at
                )
                VALUES (%s, %s, %s, 'completed', 0, 0, 0.0, %s, %s::jsonb, NOW())
                """,
                (str(uuid.uuid4()), doc_id, model_label, flagged, json.dumps(warnings)),
            )
            conn.execute(
                """
                UPDATE uploaded_documents
                SET doc_category = %s,
                    classification_confidence = %s,
                    summary_text = %s,
                    processing_source = %s,
                    page_or_sheet_count = %s,
                    extracted_chars = %s,
                    ocr_chars = %s,
                    ocr_confidence_avg = %s,
                    unreadable_sections = %s::jsonb,
                    extracted_tables = %s::jsonb,
                    raw_extracted_text = %s,
                    processing_duration_ms = %s,
                    status = 'review_ready',
                    error_message = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    doc_category,
                    classification_confidence,
                    summary_text,
                    processing_source,
                    page_or_sheet_count,
                    extracted_chars,
                    ocr_chars,
                    ocr_confidence_avg,
                    json.dumps(unreadable_sections),
                    json.dumps(extracted_tables[:25]),
                    raw_extracted_text[:60000],
                    processing_duration_ms,
                    doc_id,
                ),
            )
            conn.commit()
        return {"entry_count": entry_count, "chunk_count": chunk_count, "flagged_count": flagged}

    def list_documents(self, doc_category: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        """List uploaded documents with latest version, chunk count, and extraction summary."""
        with self._db.connection() as conn:
            where = "WHERE d.doc_category = %s" if doc_category else ""
            params: list[Any] = [doc_category] if doc_category else []
            params.extend([limit, offset])
            rows = conn.execute(
                f"""
                SELECT d.id, d.doc_category, d.title, d.original_filename, d.mime_type, d.file_format,
                       d.summary_text, d.classification_confidence, d.storage_provider, d.processing_source,
                       d.page_or_sheet_count, d.extracted_chars, d.ocr_chars, d.ocr_confidence_avg,
                       d.processing_duration_ms,
                       d.file_size_bytes, d.status, d.error_message, d.created_at, d.updated_at,
                       v.id AS version_id, v.version_number, v.is_active AS is_published, v.published_at,
                       (SELECT flagged_count FROM document_processing_jobs j
                        WHERE j.document_id = d.id ORDER BY j.started_at DESC LIMIT 1) AS flagged_count,
                       (SELECT model_used FROM document_processing_jobs j
                        WHERE j.document_id = d.id ORDER BY j.started_at DESC LIMIT 1) AS model_used,
                       (SELECT COUNT(*) FROM document_chunks c WHERE c.version_id = v.id) AS chunk_count,
                       CASE
                           WHEN d.doc_category = 'timetable' THEN (SELECT COUNT(*) FROM timetable_entries t WHERE t.version_id = v.id)
                           WHEN d.doc_category = 'exam_seating' THEN (SELECT COUNT(*) FROM exam_seating_entries e WHERE e.version_id = v.id)
                           WHEN d.doc_category = 'academic_calendar' THEN (SELECT COUNT(*) FROM academic_calendar_entries ac WHERE ac.version_id = v.id)
                           ELSE (SELECT COUNT(*) FROM university_records r WHERE r.version_id = v.id)
                       END AS entry_count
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
        """Fetch document metadata, latest job warnings, extracted records, and preview chunks."""
        with self._db.connection() as conn:
            doc = conn.execute(
                """
                SELECT d.id, d.doc_category, d.title, d.original_filename, d.mime_type, d.file_format,
                       d.summary_text, d.classification_confidence, d.storage_provider, d.storage_key,
                       d.processing_source, d.page_or_sheet_count, d.extracted_chars, d.ocr_chars,
                       d.ocr_confidence_avg, d.unreadable_sections, d.extracted_tables,
                       d.raw_extracted_text, d.processing_duration_ms,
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
            calendar_entries: list[dict[str, Any]] = []
            universal_records: list[dict[str, Any]] = []
            if doc["doc_category"] == "timetable":
                rows = conn.execute(
                    """
                    SELECT * FROM timetable_entries WHERE version_id = %s
                    ORDER BY branch, semester, section, day_of_week, start_time
                    """,
                    (ver_id,),
                ).fetchall()
                entries = [_serialize_row(r) for r in rows]  # type: ignore[misc]
            elif doc["doc_category"] == "exam_seating":
                rows = conn.execute(
                    """
                    SELECT * FROM exam_seating_entries WHERE version_id = %s
                    ORDER BY exam_date NULLS LAST, room_number, seat_number, srn
                    """,
                    (ver_id,),
                ).fetchall()
                entries = [_serialize_row(r) for r in rows]  # type: ignore[misc]
            elif doc["doc_category"] == "academic_calendar":
                c_cal = conn.execute(
                    """
                    SELECT * FROM academic_calendar_entries WHERE version_id = %s
                    ORDER BY start_date NULLS LAST, event_title
                    """,
                    (ver_id,),
                ).fetchall()
                calendar_entries = [_serialize_row(r) for r in c_cal]  # type: ignore[misc]
                u_rows = conn.execute(
                    "SELECT * FROM university_records WHERE version_id = %s ORDER BY event_date NULLS LAST, title",
                    (ver_id,),
                ).fetchall()
                universal_records = [_serialize_row(r) for r in u_rows]  # type: ignore[misc]
            else:
                u_rows = conn.execute(
                    """
                    SELECT * FROM university_records WHERE version_id = %s
                    ORDER BY event_date NULLS LAST, title
                    """,
                    (ver_id,),
                ).fetchall()
                universal_records = [_serialize_row(r) for r in u_rows]  # type: ignore[misc]

            c_rows = conn.execute(
                """
                SELECT id, chunk_index, heading, source_sheet, source_page, source_slide,
                       source_row, source_cell, extraction_method, ocr_confidence, chunk_text
                FROM document_chunks
                WHERE version_id = %s
                ORDER BY chunk_index ASC
                LIMIT 50
                """,
                (ver_id,),
            ).fetchall()
            result = _serialize_row(doc) or {}
            result["job"] = _serialize_row(job)
            result["entries"] = entries
            result["academic_calendar_entries"] = calendar_entries
            result["universal_records"] = universal_records
            result["chunks"] = [_serialize_row(c) for c in c_rows]
            return result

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
    ) -> None:
        """Save admin edits on extracted rows or document category before publishing."""
        effective_category = new_doc_category or doc_category
        with self._db.connection() as conn:
            if new_doc_category and new_doc_category != doc_category:
                conn.execute(
                    "UPDATE uploaded_documents SET doc_category = %s, updated_at = NOW() WHERE id = %s",
                    (new_doc_category, doc_id),
                )
            if effective_category == "timetable" and timetable_entries is not None:
                conn.execute("DELETE FROM timetable_entries WHERE version_id = %s", (version_id,))
                if timetable_entries:
                    params = [
                        (
                            e.get("id") or str(uuid.uuid4()),
                            version_id,
                            e.get("academic_term"),
                            canonicalize_branch(e["branch"]),
                            int(e.get("semester") or 1),
                            canonicalize_section(e["section"], branch=canonicalize_branch(e["branch"])),
                            int(e["day_of_week"]),
                            e["subject_name"].strip(),
                            e.get("subject_code"),
                            normalize_hhmm(e["start_time"]) or e["start_time"],
                            normalize_hhmm(e["end_time"]) or e["end_time"],
                            e.get("classroom"),
                            e.get("faculty"),
                            e.get("source_sheet"),
                            e.get("source_row"),
                            e.get("source_cell"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        )
                        for e in timetable_entries
                    ]
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO timetable_entries (
                                id, version_id, academic_term, branch, semester, section, day_of_week,
                                subject_name, subject_code, start_time, end_time, classroom, faculty,
                                source_sheet, source_row, source_cell,
                                confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::time, %s::time, %s, %s, %s, %s, %s, 'high', %s, %s, FALSE)
                            """,
                            params,
                        )
            elif effective_category == "exam_seating" and exam_seating_entries is not None:
                conn.execute("DELETE FROM exam_seating_entries WHERE version_id = %s", (version_id,))
                if exam_seating_entries:
                    params = [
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
                            e.get("source_sheet"),
                            e.get("source_row"),
                            e.get("source_cell"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        )
                        for e in exam_seating_entries
                    ]
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO exam_seating_entries (
                                id, version_id, exam_name, exam_date, start_time, end_time,
                                srn, student_name, subject_name, subject_code, room_number,
                                seat_number, block_or_floor, source_sheet, source_row, source_cell,
                                confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s::date, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'high', %s, %s, FALSE)
                            """,
                            params,
                        )
            elif effective_category == "academic_calendar" and academic_calendar_entries is not None:
                conn.execute("DELETE FROM academic_calendar_entries WHERE version_id = %s", (version_id,))
                if academic_calendar_entries:
                    params = [
                        (
                            e.get("id") or str(uuid.uuid4()),
                            version_id,
                            e["event_title"].strip(),
                            e.get("event_type") or "academic",
                            e.get("start_date"),
                            e.get("end_date"),
                            canonicalize_branch(e.get("branch")) if e.get("branch") else None,
                            int(e["semester"]) if e.get("semester") else None,
                            e.get("details"),
                            e.get("source_sheet"),
                            e.get("source_page"),
                            e.get("source_row"),
                            e.get("source_cell"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        )
                        for e in academic_calendar_entries
                    ]
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO academic_calendar_entries (
                                id, version_id, event_title, event_type, start_date, end_date,
                                branch, semester, details, source_sheet, source_page, source_row,
                                source_cell, confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s::date, %s::date, %s, %s, %s, %s, %s, %s, %s, 'high', %s, %s, FALSE)
                            """,
                            params,
                        )
            elif universal_records is not None:
                conn.execute("DELETE FROM university_records WHERE version_id = %s", (version_id,))
                if universal_records:
                    params = [
                        (
                            e.get("id") or str(uuid.uuid4()),
                            version_id,
                            effective_category,
                            e.get("record_type") or "general",
                            e["title"].strip(),
                            canonicalize_branch(e.get("branch")) if e.get("branch") else None,
                            int(e["semester"]) if e.get("semester") else None,
                            canonicalize_section(e.get("section"), branch=e.get("branch")) if e.get("section") else None,
                            e.get("event_date"),
                            json.dumps(e.get("details") or {}),
                            e["summary_text"].strip(),
                            e.get("source_sheet"),
                            e.get("source_page"),
                            e.get("source_slide"),
                            e.get("source_row"),
                            e.get("source_cell"),
                            bool(e.get("needs_review", False)),
                            e.get("review_note"),
                        )
                        for e in universal_records
                    ]
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO university_records (
                                id, version_id, doc_category, record_type, title, branch, semester, section,
                                event_date, details, summary_text, source_sheet, source_page, source_slide,
                                source_row, source_cell, confidence, needs_review, review_note, is_active
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, 'high', %s, %s, FALSE)
                            """,
                            params,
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
        override_category: str | None = None,
    ) -> dict[str, Any]:
        """Atomically publish extracted records & searchable chunks, archiving superseded versions."""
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
            doc_category = override_category or doc["doc_category"]
            if override_category and override_category != doc["doc_category"]:
                conn.execute(
                    "UPDATE uploaded_documents SET doc_category = %s WHERE id = %s",
                    (override_category, doc_id),
                )

            if doc_category == "timetable":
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
            elif doc_category == "exam_seating":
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
                        UPDATE document_chunks c
                        SET is_active = FALSE
                        FROM document_versions v
                        JOIN uploaded_documents d ON d.id = v.document_id
                        WHERE c.version_id = v.id AND d.doc_category = 'exam_seating' AND v.id <> %s
                        """,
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
            elif doc_category == "academic_calendar":
                cnt_row = conn.execute(
                    """
                    SELECT (SELECT COUNT(*) FROM academic_calendar_entries WHERE version_id = %s) +
                           (SELECT COUNT(*) FROM university_records WHERE version_id = %s) +
                           (SELECT COUNT(*) FROM document_chunks WHERE version_id = %s) AS total_items
                    """,
                    (ver_id, ver_id, ver_id),
                ).fetchone()
                if not cnt_row or cnt_row["total_items"] == 0:
                    raise ValueError("Cannot publish an empty academic calendar.")
                conn.execute(
                    "UPDATE academic_calendar_entries SET is_active = TRUE, needs_review = FALSE WHERE version_id = %s",
                    (ver_id,),
                )
                conn.execute(
                    "UPDATE university_records SET is_active = TRUE, needs_review = FALSE, doc_category = %s WHERE version_id = %s",
                    (doc_category, ver_id),
                )
            else:
                cnt_row = conn.execute(
                    """
                    SELECT (SELECT COUNT(*) FROM university_records WHERE version_id = %s) +
                           (SELECT COUNT(*) FROM document_chunks WHERE version_id = %s) AS total_items
                    """,
                    (ver_id, ver_id),
                ).fetchone()
                if not cnt_row or cnt_row["total_items"] == 0:
                    raise ValueError("Cannot publish a document with no extracted records or text chunks.")
                conn.execute(
                    "UPDATE university_records SET is_active = TRUE, needs_review = FALSE, doc_category = %s WHERE version_id = %s",
                    (doc_category, ver_id),
                )

            conn.execute(
                "UPDATE document_chunks SET is_active = TRUE WHERE version_id = %s",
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
            return {"document_id": doc_id, "version_id": str(ver_id), "status": "published", "doc_category": doc_category}

    def delete_document(self, doc_id: str) -> bool:
        """Delete document metadata, relational rows, and stored cloud object / BYTEA bytes cleanly."""
        storage_key: str | None = None
        with self._db.connection() as conn:
            row = conn.execute("SELECT storage_key FROM uploaded_documents WHERE id = %s", (doc_id,)).fetchone()
            if not row:
                return False
            storage_key = row.get("storage_key")
            cur = conn.execute("DELETE FROM uploaded_documents WHERE id = %s", (doc_id,))
            conn.commit()
            deleted = cur.rowcount > 0
        if deleted:
            self.storage.delete_bytes(doc_id, storage_key=storage_key)
        return deleted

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

    def search_universal_context(
        self,
        query: str,
        branch: str,
        semester: int,
        section: str,
        limit_records: int = 8,
        limit_chunks: int = 6,
    ) -> dict[str, Any]:
        """Search active university_records (JSONB) and document_chunks (FTS) with conflict detection."""
        canon_branch = canonicalize_branch(branch)
        canon_section = canonicalize_section(section, branch=canon_branch)
        with self._db.connection() as conn:
            cal_rows = conn.execute(
                """
                SELECT 'academic_calendar' AS record_type, ac.event_title AS title, ac.branch, ac.semester,
                       NULL::text AS section, ac.start_date::text AS event_date,
                       jsonb_build_object('event_type', ac.event_type, 'end_date', ac.end_date::text) AS details,
                       COALESCE(ac.details, ac.event_title) AS summary_text,
                       ac.source_sheet, ac.source_page, NULL::integer AS source_slide,
                       ac.source_row, ac.source_cell, 'academic_calendar' AS doc_category,
                       d.id AS document_id, d.title AS document_title, v.version_number, v.published_at
                FROM academic_calendar_entries ac
                JOIN document_versions v ON v.id = ac.version_id
                JOIN uploaded_documents d ON d.id = v.document_id
                WHERE ac.is_active = TRUE
                  AND (ac.branch IS NULL OR ac.branch = %s)
                  AND (ac.semester IS NULL OR ac.semester = %s)
                ORDER BY ac.start_date ASC NULLS LAST
                LIMIT 10
                """,
                (canon_branch, semester),
            ).fetchall()

            rec_rows = conn.execute(
                """
                SELECT r.record_type, r.title, r.branch, r.semester, r.section, r.event_date,
                       r.details, r.summary_text, r.source_sheet, r.source_page, r.source_slide,
                       r.source_row, r.source_cell, r.doc_category,
                       d.id AS document_id, d.title AS document_title, v.version_number, v.published_at
                FROM university_records r
                JOIN document_versions v ON v.id = r.version_id
                JOIN uploaded_documents d ON d.id = v.document_id
                WHERE r.is_active = TRUE
                  AND (r.branch IS NULL OR r.branch = %s)
                  AND (r.semester IS NULL OR r.semester = %s)
                  AND (r.section IS NULL OR r.section = %s)
                ORDER BY
                    (CASE WHEN r.title ILIKE %s OR r.summary_text ILIKE %s THEN 0 ELSE 1 END),
                    v.published_at DESC NULLS LAST
                LIMIT %s
                """,
                (canon_branch, semester, canon_section, f"%{query[:60]}%", f"%{query[:60]}%", limit_records),
            ).fetchall()

            chunk_rows = conn.execute(
                """
                SELECT c.heading, c.source_sheet, c.source_page, c.source_slide, c.source_row, c.source_cell,
                       c.chunk_text, d.id AS document_id, d.title AS document_title, d.doc_category,
                       v.version_number, v.published_at,
                       ts_rank(c.search_vector, plainto_tsquery('english', %s)) AS rank_score
                FROM document_chunks c
                JOIN document_versions v ON v.id = c.version_id
                JOIN uploaded_documents d ON d.id = v.document_id
                WHERE c.is_active = TRUE
                  AND c.search_vector @@ plainto_tsquery('english', %s)
                ORDER BY rank_score DESC, v.published_at DESC NULLS LAST
                LIMIT %s
                """,
                (query, query, limit_chunks),
            ).fetchall()

            if not chunk_rows:
                # Fallback for short codes/acronyms like 'CIE' or '25BECSE301'
                tokens = [t for t in query.split() if len(t) >= 3][:4]
                if tokens:
                    like_clauses = " OR ".join(["c.chunk_text ILIKE %s" for _ in tokens])
                    like_params: list[Any] = [f"%{t}%" for t in tokens] + [limit_chunks]
                    chunk_rows = conn.execute(
                        f"""
                        SELECT c.heading, c.source_sheet, c.source_page, c.source_slide, c.source_row, c.source_cell,
                               c.chunk_text, d.id AS document_id, d.title AS document_title, d.doc_category,
                               v.version_number, v.published_at
                        FROM document_chunks c
                        JOIN document_versions v ON v.id = c.version_id
                        JOIN uploaded_documents d ON d.id = v.document_id
                        WHERE c.is_active = TRUE AND ({like_clauses})
                        ORDER BY v.published_at DESC NULLS LAST
                        LIMIT %s
                        """,
                        like_params,
                    ).fetchall()

            conflict_rows = conn.execute(
                """
                SELECT d.doc_category, COUNT(DISTINCT d.id) AS doc_count,
                       ARRAY_AGG(d.title || ' (v' || v.version_number || ')' ORDER BY v.published_at DESC NULLS LAST) AS titles
                FROM uploaded_documents d
                JOIN document_versions v ON v.document_id = d.id
                WHERE v.is_active = TRUE
                  AND d.doc_category IN ('academic_calendar', 'exam_timetable', 'rules')
                GROUP BY d.doc_category
                HAVING COUNT(DISTINCT d.id) > 1
                """
            ).fetchall()

        sources_map: dict[str, dict[str, Any]] = {}
        formatted_chunks: list[dict[str, Any]] = []
        for row in chunk_rows:
            loc_parts = []
            if row.get("source_sheet"):
                loc_parts.append(f"Sheet {row['source_sheet']}")
            if row.get("source_page"):
                loc_parts.append(f"Page {row['source_page']}")
            if row.get("source_slide"):
                loc_parts.append(f"Slide {row['source_slide']}")
            if row.get("source_row"):
                loc_parts.append(f"Row {row['source_row']}")
            loc = ", ".join(loc_parts) or None
            doc_id = str(row["document_id"])
            sources_map[f"{doc_id}:{loc or ''}"] = {
                "document_id": doc_id,
                "title": row["document_title"],
                "doc_category": row["doc_category"],
                "version_number": int(row["version_number"] or 1),
                "source_location": loc,
            }
            formatted_chunks.append(
                {
                    "document_title": row["document_title"],
                    "doc_category": row["doc_category"],
                    "source_location": loc,
                    "heading": row.get("heading"),
                    "text": row["chunk_text"][:1400],
                }
            )

        formatted_records: list[dict[str, Any]] = []
        for row in list(cal_rows) + list(rec_rows):
            doc_id = str(row["document_id"])
            if not any(s["document_id"] == doc_id for s in sources_map.values()):
                sources_map[doc_id] = {
                    "document_id": doc_id,
                    "title": row["document_title"],
                    "doc_category": row["doc_category"],
                    "version_number": int(row["version_number"] or 1),
                }
            formatted_records.append(_serialize_row(row) or {})

        conflicts = [
            f"Multiple active '{c['doc_category']}' documents exist: {', '.join(c['titles'])}"
            for c in conflict_rows
        ]
        return {
            "records": formatted_records,
            "chunks": formatted_chunks,
            "sources": list(sources_map.values()),
            "conflicts": conflicts,
        }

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
