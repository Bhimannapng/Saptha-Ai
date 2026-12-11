# Saptha AI — Project Memory

Last Updated: 2026-12-11
Status: Local-First Hybrid Document Intelligence + Neon Object Storage Implemented & Tested (₹0 Free Tier)

---

## 1. Project Vision
- **Product Name:** Saptha AI
- **Institution:** Sapthagiri NPS University (SNPSU), Bengaluru, India
- **Tagline:** *One University. One Intelligence.*
- **Purpose:** An intelligent university-specific AI platform providing accurate, personalized academic answers (timetables, classrooms, exam seating) grounded in structured university records.
- **V1 Boundary:** Only Login (Firebase Google Sign-In), Forced Student Profile Setup, Student Ask Saptha AI, Admin Dashboard (Add Document, Uploaded Documents, Timetable, Exam Seating), Extraction + Review/Publish pipeline, Deployment, and Documentation.

---

## 2. User Rules & Preferences
- Always read `PROJECT_MEMORY.md` and `README.md` before new development tasks.
- **Always design for future unseen documents (Generalization Rule):** Whenever adding or fixing any feature, extraction logic, classification, or search behavior, **never** build only for the current example document or test file — always generalize so it works automatically for **all future unseen university documents, formats, column headers, and student queries**, and update `PROJECT_MEMORY.md` every time.
- Follow analyse → recommend → approval → implement → test → document workflow.
- **Every time the user asks for an update:** inspect the codebase first, analyze the request, compare alternatives and propose better/more optimal/more secure ideas if available, wait for approval on material changes, then implement, test, and explain **Before vs After** changes cleanly.
- **Always explain in simple words:** Always explain problems, updates, before-vs-after comparisons, and results in simple, everyday English with zero coding jargon or technical internals when talking to the user.
- Strict **₹0-first budget**: never activate paid plans/services without explicit approval.
- Never hardcode or expose API keys, service account keys, or database credentials in frontend code or Git.
- Maintain `PROJECT_MEMORY.md`, `README.md`, and `CHANGELOG.md`.

---

## 3. Approved Architecture (V1)
- **Authentication:** Firebase Authentication (Spark Plan, ₹0) with Google Sign-In (`saptha-ai-snpsu`).
  - Backend verifies Firebase ID tokens cryptographically using `google.oauth2.id_token.verify_firebase_token` (`google-auth[requests]`) against Google's public certificates, checking `aud`, `iss`, and expiry.
  - Permanent identity = `firebase_uid`.
  - Admin allowlist enforced server-side (`ADMIN_EMAIL_ALLOWLIST=bhimanna2006@gmail.com` + `email_verified=True`).
- **Frontend:** React + TypeScript + Vite + Tailwind CSS v4 as an **Installable PWA** (`manifest.webmanifest`, `sw.js`, `icon-192.png`, `icon-512.png`), styled in SNPSU Navy (`#0B2252`) & Gold (`#B6915B`), hosted on **Firebase Hosting** (`https://saptha-ai-snpsu.web.app`).
- **Backend:** Python **FastAPI** modular monolith (`backend/app`), hosted on **Render Free** (`render.yaml`).
- **Database:** **Neon PostgreSQL** (Free Tier, ₹0 permanent, no credit card).
- **Private Cloud Object Storage:** **Neon Object Storage** (S3-compatible private bucket `saptha-ai-docs` on `br-shy-king-bi8keuvz`, AWS `ap-southeast-1`, `force_path_style=true`) via provider-independent `StorageService` / `HybridStorageService` (`backend/app/services/storage.py`), keeping PostgreSQL `document_files` (`BYTEA`) strictly as a legacy read/delete fallback.
- **Secure Local Admin Processing Service (`local_processor/`, `127.0.0.1:8765` only):** Runs on Admin MacBook Air M1 (8 GB RAM) to extract PDFs (PyMuPDF + pdfplumber), Office docs (`python-docx`, `python-pptx`, `openpyxl`, `xlrd`, `striprtf`, macOS `/usr/bin/textutil` for `.doc`), images/scanned PDFs (macOS **Apple Vision** primary OCR + Homebrew **Tesseract 5.5.5** secondary), and optional Ollama (`qwen2.5:1.5b`, disabled by default). Uses Chrome Private Network Access + Strict Origin Allowlist + Ephemeral 32-byte Pairing Token (`X-Local-Pairing-Token`) + Firebase Admin JWT (`bhimanna2006@gmail.com`). Legacy `.ppt` is rejected cleanly with export guidance.
- **Strict Gemini Cost Control (`ai_engine.py`, `admin.py`):** **Zero automatic Gemini calls.** Default cloud uploads use deterministic local adapters; scanned/ambiguous documents enter `awaiting_cloud_ai` with token/cost estimates until Admin explicitly clicks **Run Cloud Gemini Fallback** (`POST /api/admin/documents/{doc_id}/gemini-fallback?confirm=true`). Student DB fast paths answer timetable, exam seating, academic calendar/holidays, greetings, and off-topic questions with **0 AI tokens**.

