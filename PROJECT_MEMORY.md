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
- **AI Engine (Hybrid):** `google-genai` SDK (`vertexai=False`):
  - Primary extraction model: `gemini-3.8-flash`, automatic retry + fallback to `gemini-3.5-flash-lite` on 429/503 spikes.
  - Primary student Q&A model: `gemini-3.5-flash-lite` + deterministic `Asia/Kolkata` Python schedule engine + Zero-Token Fast Path.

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

---

## 5. Database Structure
1. `users` — Firebase UID, email, role (`student` | `admin`), timestamps.
2. `student_profiles` — `full_name`, `branch`, `semester`, `section`, `srn` (unique), `admission_year`.
3. `uploaded_documents` — metadata, `doc_category`, `sha256_hash`, `status`, `error_message`.
4. `document_files` — `BYTEA` original bytes isolated from metadata queries.
5. `document_versions` — versioned publication pointer (`is_active`).
6. `document_processing_jobs` — model used, token counts, estimated cost, flagged count, warnings.
7. `timetable_entries` — `branch`, `semester`, `section`, `day_of_week`, `subject_name`, `subject_code`, `start_time`, `end_time`, `classroom`, `faculty`, review flags, `is_active`.
8. `exam_seating_entries` — `exam_name`, `exam_date`, `start_time`, `end_time`, `srn`, `student_name`, `subject_name`, `room_number`, `seat_number`, `block_or_floor`, review flags, `is_active`.
9. `ai_usage_logs` — per-call model, token usage, estimated USD cost, latency.
10. `admin_audit_logs` — admin action audit trail.
11. `system_config` — configurable SRN regex, valid branches/semesters/sections.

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
