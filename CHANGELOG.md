# Changelog

All notable changes to **Saptha AI** are documented in this file.

## [0.8.0] - 2026-12-11
### Added & Improved
- **Universal Auto Rule Cards (`db.py`, `universal_intelligence.py`, `models.py`, `frontend/src/types.ts`):**
  - Added non-destructive `rule_spec JSONB NOT NULL DEFAULT '{}'::jsonb` column to `document_search_index` (`SCHEMA_DDL`, `_SEARCH_INDEX_UNNEST_COLS`, `get_document_detail`, `search_universal_context`, `SearchQuestionDraftUpdate`, and `SearchQuestionEntry`).
  - Upgraded `generate_search_questions` (`backend` and synced `local_processor`) to automatically build structured **Auto Rule Cards** (`intent`, `entity_terms`, structured `fields`, `summary`, timetable `schedule_slots`/`faculty`/`classrooms`, prose facts, and multi-column Case 4 table rows) on every upload, plus section-scoped deduplication and subject initialism expansion (`Artificial Intelligence` → `ai`, `Computer Organization and Architecture` → `coa`, `Computer Networks` → `cn`, etc.).
- **Cloud Gemini Fallback Timetable & Exam Seating Rule Generation (`admin.py`):**
  - Updated `extract_timetable`, `TableLayoutMap`, and `extract_exam_seating` fallback branches to run `generate_search_questions` with inferred branch/semester/section scope and clear `"Awaiting explicit Admin Gemini consent..."` placeholder text automatically after Admin-approved Gemini extraction.
- **Unified Zero-Hardcoding Rule Card Engine (`chat_service.py`):**
  - Replaced separate hardcoded per-topic lookup blocks (`Proctor Directory`, `Faculty Directory`, `Key–Value` split) inside `_try_universal_structured_fast_path` with **one Unified Auto Rule Card Engine**, keeping only the 4 generic core capabilities: Domain/Typo Guard (added `"tommor"` → `"tomorrow"`, `"claess"`/`"clases"` → `"classes"`), Timetable Clock Calculator, Private SRN Locker, and Academic Calendar Date Calculator.
  - Added precision guards (stem overlap, section/SRN isolation, missing-field protection for `who`/`where`/`when`/`code`, exact title tiebreaker separating `Data Structures` from `Data Structures Lab`, and open-ended `summarize`/`explain`/`compare` pass-through to Gemini).
  - Delivers formatted `Choice A` answers for timetable subject/teacher/room queries and multi-column tables (e.g., Bus Routes) at `0` AI tokens (`used_ai=False`).
- **Tests & Live Verification:**
  - Added `test_v080_auto_rule_cards_timetable_gemini_fallback_and_typos` (`backend`: 22/22 passed), tightened `rule_spec` assertions (`local_processor`: 6/6 passed), rebuilt frontend cleanly (`tsc -b && vite build`), migrated live Neon schema safely, refreshed published `CSE 04 TIMETABLE` (`4 → 54` Search Questions & Auto Rule Cards), and verified 8 live Neon queries (`tommor claess`, `today classes`, `monday first class`, `Who teaches Artificial Intelligence?`, `Who teaches AI?`, `Which classroom is COA in?`, `When do I have Computer Networks?`, `What is the subject code for Data Structures?`) at `0` AI tokens.

## [0.7.0] - 2026-12-11
### Added & Improved
- **Universal Prose, Key–Value & Stacked-Header Extraction (`universal_intelligence.py`, `admin.py`, `extractor.py`):**
  - Added `_merge_stacked_headers` for 2-line split table headings, `_is_key_value_two_col_table` (supporting 1-row and multi-row 2-column callout tables), and `_extract_prose_and_relationship_facts` to turn notice deadlines, bullet rules, fees, venues, and contacts into individual structured records.
  - Fixed empty column maps skipping arbitrary tables in `extract_universal_structured_payloads`, prevented `"attendance verification"` inside notices from overriding notice classification, skipped pipe/heading lines cleanly, and raised `extracted_tables` local slice from `25` to `50`.