---

## 4. API Endpoints Implemented
- `GET /api/health` — Database check & IST timestamp
- `GET /api/auth/me?mode=student|admin` — Token verification, server-side RBAC, profile status & academic catalog
- `GET /api/student/profile` & `PUT /api/student/profile` — Profile lookup & forced setup (`full_name`, `branch`, `semester`, `section`, `srn`)
- `POST /api/student/ask` — Grounded Ask Saptha AI (Zero-Token Fast Path + `gemini-3.5-flash-lite`)
- `GET /api/student/timetable` & `GET /api/student/exam-seating` — Direct structured snapshots
- `GET /api/admin/documents` — Paginated document list (admin-only)
- `POST /api/admin/documents/upload` — Magic-byte validation, Neon S3 storage, deterministic extraction (zero auto-Gemini; sets `awaiting_cloud_ai` if AI/OCR is needed without local processor)
- `POST /api/admin/documents/ingest-local` — Receives original document + MacBook M1 local extraction JSON, deduplicates by SHA-256, stores binary in Neon S3 & drafts in Postgres (`review_ready`)
- `POST /api/admin/documents/{doc_id}/gemini-fallback?confirm=true` — Explicit admin opt-in endpoint to invoke Cloud Gemini OCR/classification/extraction
- `POST /api/admin/documents/{doc_id}/reprocess` — Re-extract stored document from Neon S3 / legacy BYTEA (admin-only)
- `GET /api/admin/documents/{doc_id}` — Detail & extracted rows (admin-only)
- `PUT /api/admin/documents/{doc_id}/review` — Save admin inline edits (admin-only)
- `POST /api/admin/documents/{doc_id}/publish` — Atomic version publish & archive superseded records (admin-only)
- `DELETE /api/admin/documents/{doc_id}` — Delete document & records (admin-only)
- `GET /api/admin/usage`, `GET /api/admin/audit-logs`, `GET /api/admin/config`, `PUT /api/admin/config/srn-regex`
- `POST /api/admin/documents/upload` supports `doc_category=auto` or any of 14 universal document categories (`timetable`, `exam_seating`, `exam_timetable`, `academic_calendar`, `university_notice`, `circular`, `subject_notes`, `question_bank`, `assignment`, `syllabus`, `attendance`, `faculty_info`, `rules`, `unclassified`) with SHA-256 duplicate protection.

---

