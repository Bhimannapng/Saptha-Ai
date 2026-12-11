# Saptha AI

**One University. One Intelligence.**  
An intelligent university-specific AI platform for **Sapthagiri NPS University (SNPSU), Bengaluru**.

---

## Live URLs (V1 Free Tier)
- **Frontend PWA (Firebase Hosting):** https://saptha-ai-snpsu.web.app
- **Backend API (Render Free):** https://saptha-ai-backend.onrender.com (`GET /api/health`)

## Key Features (V1)
- **Role-Based Google Login (Firebase Authentication):** Separate Student & Admin sign-in flows verified server-side via Firebase ID tokens and an explicit backend admin email allowlist (`ADMIN_EMAIL_ALLOWLIST`).
- **Mandatory Student Profile Setup:** Collects Full Name, Branch (including CSE, AIML, AIDS, AI, DS, ECE, EEE, ME, CE, BCA, MCA, M.Tech), Semester (1–8), Branch-Linked Section (`01`–`35`, e.g., `CSE01`–`CSE35`, `CSEAI01`–`CSEAI35`, `CIVIL01`–`CIVIL35`), and validated SRN (e.g., `25SUUBECS0210`) before allowing access.
- **Ask Saptha AI (Student Assistant):** Clean, mobile-first Installable PWA grounded in the student's branch, semester, section, and SRN with `Asia/Kolkata` time awareness, zero-token university domain guard & category-boost auto-learning from live published docs, typo/shorthand normalization (`tmrw`, `tdy`, `syllbus`, `procter`), strict IST date-filtered exam seating & calendar queries, zero-token Proctor/Faculty directory lookups, dynamic SRN-locked private student record retrieval for any personal sheet (`student_records`), and 4-layer `pg_trgm` fuzzy + weighted FTS Neon search.
- **Unified Admin Document Management & Local-First Mac Processing:** Single Document Management workspace with Title + optional Description + automatic dynamic category detection + optional downloadable `.xlsx`/`.docx` recommended templates + full Approve / Publish / Replace / Archive lifecycle. Supports PDF, Word (`.docx` & macOS `.doc`), Text (`.txt`), RTF (`.rtf`), Excel (`.xlsx`, `.xls`), CSV (`.csv`), PowerPoint (`.pptx`), and Images (`.png`, `.jpg`, `.jpeg`, `.webp`). On MacBook Air M1, the optional `local_processor/` runs PyMuPDF, `pdfplumber`, macOS **Apple Vision** + Homebrew **Tesseract 5** OCR, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, and `/usr/bin/textutil` at `₹0` AI cost. On both Cloud and Local ingest (`Option C1`), clean timetables, exam seating, and SRN-locked personal sheets parse 100% deterministically with zero Gemini calls, arbitrary tables convert generically by column header, unseen non-PII public documents auto-enrich with compact Gemini Flash-Lite previews (`generated_search_questions` + dynamic topic slug with graceful Python fallback), and scanned images wait safely in `awaiting_cloud_ai` until Admin explicitly authorizes **Cloud Gemini Fallback**. Legacy `.ppt` files are rejected cleanly with `.pptx`/`.pdf` guidance.
- **Exam Seating Intelligence:** SRN-exact seating lookup (`Room`, `Seat`, `Exam Date`, `Time`, `Subject`) with strict anti-hallucination guarantees and old-record archival.

---

## Tech Stack (₹0-First Architecture)
- **Frontend:** React 18 + TypeScript + Vite + Tailwind CSS v4 (Installable PWA) → **Firebase Hosting** (`saptha-ai-snpsu.web.app`)
- **Cloud Backend:** Python 3.13 + FastAPI (`google-genai`, `google-auth`, `psycopg`, `boto3`, `pypdf`, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, `striprtf`) → **Render Free** (`render.yaml`)
- **Local Admin Processor (`local_processor/`):** Python 3.13 + FastAPI running locally on Admin MacBook Air M1 (`127.0.0.1:8765`, idle RSS ~159 MB) using `pymupdf`, `pdfplumber`, `pandas`, `pyobjc-framework-Vision`, `pytesseract` (`tesseract 5.5.5`), `Pillow`, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, `/usr/bin/textutil`, and optional `Ollama` (`qwen2.5:1.5b`, disabled by default)
- **Database & Private Object Storage:** **Neon PostgreSQL** (16 tables including `student_records` & `document_search_index`, `pg_trgm` fuzzy + `TSVECTOR`/`GIN` FTS + `JSONB`) + **Neon Object Storage (S3)** private bucket (`saptha-ai-docs`, with legacy `BYTEA` fallback)
- **Auth:** **Firebase Authentication** (Spark Plan, Google Sign-In) + Dual-Auth Ephemeral Pairing Token (`X-Local-Pairing-Token`) for local processing
- **AI Engine:** **Gemini API** (`gemini-3.5-flash-lite` primary with explicit opt-in cloud fallback only + Zero-Token Deterministic Fast Paths)

