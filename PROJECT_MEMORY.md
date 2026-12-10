# Saptha AI — Project Memory

Last Updated: 2026-12-10
Status: V1 Deployed Live & Verified (₹0 Free Tier)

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
- Follow analyse → recommend → approval → implement → test → document workflow.
- **Every time the user asks for an update:** inspect the codebase first, analyze the request, compare alternatives and propose better/more optimal/more secure ideas if available, wait for approval on material changes, then implement, test, and explain **Before vs After** changes cleanly.
- Explain technical decisions in clear, beginner-friendly English.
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
- **File Storage (V1):** Original PDF/Excel/CSV bytes stored privately in PostgreSQL `document_files` (`BYTEA`) behind `StorageService` (`backend/app/services/storage.py`).
- **AI Engine (Hybrid):** `google-genai` SDK (`vertexai=False`) with `HttpOptions(timeout=20000)`:
  - Primary model: `gemini-3.5-flash-lite` (fastest verified free-tier model; fallback chain: `gemini-3.7-flash` -> `gemini-3.6-flash` -> `gemini-3.1-flash-lite`).
  - Deterministic SNPSU Excel timetable extraction (`openpyxl`/`xlrd`) runs with **0 Gemini calls**; Gemini handles semantic/OCR/non-standard docs only.
  - Domain Guard + Zero-Token Fast Path handles greetings, off-topic rejections, next/current/first/last class, specific clock-time lookups (`11 AM`), weekly timetables, and exam seating strictly from PostgreSQL.
  - Universal Document Intelligence supports `.pdf`, `.docx`, `.txt`, `.rtf`, `.xlsx`, `.xls`, `.csv`, `.pptx`, `.png`, `.jpg`, `.jpeg`, `.webp` using pure-Python adapters + Gemini Vision OCR, storing chunks in `document_chunks` (`TSVECTOR` + `GIN`) and flexible structured rows in `university_records` (`JSONB`).

---

## 4. API Endpoints Implemented
- `GET /api/health` — Database check & IST timestamp
- `GET /api/auth/me?mode=student|admin` — Token verification, server-side RBAC, profile status & academic catalog
- `GET /api/student/profile` & `PUT /api/student/profile` — Profile lookup & forced setup (`full_name`, `branch`, `semester`, `section`, `srn`)
- `POST /api/student/ask` — Grounded Ask Saptha AI (Zero-Token Fast Path + `gemini-3.5-flash-lite`)
- `GET /api/student/timetable` & `GET /api/student/exam-seating` — Direct structured snapshots
- `GET /api/admin/documents` — Paginated document list (admin-only)
- `POST /api/admin/documents/upload` — Magic-byte validation, local parsing, Gemini structured extraction (admin-only)
- `POST /api/admin/documents/{doc_id}/reprocess` — Re-extract stored document (admin-only)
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
3. `uploaded_documents` — metadata, `doc_category`, `sha256_hash`, `status`, `error_message`.
4. `document_files` — `BYTEA` original bytes isolated from metadata queries.
5. `document_versions` — versioned publication pointer (`is_active`).
6. `document_processing_jobs` — model used, token counts, estimated cost, flagged count, warnings.
7. `timetable_entries` — `branch` (`MAX_SECTIONS_PER_BRANCH=35`), `semester`, `section` (`CSE01`–`CSE35`), `day_of_week`, `subject_name`, `subject_code`, `start_time`, `end_time`, `classroom`, `faculty`, `source_sheet`, `source_row`, `source_cell`, review flags, `is_active`.
8. `exam_seating_entries` — `exam_name`, `exam_date`, `start_time`, `end_time`, `srn`, `student_name`, `subject_name`, `room_number`, `seat_number`, `block_or_floor`, `source_sheet`, `source_row`, `source_cell`, review flags, `is_active`.
9. `document_chunks` — extracted page/slide/sheet/row chunks (`heading`, `chunk_text`, `TSVECTOR` + `GIN` index) with full source traceability.
10. `university_records` — flexible `JSONB` structured records (`record_type`, `title`, `branch`, `semester`, `section`, `event_date`, `details`, `summary_text`, source metadata) for notices, circulars, syllabi, calendars, assignments, rules, and faculty info.
11. `ai_usage_logs` — per-call model, token usage, estimated USD cost, latency.
12. `admin_audit_logs` — admin action audit trail.
13. `system_config` — configurable SRN regex, valid branches/semesters/sections (`01`–`35`), and universal doc categories.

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

### Next / Recommended User Check
- [ ] Sign in interactively on `https://saptha-ai-snpsu.web.app` as Admin (`bhimanna2006@gmail.com`) to upload your first real SNPSU Timetable / Exam Seating PDF, and as a Student to test live Google OAuth end-to-end.

---

## 7. Known Issues & Notes
- Live Gemini test showed `gemini-3.8-flash` and `gemini-4-hydrogen` returning temporary `503 UNAVAILABLE` high-demand errors; `GeminiAIEngine` automatically retried and fell back cleanly to `gemini-3.5-flash-lite` which succeeded with structured output.
- macOS Python 3.13 requires `certifi` SSL bundle (`SSL_CERT_FILE` set automatically in `app/config.py`).
- Live Neon PostgreSQL schema (all 11 tables) and CRUD operations verified against `muddy-smoke-15485439`; fast offline unit/API tests also run via `InMemoryRepo`.