## 5. Database Structure
1. `users` — Firebase UID, email, role (`student` | `admin`), timestamps.
2. `student_profiles` — `full_name`, `branch`, `semester`, `section`, `srn` (unique), `admission_year`.
3. `uploaded_documents` — metadata, `doc_category`, `sha256_hash`, `storage_provider` (`neon_s3` / `postgres_bytea`), `storage_key`, `processing_source`, `page_or_sheet_count`, `extracted_chars`, `ocr_chars`, `ocr_confidence_avg`, `unreadable_sections` (`JSONB`), `extracted_tables` (`JSONB`), `raw_extracted_text`, `processing_duration_ms`, `status` (including `awaiting_cloud_ai`), `error_message`.
4. `document_files` — Legacy `BYTEA` binary fallback table isolated from metadata queries.
5. `document_versions` — versioned publication pointer (`is_active`).
6. `document_processing_jobs` — model used, token counts, estimated cost, flagged count, warnings.
7. `timetable_entries` — `branch` (`MAX_SECTIONS_PER_BRANCH=35`), `semester`, `section` (`CSE01`–`CSE35`), `day_of_week`, `subject_name`, `subject_code`, `start_time`, `end_time`, `classroom`, `faculty`, `source_sheet`, `source_row`, `source_cell`, review flags, `is_active`.
8. `exam_seating_entries` — `exam_name`, `exam_date`, `start_time`, `end_time`, `srn`, `student_name`, `subject_name`, `room_number`, `seat_number`, `block_or_floor`, `source_sheet`, `source_row`, `source_cell`, review flags, `is_active`.
9. `academic_calendar_entries` — relational academic dates/holidays (`event_title`, `event_type`, `start_date`, `end_date`, `branch`, `semester`, `details`, source references, review flags, `is_active`).
10. `document_chunks` — extracted page/slide/sheet/row chunks (`heading`, `extraction_method`, `ocr_confidence`, `chunk_text`, `TSVECTOR` + `GIN` index) with full source traceability.
11. `university_records` — flexible `JSONB` structured records (`record_type`, `title`, `branch`, `semester`, `section`, `event_date`, `details`, `summary_text`, source metadata).
12. `ai_usage_logs` — per-call model, token usage, estimated USD cost, latency.
13. `admin_audit_logs` — admin action audit trail.
14. `system_config` — configurable SRN regex, valid branches/semesters/sections (`01`–`35`), and universal doc categories.

---

## 6. Features Status
### Completed
- [x] Workspace & tool inspection
- [x] Phase 1 & Phase 2 Architecture & Cost Analysis approved
- [x] Git initialization + `.gitignore` protecting `.env` files
- [x] Firebase project `saptha-ai-snpsu` + Web App (`1:559614309212:web:8b0d4bf48e355885bb4799`) + Hosting site (`saptha-ai-snpsu.web.app`)
- [x] Complete FastAPI backend (`config`, `db`, `models`, `security/auth`, `services/storage`, `services/file_parser`, `services/ai_engine`, `services/schedule_engine`, `services/chat_service`, `routers/*`, `main`)
- [x] Complete React + TypeScript PWA frontend (`LoginScreen`, `ProfileSetupScreen`, `StudentHome`, `AdminDashboard`, `manifest.webmanifest`, `sw.js`, SNPSU crest & PWA icons)
- [x] Automated backend suite (`10 passed in 0.95s`), live `uvicorn` HTTP check, live Gemini API structured extraction test (`gemini-3.5-flash-lite`), and production Vite build (`npm run build`)
- [x] Provisioned & linked Neon PostgreSQL project `muddy-smoke-15485439` (`org-calm-pond-62437922`), verified all 11 schema tables & CRUD round-trip
- [x] Pushed repository to `https://github.com/Bhimannapng/Saptha-Ai.git` (`main`)
- [x] Enabled Google Sign-In provider in Firebase Console for `saptha-ai-snpsu`
- [x] Created Free-tier Render Web Service `saptha-ai-backend` (`srv-dcdc9lbncjis73ae68i0` → `https://saptha-ai-backend.onrender.com`) with Neon `DATABASE_URL` and `GEMINI_API_KEY`
- [x] Deployed production React PWA to Firebase Hosting (`https://saptha-ai-snpsu.web.app`)
- [x] Verified live backend health (`status: ok`, `database: connected`), auth/CORS protection, PWA manifest/SW assets, and live Login UI rendering in browser
- [x] Implemented Option A branch-linked `01`–`25` sections (`CSE01`–`CSE25`, `CSEAI01`–`CSEAI25`, `CIVIL01`–`CIVIL25`, etc.), updated Neon `academic_catalog`, re-ran tests (`10 passed`), and pushed/redeployed frontend & backend
- [x] Upgraded storage to private **Neon Object Storage (S3)** bucket `saptha-ai-docs` behind `HybridStorageService` with non-destructive `academic_calendar_entries` and extraction audit schema enhancements in Neon PostgreSQL
- [x] Built **MacBook M1 Local Processor (`local_processor/`)** with Homebrew `tesseract 5.5.5`, macOS Apple Vision primary OCR, `pymupdf`, `pdfplumber`, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, `striprtf`, `/usr/bin/textutil` (`.doc`), Chrome PNA + Pairing Token security, and disabled-by-default Ollama (`qwen2.5:1.5b`)
- [x] Enforced strict **Zero Auto-Gemini Cost Controls** across backend and Admin Dashboard (`awaiting_cloud_ai` status + explicit `Run Cloud Gemini Fallback` button) and updated Admin UI with Local Processor pairing bar, Academic Calendar draft table, and extraction transparency previews
- [x] Verified `backend/.venv/bin/pytest -v` (16 passed), `local_processor/.venv/bin/pytest -v` (2 passed), `frontend` TypeScript + Vite build, and 8 real-format live E2E runs (`xlsx` 808 timetable slots, digital `pdf`, scanned `pdf` via Apple Vision OCR 100% conf, `docx`, `pptx`, `csv`, `png` OCR 83.3% conf, `.doc` via `textutil`) into live Neon S3 + Neon Postgres with 0 Gemini extraction calls