---

## Local Setup

### 1. Backend
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill DATABASE_URL, GEMINI_API_KEY, FIREBASE_PROJECT_ID, ADMIN_EMAIL_ALLOWLIST in .env
uvicorn app.main:app --reload --port 8000
```

Run backend tests:
```bash
cd backend
.venv/bin/pytest -v
```

### 2. Local Admin Processor (Admin MacBook M1 only — Students never install this)

1. Install Tesseract OCR on macOS via Homebrew:
```bash
brew install tesseract
```
2. Create virtualenv & install Python dependencies (Apple Vision + PyMuPDF + Office + OCR):
```bash
cd local_processor
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env  # Optional (Ollama remains disabled by default)
```
3. Start & stop commands (loopback `127.0.0.1:8765` only — prints the per-session pairing token to paste into Chrome Admin Dashboard):
```bash
./local_processor/start_local_processor.sh
./local_processor/stop_local_processor.sh
```
4. Run local processor unit tests:
```bash
cd local_processor
.venv/bin/pytest -v
```
5. Optional Ollama small model (`qwen2.5:1.5b`, disabled by default to save 8 GB RAM):
If desired later, install Ollama manually, pull `qwen2.5:1.5b`, and set `LOCAL_OLLAMA_ENABLED=true` in `local_processor/.env`. Leave disabled for minimal RAM/battery footprint.

**Local Security & Browser Notes:**
- Use **Google Chrome** to pair the hosted Admin Dashboard (`https://saptha-ai-snpsu.web.app`) with `http://127.0.0.1:8765` (Chrome Private Network Access headers are enforced alongside strict `Origin` checks, HMAC pairing token verification, Firebase Admin JWT verification for `bhimanna2006@gmail.com`, file magic-byte checks, and RAM-only extraction with automatic cleanup).
- **Troubleshooting:** If Chrome shows the local processor offline, run `./local_processor/start_local_processor.sh` in Terminal and click **Check Status**, then paste the printed pairing token. Even when your Mac is switched off, the online student app keeps serving all published schedules, seating, calendars, and documents 24/7.

### 3. Frontend
```bash
cd frontend
npm install
cp .env.example .env
# Set VITE_API_BASE_URL and VITE_FIREBASE_* in .env
npm run dev
```

Build production PWA:
```bash
cd frontend
npm run build
```

---

## Environment Variables

### Backend (`backend/.env`)
- `DATABASE_URL` — Neon PostgreSQL connection string (`sslmode=require`)
- `GEMINI_API_KEY` — Google Gemini API key (backend only, never in frontend!)
- `GEMINI_USE_VERTEXAI` — `false` (default for Google AI Studio keys)
- `GEMINI_EXTRACTION_MODEL` — Default `gemini-3.5-flash-lite`
- `GEMINI_CHAT_MODEL` — Default `gemini-3.5-flash-lite`
- `GEMINI_TIMEOUT_MS` — Default `20000` (20s HTTP timeout per Gemini call)
- `FIREBASE_PROJECT_ID` — `saptha-ai-snpsu`
- `ADMIN_EMAIL_ALLOWLIST` — Comma-separated authorized admin emails (`bhimanna2006@gmail.com`)
- `ALLOWED_ORIGINS` — Frontend origin URLs for CORS
- `APP_TIMEZONE` — `Asia/Kolkata`
- `MAX_UPLOAD_MB` — `10`
- `SRN_REGEX` — `^\d{2}SUU[A-Z]{2,8}\d{3,4}$`
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `S3_BUCKET_NAME` — Neon Object Storage private S3 bucket credentials (backend/Render only)

### Local Processor (`local_processor/.env`)
- `LOCAL_HOST` — `127.0.0.1`
- `LOCAL_PORT` — `8765`
- `ADMIN_EMAIL_ALLOWLIST` — `bhimanna2006@gmail.com`
- `ALLOWED_ORIGINS` — `http://localhost:5173,https://saptha-ai-snpsu.web.app,https://saptha-ai-snpsu.firebaseapp.com`
- `LOCAL_OLLAMA_ENABLED` — `false` (default; optional `qwen2.5:1.5b`)