- **Direct 2-Stage Linked Search Questions & `university_records` FTS (`db.py`, `universal_intelligence.py`, `admin.py`):**
  - Pre-assigned record UUIDs and linked both deterministic (`_synthesize_natural_questions_for_record`) and Gemini-enriched search questions directly via `target_record_id` (raised per-document cap to `250`, exposed `target_record_id` in `get_document_detail`).
  - Added `search_vector` (`TSVECTOR`) + `idx_univ_records_fts` GIN index on `university_records` and upgraded `search_universal_context` into a 2-stage pipeline where matched search questions directly pull exact linked records and winning document chunks.
- **Complete Personal Records & Scoped Zero-Bloat Answers (`chat_service.py`, `ai_engine.py`):**
  - Removed the `[:8]` personal-record column cap (rendering up to `30` fields clearly with query-matched columns sorted first in bold), added deterministic Section D lookup for Key–Value and bullet/deadline facts at `0` AI tokens, and cleaned `_try_private_student_records_fast_path` / `_PERSONAL_TOPIC_STOPWORDS` so public `"coordinator contact number"` queries never collide with personal Proctor phone numbers.
  - Trimmed irrelevant `timetable_summary` and `exam_seating_summary` JSON payloads from non-schedule/non-exam Gemini prompts in `GeminiAIEngine.answer_student_question`.
- **Tests:** Added `test_v070_key_value_prose_facts_stacked_headers_and_linked_questions` (`local_processor`: 6/6 passed) and `test_v070_wide_personal_sheet_all_columns_2stage_linked_search_and_scoped_prompt` (`backend`: 21/21 passed), plus verified live against Neon PostgreSQL and Neon S3.
- **Main Checkpoint Report (`CHECKPOINT_TIMETABLE_IMAGE_TEST.md`):** Archived complete live E2E test output, OCR/Gemini usage metrics, all `29` verified `CSE04` timetable rows from uploaded timetable photo, and `0`-token student query verifications (`today`, `tomorrow`/Saturday, `monday first class`).

## [0.6.3] - 2026-12-11
### Fixed & Improved
- **Strict Personal Record Isolation & Honest Unavailable Responses (`chat_service.py`):**
  - Removed the blind `student_rows` fallback when a student's requested personal topic (e.g., results, fees, hostel dues, library fines) has no published matching record.
  - Extracted shared `_filter_matching_student_records` helper for both fast-path lookup and `universal_ctx["student_records"]` attachment, matching topic groups and dynamic column/title tokens across any future unseen per-SRN document.
  - Fixed `asks_for_doc_facts` to check timetable/exam relevance (`tt_relevant` / `exam_relevant`) instead of any non-empty timetable blocking missing-topic short-circuits, and ignored non-evidence `search_hits` alone so unpublished queries do not waste Gemini calls.
- **Zero-PII Header-Only Gemini Auto-Enrich & Wrapped SRN Extraction (`universal_intelligence.py`, `admin.py`):**
  - Added `header_only_pii_safe=True` to `build_compact_ai_preview` (using `_cell_or_line_has_srn`) so future unseen SRN documents classify dynamically and generate rich search questions from column headers/legends without exposing any SRN, name, mark, or balance to Gemini while preserving deterministic `student_records`.
  - Handled line-wrapped SRNs split across newlines or joined with ` / ` (`"25SUUBECS0 / 210"`) in DOCX/PDF tables and expanded `generate_search_questions` to synthesize column-header queries automatically.
- **Admin Direct Publishing Clarity (`AdminDashboard.tsx`):**
  - Added a direct emerald **`Publish Live`** quick action on Document Library rows and relabeled **`Approve`** to **`Approve (Hold)`** so admins do not leave documents in draft `approved` (`is_active = False`) state unintentionally.
- **Regression Tests:**
  - Added `test_wrapped_srn_header_only_preview_and_column_search_questions` (`local_processor`, 5 total passing) and `test_future_unseen_student_docs_isolation_no_wrong_fallback_and_zero_pii_enrich` (`backend`, 20 total passing).

## [0.6.2] - 2026-12-11
### Added
- **Dynamic Auto-Learned Search Routing & Any-Topic SRN Sheet Matching (`db.py`, `chat_service.py`):**
  - Updated `get_published_search_catalog` to group published titles, generated search questions, and keywords by `doc_category` (`category_docs`).
  - Upgraded `_detect_doc_category_hints` so newly invented dynamic categories (such as `bus_schedule` or `hostel_rules`) automatically receive Neon search ranking boosts from live published catalog cues without static keyword rules.
  - Upgraded `_try_private_student_records_fast_path` to dynamically match query tokens against each authenticated student's own `student_records` titles, categories, and JSON column keys — supporting any future per-SRN sheet (e.g., *Bus Pass Status*, *Library Fines*) at `0` AI cost and strict SRN isolation.