### Next / Recommended User Check
- [ ] Start `./local_processor/start_local_processor.sh` when ready to process heavy PDFs/scanned notices or `.doc` files from Google Chrome (`https://saptha-ai-snpsu.web.app`).
- [ ] Sign in interactively as Admin (`bhimanna2006@gmail.com`) in Chrome to upload, review, and publish your real SNPSU Timetable (`III_Time_Table_03_11_2026.xlsx`) and circulars.

---

## 7. Known Issues & Limitations
- **Browser compatibility for Local Processor:** Initial release supports **Google Chrome** (via Private Network Access) connecting to `http://127.0.0.1:8765`. Safari blocks `https://` -> `http://127.0.0.1` loopback requests without local HTTPS certificates (`mkcert`), which was deferred for a future phase.
- **Legacy formats:** `.doc` requires the MacBook Local Processor (`/usr/bin/textutil` on macOS). Legacy binary `.ppt` is rejected cleanly; export to `.pptx` or `.pdf` first.
- Live Gemini test showed `gemini-3.8-flash` and `gemini-4-hydrogen` returning temporary `503 UNAVAILABLE` high-demand errors; `GeminiAIEngine` falls back cleanly to `gemini-3.5-flash-lite` with `HttpOptions(timeout=20000)`.
- macOS Python 3.13 requires `certifi` SSL bundle (`SSL_CERT_FILE` set automatically in `config.py`).
- Live Neon PostgreSQL schema (all 14 tables) and Neon S3 round-trip verified against `muddy-smoke-15485439`.

## 8. Universal Self-Adapting Extractor & Neon UNNEST Performance Upgrade (v0.5.0 — 2026-12-11)
- **Universal Exam Seating Engine (`local_processor/app/structured_mappers.py` + `backend/app/services/deterministic_records.py`):** Replaced brittle `rows[0]` header assumption with banner metadata extraction (exam title, date, start/end time, subject name/code), dynamic header scanning (rows `0..15`), cross-page column/banner inheritance for headerless continuation pages, content-based column inference, SRN range expansion, `Count`-column self-audit warnings, near-miss SRN typo flagging (e.g. `255UUBECS1624` preserved as `low` confidence/`needs_review=True`), subject-code exclusion, and stateful plain-text room-block fallback.
- **Compact `TableLayoutMap` Fallback (`backend/app/models.py` + `ai_engine.py` + `admin.py` + `local_processor/app/ollama_helper.py`):** When Admin explicitly authorizes Cloud Gemini fallback (or opt-in local Ollama) on unseen exotic column layouts, only banner text + `<=12` sample rows (~300 tokens) are sent to infer a `TableLayoutMap` JSON schema; Python then maps all rows deterministically with zero row hallucination. Cloud `/reprocess` and `/gemini-fallback` also reuse `extracted_tables` saved in Neon DB.
- **Neon PostgreSQL `UNNEST` Bulk Inserts (`backend/app/db.py`):** Replaced 12 sequential `cur.executemany` paths (`timetable_entries`, `exam_seating_entries`, `academic_calendar_entries`, `university_records`, `document_chunks`) with single-roundtrip `_bulk_insert_unnest` array inserts. Verified live save of 1,722 exam seating entries + 5 chunks across remote TLS to Neon Singapore in ~1.33s (`UNNEST_DB_SAVE_MS: 1329.4ms`).
- **Admin Dashboard Pagination & Filters (`frontend/src/components/AdminDashboard.tsx`):** Added 40-row pagination, SRN/subject/room search filter, room filter dropdown, flagged-only filter, and Exam Name, Subject/Code, End Time, and Section/Block columns.

