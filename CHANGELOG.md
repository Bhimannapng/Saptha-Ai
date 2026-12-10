# Changelog

All notable changes to **Saptha AI** are documented in this file.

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