## [0.6.1] - 2026-12-11
### Added
- **Option C1 — Truly Dynamic Universal Engine + Safe Gemini Auto-Enrich (`universal_intelligence.py`, `models.py`, `ai_engine.py`, `admin.py`, `AdminDashboard.tsx`):**
  - Added generic column/row table extractor (`Case 4` in `extract_universal_structured_payloads`) and dynamic relationship/column search-question generation in Python so **any** arbitrary table (e.g., Bus Routes, Hostel Rules, Scholarships, Club Schedules) converts into structured `university_records` and search cues with `0` per-type hardcoding.
  - Opened `DocCategory` (`models.py`, `types.ts`, `admin.py`) to accept any normalized `snake_case` category slug (e.g., `bus_schedule`, `hostel_rules`, `scholarship_policy`) created dynamically by Gemini Flash-Lite or admin review, displaying them seamlessly in the unified Admin Review dropdown and `Notices & Other Topics` filter chip.
  - Added `_maybe_auto_enrich_universal_document` (`admin.py`) using compact ~2,400-character previews (`build_compact_ai_preview`) for readable non-PII unseen/general documents during both Cloud upload and Local Processor ingestion, keeping `timetable`, `exam_seating`, and SRN-locked `student_records` 100% isolated from Gemini and falling back gracefully to generic Python extraction if Gemini fails or hits quota.

## [0.6.0] - 2026-12-11
### Added
- **Unified Admin `Document Management` Workspace (`frontend/src/components/AdminDashboard.tsx`, `api.ts`, `types.ts`, `localProcessor.ts`):** Consolidated separate Timetable / Exam Seating / Universal upload tabs and cards into a single Document Management upload form (Title, optional Description, optional Category auto-detect, optional Scope hints, downloadable `.xlsx` / `.docx` Recommended Templates via `GET /api/admin/template`) paired with a unified Category-Filtered Document Library (`Review`, `Approve`, `Publish Live`, `Replace`, `Archive`, `Reprocess`, `Delete`).
- **Universal Document Understanding & Type-Specific Schemas (`backend/app/services/universal_intelligence.py`, `local_processor/app/universal_intelligence.py`, `classifier.py`, `extractor.py`, `admin.py`):**
  - Dual Title/Description vs Content verification (`analyze_title_vs_content`), flagging category disagreements as `needs_review` (`mismatch_warning`).
  - Automatic scope, heading, entity (emails, phones, dates, subject codes, rooms, monetary amounts), and key-value relationship extraction stored in `uploaded_documents.structured_payload`.
  - Extensible schemas for `proctor_directory`, `faculty_info` (Faculty Directory), `exam_document`, `fee_rules`, and SRN-locked private `student_records` (routing per-SRN fee/attendance/marks tables into `student_records` while stripping raw PII/balances from shared `document_chunks`).
  - Fact-only natural-language search variation generator (`generate_search_questions`) persisted in `document_search_index` (`TSVECTOR` + GIN + `pg_trgm`).
  - Lifecycle API endpoints: `POST /api/admin/documents/{doc_id}/approve`, `POST /api/admin/documents/{doc_id}/archive`, `POST /api/admin/documents/{doc_id}/replace`, and `GET /api/admin/template?format=xlsx|docx`.
- **4-Layer Hybrid Student Search & Typo/Date Engine (`backend/app/services/chat_service.py`, `domain_guard.py`, `schedule_engine.py`, `db.py`, `ai_engine.py`):**
  - Typo/shorthand normalizer (`tomor`/`tmrw` -> `tomorrow`, `tdy` -> `today`, `syllbus` -> `syllabus`, `procter` -> `proctor`, plus dynamic timetable subject acronym expansion).
  - Pre-DB greeting fast exit and auto-learning topic cues from published titles/`document_search_index` (filtered with stopwords so temporal words never unlock cricket/weather off-topic queries).
  - Strict IST calendar date & subject filter for Exam Seating (`resolve_requested_calendar_date` + `by_date` lookup cleanly separating `"today ia seating"` vs `"tomor ia seatng"`) and Academic Calendar holiday date queries.
  - Zero-token deterministic lookups for SRN-locked private `student_records`, section/SRN-scoped `proctor_directory`, and `faculty_info`.
  - Multi-signal PostgreSQL search (`pg_trgm` `word_similarity` + OR `to_tsquery` FTS + category/branch/semester priority boosts) and IST-date / SRN-aware TTL response caching.