### Frontend (`frontend/.env` / `.env.production`)
- `VITE_API_BASE_URL` — Backend FastAPI base URL (`http://localhost:8000` locally, Render HTTPS URL in production)
- `VITE_FIREBASE_API_KEY`
- `VITE_FIREBASE_AUTH_DOMAIN`
- `VITE_FIREBASE_PROJECT_ID`
- `VITE_FIREBASE_APP_ID`

---

## Deployment Instructions (₹0 Free Tier)
1. **Firebase Auth:** Enable **Google** sign-in in Firebase Console (`saptha-ai-snpsu` → Authentication → Sign-in method) and ensure `saptha-ai-snpsu.web.app` is listed under Authorized domains.
2. **Neon PostgreSQL:** Create a free Neon project at `console.neon.tech` and copy the `DATABASE_URL` (`?sslmode=require`).
3. **Render Free Backend:** Push repository to GitHub → in Render Dashboard choose **New → Blueprint** using `render.yaml` → set secret env vars `DATABASE_URL` and `GEMINI_API_KEY` → deploy and copy the `https://*.onrender.com` URL.
4. **Firebase Hosting Frontend:** Create `frontend/.env.production` with `VITE_API_BASE_URL=https://<your-render-service>.onrender.com`, run `cd frontend && npm run build`, then run `firebase deploy --only hosting --project saptha-ai-snpsu`.

---

## Performance & Universal Extraction Highlights
- **Zero-Token Self-Adapting Parser:** Dynamically inspects banner metadata, variable header rows (`0..15`), headerless continuation pages, merged rooms, SRN ranges, and `Count` audits across PDF, XLSX/XLS, and CSV without per-file code changes.
- **Compact ~300-Token `TableLayoutMap` Fallback:** For exotic layouts when Admin explicitly triggers Cloud Gemini fallback (or opt-in local Ollama), AI identifies column indices only while Python parses all rows deterministically.
- **Single-Roundtrip `UNNEST` Persistence:** Batch inserts across timetable, exam seating, calendar, universal records, and document chunks run via PostgreSQL `UNNEST(...)` array binds (~1.3s for 1,722 seating rows over remote TLS).
- **Zero-PII Auto-Enrich & Strict Personal Isolation:** Unseen SRN tables automatically support header-only Gemini topic classification & column-header search question generation with all SRN rows scrubbed, while student queries isolate topics strictly (`_filter_matching_student_records`) and never fall back to unrelated personal records when a document is unpublished.
- **2-Stage Search Questions, Prose Facts & Full-Column Answers (`v0.7.0`):** Extracts 2-line merged headers, 2-column Key–Value info boxes, and prose/bullet deadlines & rules into structured records; links generated search questions (`250` max/doc) directly via `target_record_id` to retrieve exact records and chunks; answers Key–Value & rule lookups in `0` AI tokens; renders wide personal sheets (`>8` columns) completely without truncation; and scopes Gemini context only to relevant timetable/exam data.
- **Universal Auto Rule Cards & Unified Answer Engine (`v0.8.0`):** Every uploaded document (including Admin-approved Gemini timetable photos and multi-column tables) automatically generates structured `rule_spec` cards paired with natural Search Questions and subject initialisms (`AI`, `COA`, `CN`, `DBMS`, `DS`). One unified zero-hardcoding Rule Card matcher handles factual questions across any future topic at `₹0` AI cost (`Choice A`) while reserving Gemini for open-ended reasoning (`summarize`, `explain`, `compare`).
- **Paginated Admin Review & Document Management UI:** 40-row pagination, SRN/subject/room search, room filter dropdown, flagged-only filter, mismatch warnings, editable scope metadata, Private SRN Locker table, editable search variations (`document_search_index`), direct **`Publish Live`** / **`Approve (Hold)`** workflow actions, and optional template downloaders.
- **Verified V1 Checkpoint Report & PDF:** See `CHECKPOINT_TIMETABLE_IMAGE_TEST.md` (and downloadable 7-page `Saptha_AI_V1_Complete_Checkpoint.pdf`) for full live image-timetable E2E test records, extracted slots, `0`-token student Q&A outputs, and the complete plain-English Exam Timetable workflow guide.