---

## 9. Universal Document Intelligence System + 4-Layer Hybrid Student Search (v0.6.0 — 2026-12-11)
- **Database Schema Upgrade (`backend/app/db.py`, 16 tables total in Neon `muddy-smoke-15485439`):**
  - Extended `uploaded_documents` with `description`, `department`, `semester`, `section`, `academic_year`, `effective_date`, `mismatch_warning`, `structured_payload` (`JSONB`), `approved_by`, `approved_at`, `archived_at`.
  - Extended `university_records` with `academic_year` and `entities` (`JSONB`).
  - Added SRN-locked `student_records` table + `idx_student_records_srn_active` for per-student private fee, attendance, and marks records (strictly queried by authenticated student SRN and excluded from public `document_chunks`).
  - Added `document_search_index` (`TSVECTOR` + GIN FTS + active scope index) and enabled PostgreSQL `pg_trgm` extension + trigram GIN indexes (`idx_doc_search_trgm`, `idx_doc_chunks_trgm`, `idx_univ_records_trgm`).
  - Added lifecycle repository methods: `approve_document`, `archive_document`, `get_active_student_records_for_srn`, `get_published_search_catalog`, and upgraded `search_universal_context` (4-layer weighted FTS + `pg_trgm` + category/scope boost).
- **Universal Extractor & Dual Verification (`backend/app/services/universal_intelligence.py` & `local_processor/app/universal_intelligence.py`):**
  - Implemented `analyze_title_vs_content` (flags title/description vs actual content mismatches as `needs_review`), `extract_document_scope_and_entities`, `extract_universal_structured_payloads` (`proctor_directory`, `faculty_info`/`faculty_directory`, `exam_document`, `fee_rules`, and private SRN `student_records`), fact-only `generate_search_questions`, and `build_recommended_template_bytes` (`xlsx`/`docx`).
  - Preserved full multi-row Excel `full_tables` in `local_processor/app/extractor.py` beyond the 80-row JSONB preview slice, and prevented bare SRN tokens in non-seating documents from triggering false `exam_seating` classification.
- **4-Layer Student Search & Strict IST Date/Privacy Isolation (`domain_guard.py`, `schedule_engine.py`, `chat_service.py`, `ai_engine.py`):**
  - Added typo/shorthand normalization (`tomor`/`tmrw`, `tdy`, `syllbus`, `procter`) + dynamic timetable subject acronym expansion, pre-DB greeting skip, auto-learned topic cues from published documents (with temporal stopword guard), IST date-filtered exam seating (`today ia seating` vs `tomor ia seatng`) and calendar holiday lookups, zero-token Proctor/Faculty/SRN-private fast paths, and IST-date + SRN-safe TTL caching.
- **Unified Admin Document Management (`admin.py`, `AdminDashboard.tsx`, `api.ts`, `types.ts`, `localProcessor.ts`):**
  - Added `GET /api/admin/template?format=xlsx|docx`, `POST /api/admin/documents/{doc_id}/approve`, `POST /api/admin/documents/{doc_id}/archive`, and `POST /api/admin/documents/{doc_id}/replace`.
  - Consolidated Admin Dashboard tabs into ONE `Document Management` workspace featuring unified Upload + Optional Templates + Category Filter Library + Review Drawer (mismatch banner, editable scope metadata, Private SRN Locker table, Entities preview, and Editable Search Variations).