### Changed & Fixed
- Prevented bare SRN tokens in non-seating tables (such as `Pending Tuition Fees` spreadsheets) from causing accidental classification as `exam_seating`.
- Fixed Proctor section canonicalization so spaced section strings (`"CSE 04"`) normalize cleanly to `"CSE04"` without dropping numeric suffixes, and unified `student_records` JSONB `data` lookup across `universal_intelligence.py`, `db.py`, `chat_service.py`, and React Admin Review.
- Enabled `pg_trgm` extension and trigram GIN indexes (`idx_doc_search_trgm`, `idx_doc_chunks_trgm`, `idx_univ_records_trgm`) non-destructively in Neon PostgreSQL (`16` total tables).

## [0.5.0] - 2026-12-11
### Added
- **Universal Self-Adapting Exam Seating Extractor (`local_processor/app/structured_mappers.py`, `backend/app/services/deterministic_records.py`):** Added `_extract_exam_banner_metadata`, dynamic header scanner (`rows 0..15`), cross-page column/banner inheritance for headerless continuation tables, content-inferred column mapping, SRN range expansion, `Count` audit warnings, near-miss typo detection (`255UUBECS1624`), subject-code exclusion, and multi-line room-block plain-text fallback.
- **Compact ~300-Token `TableLayoutMap` Fallback (`backend/app/models.py`, `backend/app/services/ai_engine.py`, `backend/app/routers/admin.py`, `local_processor/app/ollama_helper.py`):** Added `TableLayoutMap`, `GeminiAIEngine.infer_exam_seating_layout`, `try_ollama_infer_exam_layout`, and stored-table reuse in `/documents/{doc_id}/reprocess` and `/gemini-fallback`.
- **Single-Roundtrip PostgreSQL `UNNEST` Bulk Inserts (`backend/app/db.py`):** Added `_bulk_insert_unnest` and replaced all 12 `executemany` bulk insert blocks across chunks, timetable, exam seating, academic calendar, and university records.
- **Admin Dashboard Pagination & Filters (`frontend/src/components/AdminDashboard.tsx`):** Added 40-row pagination, SRN/subject search, room filter dropdown, flagged-only filter, and Exam Name, Subject/Code, End Time, Section/Block, and Review flag controls in the Exam Seating editor.
- **Automated Tests:** Added multi-page headerless PDF + banner + typo + range + count audit test (`local_processor/tests/test_local_processor.py`) and plain-text room-block + `UNNEST` + `TableLayoutMap` fallback + room-only answer test (`backend/tests/test_local_ingest_and_storage.py`).

### Fixed
- Re-extracted and republished `3rd Sem CSE 11-12-2026.pdf` (`755cf6e4-b509-4425-bbbd-7ac88a91b351`) into Neon PostgreSQL with all 1,722 records (`1,722/1,722` room, date, start/end time, subject, and code populated; `25SUUBECS0210` mapped to Room `A309`, `2026-12-11`, `14:00–15:30`; source typo `255UUBECS1624` flagged `confidence='low'`).
- Updated `backend/app/services/chat_service.py` to render `*(Room allotment)*` instead of `Seat: Seat TBA` when seat numbers are absent.

