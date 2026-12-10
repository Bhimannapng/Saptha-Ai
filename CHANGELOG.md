# Changelog

All notable changes to **Saptha AI** are documented in this file.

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