- **Option C1 Dynamic Auto-Enrich & Generic Table Engine (v0.6.1–v0.6.2 — 2026-12-11):**
  - Added `Case 4` generic arbitrary table row extractor + header/relationship search question synthesis (`universal_intelligence.py`), open `snake_case` `DocCategory` slugs (`models.py`, `types.ts`, `admin.py`), and `_maybe_auto_enrich_universal_document` (`admin.py`, `ai_engine.py`) so unseen public documents (Bus Routes, Hostel Rules, Scholarships) automatically receive dynamic category slugs, structured summaries, and 6–15 natural student search variations via compact Gemini Flash-Lite previews while keeping `timetable`, `exam_seating`, and SRN-locked `student_records` 100% out of Gemini and failing gracefully back to Python.
  - Upgraded `get_published_search_catalog` (`db.py`), `_detect_doc_category_hints`, and `_try_private_student_records_fast_path` (`chat_service.py`) so newly published dynamic categories auto-learn category priority boosts and any future per-SRN personal sheet (e.g. Bus Pass, Library Fines) answers dynamically at `0` AI cost.
- **Future-Proof Universal Pipeline, Zero-PII Auto-Enrich & Personal Isolation (v0.6.3):**
  - Fixed personal student record routing in `chat_service.py` (`_filter_matching_student_records`, `_try_private_student_records_fast_path`, and `answer_question` `universal_ctx["student_records"]` attachment + relevance-aware `asks_for_doc_facts` check excluding empty `search_hits`-only false triggers) so asking about an unpublished topic (e.g. `"Hey my result"`, `"What is my library fine?"`) returns an honest unavailable reply (`0` AI calls) and never falls back to unrelated `Proctor` rows.
  - Enabled header-only PII-free Gemini Flash-Lite auto-enrichment (`header_only_pii_safe=True` in `build_compact_ai_preview`, `_maybe_auto_enrich_universal_document` in `admin.py`) on future unseen SRN documents classified as `unclassified`, scrubbing every student SRN/mark/amount while passing only Title, Description, non-PII legends, and column headers.
  - Added wrapped/multiline SRN recovery (`re.sub(r"[\s/]+", "", ...)` alongside line-join `' / '` handling in `universal_intelligence.py`), dynamic column-header search question generation (`generate_search_questions`), and direct **`Publish Live`** / **`Approve (Hold)`** buttons in `AdminDashboard.tsx`.
  - Updated automated test coverage (`local_processor`: 5 tests passing; `backend`: 20 tests passing; live Neon verification read-only confirmed for `3 sem result`, `Proctor`, and unpublished topics).
- **Extract → Search Questions & Store → Answer Pipeline Upgrade (v0.7.0 — 2026-12-11):**
  - **Extraction (`universal_intelligence.py`, `admin.py`, `extractor.py`):** Added 2-row stacked header merging (`_merge_stacked_headers`), 1-row and multi-row 2-column Key–Value info-box extraction (`_is_key_value_two_col_table`), structured bullet/deadline/fee/rule prose fact extraction (`_extract_prose_and_relationship_facts`), removed table skip when column maps are empty so arbitrary tables always parse, prevented `"attendance verification"` false classification on notices, raised `extracted_tables` cap to `50`, and pre-assigned record UUIDs.
  - **Linked Search Questions & 2-Stage Neon Retrieval (`db.py`, `universal_intelligence.py`, `admin.py`):** Raised search question capacity (`120` → `250`), added synonym-rich question synthesis (`_synthesize_natural_questions_for_record`, `_expand_column_synonyms`), linked both deterministic and AI-enriched search questions directly via `target_record_id` (and returned `target_record_id` in `get_document_detail`), added `search_vector TSVECTOR` + `idx_univ_records_fts` GIN index on `university_records`, and wired 2-stage search retrieval so matched search questions directly pull exact target records and winning document chunks.
  - **Complete Personal Records & Focused AI Answers (`chat_service.py`, `ai_engine.py`):** Removed `[:8]` personal-record column truncation (supporting up to `30` columns cleanly with query-matched fields sorted first), added Section D 0-token lookup for Key–Value & bullet/deadline rules, separated `_GENERIC_QUERY_STOPWORDS` from `_PERSONAL_TOPIC_STOPWORDS` so public contact/venue questions never hijack private Proctor records, and trimmed irrelevant `timetable_summary`/`exam_seating_summary` bloat from unrelated Gemini prompts.
  - **Verification:** `local_processor` (6/6 passed), `backend` (21/21 passed), `frontend` TypeScript + Vite build clean, live Neon schema check & sample `Campus Innovation Day Notice` E2E test passed cleanly (and temporary sample cleaned up).
