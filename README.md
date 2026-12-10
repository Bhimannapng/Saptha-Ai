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
- **Ask Saptha AI (Student Assistant):** Clean, mobile-first Installable PWA grounded in the student's branch, semester, section, and SRN with `Asia/Kolkata` time awareness, zero-token university domain guard, instant deterministic DB queries (next/current/first/last class, clock-time slots like `11 AM`, weekly timetable, exam seat), and universal FTS/JSONB document retrieval.
- **Universal Document Intelligence & Admin Dashboard:** Accepts PDF, Word (`.docx`), Text (`.txt`), RTF (`.rtf`), Excel (`.xlsx`, `.xls`), CSV (`.csv`), PowerPoint (`.pptx`), and Images (`.png`, `.jpg`, `.jpeg`, `.webp`). Parses SNPSU multi-section Excel timetables deterministically with zero Gemini calls, provides auto-classification across 14 academic categories, SHA-256 duplicate protection, chunk preview with page/slide/sheet/row traceability, paginated draft review, and atomic version publishing.
- **Exam Seating Intelligence:** SRN-exact seating lookup (`Room`, `Seat`, `Exam Date`, `Time`, `Subject`) with strict anti-hallucination guarantees and old-record archival.

---

## Tech Stack (₹0-First Architecture)
- **Frontend:** React 18 + TypeScript + Vite + Tailwind CSS v4 (Installable PWA) → **Firebase Hosting** (`saptha-ai-snpsu.web.app`)
- **Backend:** Python 3.13 + FastAPI (`google-genai`, `google-auth`, `psycopg`, `pypdf`, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, `striprtf`) → **Render Free** (`render.yaml`)
- **Database & V1 Private Document Storage:** **Neon PostgreSQL** (Free Tier with `TSVECTOR` + `GIN` search index & `JSONB` universal records)
- **Auth:** **Firebase Authentication** (Spark Plan, Google Sign-In)
- **AI Engine:** **Gemini API** (`gemini-3.5-flash-lite` primary with strict `HttpOptions` timeout + fallback chain + Zero-Token Deterministic Excel Parser & Fast Paths)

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

### 2. Frontend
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