## [0.4.0] - 2026-12-11
### Added
- **Local-First Hybrid Document Intelligence Service (`local_processor/`):** Dedicated MacBook Air M1 FastAPI daemon bound strictly to `127.0.0.1:8765` (`start_local_processor.sh`, `stop_local_processor.sh`) supporting PDF (`pymupdf` + `pdfplumber`), Word (`.docx` + macOS `/usr/bin/textutil` `.doc`), Excel/CSV (`openpyxl` + `xlrd` + hidden worksheet inspection + `pandas`), PowerPoint (`.pptx`), Text/RTF, and OCR via macOS **Apple Vision** (primary) + Homebrew **Tesseract 5.5.5** (secondary). Rejects legacy `.ppt` safely and keeps optional Ollama (`qwen2.5:1.5b`) disabled by default (`LOCAL_OLLAMA_ENABLED=false`).
- **Dual-Auth Local Security & Chrome PNA (`local_processor/app/security.py`, `main.py`):** Enforces Chrome Private Network Access preflight headers, strict origin allowlist, 32-byte ephemeral `X-Local-Pairing-Token`, Firebase Admin JWT verification (`bhimanna2006@gmail.com`), and RAM-only extraction without host filesystem browsing.
- **Private Cloud Object Storage (`Neon Object Storage S3`):** Provisioned bucket `saptha-ai-docs` behind provider-independent `HybridStorageService` (`backend/app/services/storage.py`), storing new original uploads in S3 while preserving PostgreSQL `document_files` (`BYTEA`) read/delete compatibility for existing uploads.
- **Non-Destructive Neon Schema & Audit Telemetry (`db.py`, `models.py`):** Added `academic_calendar_entries` relational table, storage tracking (`storage_provider`, `storage_key`), transparent extraction telemetry (`processing_source`, `page_or_sheet_count`, `extracted_chars`, `ocr_chars`, `ocr_confidence_avg`, `unreadable_sections`, `extracted_tables`, `raw_extracted_text`, `processing_duration_ms`, chunk `extraction_method` + `ocr_confidence`), and zero-token Academic Calendar fast path in `chat_service.py`.
- **Cloud Ingestion & Explicit Cost Controls (`admin.py`, `deterministic_records.py`):** Added `POST /api/admin/documents/ingest-local`, `POST /api/admin/documents/{doc_id}/gemini-fallback?confirm=true`, and deterministic cloud exam seating/calendar/universal extraction with `0` automatic Gemini calls (`awaiting_cloud_ai` status + cost estimates until Admin consents).
- **Admin Dashboard Local Processor & Review UI (`AdminDashboard.tsx`, `localProcessor.ts`):** Added MacBook M1 status/pairing card, local vs deterministic upload switching, explicit Cloud Gemini Fallback approval banner, Academic Calendar draft table editor, and expandable audit previews (tables, OCR confidence chunks, unreadable flags, raw transcript).

## [0.3.0] - 2026-12-10
### Added
- **Universal Document Intelligence Engine (`file_parser.py`, `classifier.py`, `db.py`):** Support for `.pdf`, `.docx`, `.txt`, `.rtf`, `.xlsx`, `.xls`, `.csv`, `.pptx`, `.png`, `.jpg`, `.jpeg`, `.webp` with zip-bomb/macro/PDF-script checks, rule-based auto-classification across 14 academic categories, SHA-256 duplicate upload detection, granular processing statuses, Gemini Vision OCR for scanned PDFs/images, `document_chunks` (`TSVECTOR` + `GIN`), and `university_records` (`JSONB`) with full Page/Slide/Sheet/Row/Cell traceability.
- **Deterministic SNPSU Excel Timetable Adapter (`xlsx_timetable_adapter.py`):** Parses stacked multi-section workbooks (`3CSE01`–`3CSE30+`), resolves horizontally merged lab blocks, normalizes afternoon PM timings (`12:15 to 1:15`), enriches short codes from section `Course Allocation` tables, flags multi-room ambiguities for review, and uses batch `executemany` inserts with zero Gemini API calls.
- **University Domain Guard (`domain_guard.py`) & Expanded Zero-Token Fast Path (`schedule_engine.py`, `chat_service.py`):** Polite off-topic rejection + instant greeting responses with 0 AI calls, plus DB fast paths for next/current/first/last class, specific clock-time lookups (e.g. `11 AM`), weekday schedules, TTL response cache, and conflict reporting.
- Raised `MAX_SECTIONS_PER_BRANCH` from `25` to `35` and added leading-semester-digit normalization (`3CSE04` -> `CSE04`).
- Updated frontend (`api.ts`, `App.tsx`, `StudentHome.tsx`, `AdminDashboard.tsx`) with strict `AbortController` timeouts (`60s` Q&A / `95s` uploads), login request deduplication, error Retry buttons, universal category review + chunk preview UI, and paginated draft review tables.

### Fixed
- Eliminated Gemini hang / `503` failures caused by unstable `gemini-3.8-flash` default and missing HTTP timeouts; switched primary model to `gemini-3.5-flash-lite` with `HttpOptions(timeout=20000)`.
- Removed untyped `dict[str, Any]` from Gemini `response_schema` (`UniversalRecordExtracted`) so Gemini Developer API structured output succeeds cleanly without `additionalProperties` rejection.