- **Verified Main Checkpoint (`CHECKPOINT_TIMETABLE_IMAGE_TEST.md` — 2026-12-11):**
  - End-to-end live verification with camera photo `WhatsApp Image 2026-12-11 at 22.05.04.jpeg` (`CSE 04 TIMETABLE`, `CSE · Sem 3 · CSE04`): offline Mac Apple Vision OCR (`1,776` chars, `73.9%` conf, `2.7s`, `$0`) detected scope cleanly & requested Gemini confirmation; approved `gemini-3.5-flash-lite` extracted `29 / 29` verified timetable slots (`$0.018337` one-time); student queries (`today classes`, `tomorrow classes` -> Saturday empty, `monday first class`, `What is my next class?`) all answered accurately from Neon DB at `0` AI tokens. Full telemetry and records archived in `CHECKPOINT_TIMETABLE_IMAGE_TEST.md`.

- **Completed v0.8.0 (Universal Auto Rule Cards + Paired Search + Zero-Hardcoding Lookup Engine):**
  - Added non-destructive `rule_spec JSONB NOT NULL DEFAULT '{}'::jsonb` column to `document_search_index` (`backend/app/db.py`, `models.py`, `frontend/src/types.ts`) so every generated search question automatically stores its matching Rule Card payload.
  - Upgraded `generate_search_questions` (`backend/app/services/universal_intelligence.py` & `local_processor/app/universal_intelligence.py`) to build Auto Rule Cards for ALL document types (Key–Value boxes, prose rules, Proctor/Faculty/Exam docs, multi-column tables like Bus Routes, Academic Calendar events, AND Timetable per-section/subject/faculty/room/acronyms like `AI`, `COA`, `CN`), and fixed `admin.py` so Admin-approved Gemini fallback on timetable/exam-seating images/PDFs also generates full Search Questions & Auto Rule Cards (`4 -> 54` for `CSE 04 TIMETABLE`).
  - Consolidated hardcoded per-topic lookup checks inside `backend/app/services/chat_service.py` into **one Unified Auto Rule Card Engine**, keeping only the 4 generic core capabilities (Domain/Typo Guard with `"tommor"`/`"claess"`, IST Timetable Clock Engine, Private SRN Locker, and Academic Calendar Date Calculator). Factual queries across any uploaded file now return `Choice A` formatted cards at `0` AI tokens, while open-ended synthesis (`summarize`/`explain`/`compare`) and study notes route cleanly to Gemini.
  - Verified all automated suites after final edits (`backend`: `22/22` passed; `local_processor`: `6/6` passed; `frontend`: `tsc -b && vite build` succeeded), applied safe Neon schema migration, refreshed live `CSE 04 TIMETABLE` to `54` active Rule Cards, and verified 8 live Neon student queries at `used_ai=False`.
- **V1 Final Freeze & Complete PDF Checkpoint (2026-12-11):**
  - Updated [CHECKPOINT_TIMETABLE_IMAGE_TEST.md](CHECKPOINT_TIMETABLE_IMAGE_TEST.md) with full `v0.8.0` live results (`54` active Search Questions + Auto Rule Cards on `CSE 04 TIMETABLE`, `9` verified `0`-token Q&As, `22/22` backend tests, `6/6` local_processor tests) plus the beginner-friendly End-to-End Architecture & Exam Timetable Process Guide.
  - Generated 7-page print-ready PDF report at `Saptha_AI_V1_Complete_Checkpoint.pdf`.
  - **V1 Status:** Locked & verified; ready to begin **V2** planning after next week.