## [0.2.2] - 2026-12-10
### Changed
- Updated section architecture to **Option A (Branch-Linked Section Codes `01`–`25`)**: each branch now maps to 25 numbered sections (e.g., `CSE01`–`CSE25`, `CSEAIML01`–`CSEAIML25`, `CSEAIDS01`–`CSEAIDS25`, `CSEAI01`–`CSEAI25`, `CSEDS01`–`CSEDS25`, `ISE01`–`ISE25`, `ECE01`–`ECE25`, `EEE01`–`EEE25`, `MECH01`–`MECH25`, `CIVIL01`–`CIVIL25`, `BCA01`–`BCA25`, `MCA01`–`MCA25`, `MTECH01`–`MTECH25`).
- Enhanced `canonicalize_section` to normalize timetable variations (such as `cse-1`, `civil002` → `CIVIL02`, or numeric `01` paired with branch `CSE` → `CSE01`) and enforce branch-to-section validation in `PUT /api/student/profile`.
- Updated `ProfileSetupScreen`, `AdminDashboard`, and `StudentHome` UI for dynamic branch-linked section selection.
- Added `ConnectionPool.check_connection` + `min_size=0` / `max_idle=240s` in `db.py` so stale TCP sockets after Neon scale-to-zero auto-reconnect cleanly on the first request.
- Updated SRN helper copy on `ProfileSetupScreen` to reflect general academic profile linking rather than only exam seating.

## [0.2.1] - 2026-12-10
### Added
- Provisioned and linked Neon PostgreSQL (`muddy-smoke-15485439`, `org-calm-pond-62437922`) and initialized all 11 database tables + `system_config`.
- Deployed FastAPI backend on Render Free (`https://saptha-ai-backend.onrender.com`, service `srv-dcdc9lbncjis73ae68i0`).
- Deployed React PWA frontend on Firebase Hosting (`https://saptha-ai-snpsu.web.app`) with Google Sign-In enabled.
- Verified live health (`database: connected`), CORS, 401 auth barriers, zero leaked secrets in JS bundle, and live desktop/mobile Login UI.

## [0.2.0] - 2026-12-10
### Added
- Built modular Python FastAPI backend (`backend/app/`) with Firebase ID token verification (`google-auth`), server-side admin allowlist RBAC, PostgreSQL schema & ACID version publishing (`db.py`), `StorageService`, magic-byte + merged-cell Excel/CSV/PDF parsers (`file_parser.py`), `Asia/Kolkata` schedule engine (`schedule_engine.py`), Zero-Token Fast Path + grounded Gemini Q&A (`chat_service.py`), and Gemini structured extraction with automatic fallback (`ai_engine.py`).
- Built mobile-first React + TypeScript + Tailwind CSS Installable PWA (`frontend/src/`) featuring SNPSU crest branding, Login Screen (Student + Admin Google Sign-In), Forced Student Profile Setup (Full Name, Branch, Semester, Section, SRN), minimal Ask Saptha AI assistant, and 4-tab Admin Dashboard with inline draft review & atomic publishing.
- Added Render Free deployment blueprint (`render.yaml`) and Firebase Hosting config (`firebase.json`, `.firebaserc`).
- Added automated test suite (`backend/tests/test_saptha_ai.py`, `backend/tests/test_parsers_and_time.py`) covering auth/RBAC, SRN validation, Excel merged-cell propagation, PDF inspection, IST schedule math, version replacement isolation, and Gemini failure handling.

### Fixed
- Handled `branch` punctuation variations (e.g. `CSE - AI & DS`) in `canonicalize_branch`.
- Ordered auth verification before repository access in `get_current_user` so unauthenticated requests return `401` even when `DATABASE_URL` is unconfigured.
- Replaced deprecated Starlette `HTTP_422_UNPROCESSABLE_ENTITY` constants with `422`.

## [0.1.0] - 2026-12-10
### Added
- Completed Phase 1 & Phase 2 architecture, security, free-tier hosting, database, and Gemini model analysis.
- Initialized Git repository and `.gitignore` protecting environment secrets and build artifacts.
- Created brand-new Firebase project (`saptha-ai-snpsu`) and registered Web App (`Saptha AI Web`).
- Created `PROJECT_MEMORY.md`, `README.md`, and `CHANGELOG.md`.
