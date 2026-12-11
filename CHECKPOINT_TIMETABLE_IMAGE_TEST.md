# Saptha AI — Verified Main Checkpoint Report (Image Timetable E2E Test)

- **Date:** 2026-12-11 (`Asia/Kolkata`)
- **Branch / Base Build:** `main` (`v0.7.0` — commit `69b31ba`)
- **Live App URL:** https://saptha-ai-snpsu.web.app
- **Live Backend Health:** https://saptha-ai-backend.onrender.com/api/health
- **Admin Upload Tested:** Camera photo of Excel timetable (`WhatsApp Image 2026-12-11 at 22.05.04.jpeg`)
- **Database Status:** Saved & Published Live in Neon PostgreSQL (`muddy-smoke-15485439`) + Original image stored privately in Neon Object Storage (`saptha-ai-docs`)

---

## 1. Full Step-by-Step Process Analysis (In Simple Words)

1. **Upload on MacBook (Offline First — ₹0):**
   When you uploaded the WhatsApp photo of the Excel timetable in the Admin Dashboard, Chrome sent it to your local MacBook processor (`127.0.0.1:8765`) first instead of calling paid AI blindly.
2. **Offline Reading via Apple Vision OCR (`2.70s`, `₹0`):**
   Apple Vision read **1,776 characters** of text directly from the photo at **73.9% average confidence** and automatically extracted:
   - Category: `timetable` (`high` confidence)
   - Department: `CSE`
   - Semester: `3` (`Semester : III`)
   - Section: `CSE04` (`Section: 3CSE04`)
   - Academic Year: `2026-2027`, Effective Date: `2026-09-07`
3. **Why It Asked Permission Before Calling Gemini:**
   Because a camera `.jpeg` photo is a flat picture (not real Excel cells), the offline Python reader cannot safely guess which word sits under which hour column (`9:00–10:00`, `11:15–12:15`, etc.) or merge split batches (`B1` vs `B2`) reliably without risking mistakes. Following your strict **Zero Auto-Gemini** cost rule, it stopped and asked for your explicit approval first.
4. **Approved Cloud Gemini Fallback (`14.2s` extract + `9.2s` OCR = 1 time only):**
   Once you approved Gemini:
   - `ocr_jpeg` (`gemini-3.5-flash-lite`) read the exact visual grid (`1,174` input / `1,031` output tokens, est. `$0.00293`).
   - `extract_timetable` (`gemini-3.5-flash-lite`) converted the whole grid + bottom *Course Allocation* table into **29 structured database slots** (`2,391` input / `5,876` output tokens, est. `$0.015407`), filling in full course names, subject codes, batch splits (`B1`/`B2`), rooms (`A601`, `A607`, `A305`, `A910`, `A605`, `A925`, `A523`, `A603`, `A604`), and faculty names.
   - Total one-time extraction cost: **`$0.018337`** (~₹1.55 worth of free-tier quota), `3` minor informational notes (for `LIBRARY`, `SPORTS`, `PWM` having no course code), and **0 errors**.
5. **Admin Review & Live Publish (`is_active = TRUE`):**
   After you clicked **Approve / Publish**, version `v1` of `CSE 04 TIMETABLE` became live in Neon PostgreSQL for `CSE · Sem 3 · CSE04`.
6. **Student Questions Answered at ₹0 AI Cost:**
   - Asking **`today classes`** (Friday IST) queried Neon directly and returned all **6 Friday slots** cleanly (`0` AI tokens).
   - Asking **`tomorrow classes`** checked **Saturday** on `CSE04`, found 0 scheduled classes, and clearly told the student there are no classes on Saturday (`0` AI tokens; note: typo `"tommor claess"` used Gemini fallback safely because `"tommor"` wasn't in our shorthand typo map yet).
   - Asking **`monday first class`** looked up Day `0` (Monday), sorted by start time, and returned the exact first class: **Computer Organization and Architecture (`25BECSE304`) at 9:00 AM – 10:00 AM in A601 with B.Parkavi** (`0` AI tokens).

---

## 2. Live Database Telemetry & Processing Records

### Document Metadata (`uploaded_documents` & `document_versions`)
| Field | Recorded Value |
| :--- | :--- |
| Document ID | `724ebd38-56b1-4ffe-86a8-d0c22c9d0611` |
| Version ID | `166cf59e-6e64-4318-98a8-8e105ba5dd73` (`v1`, `is_active = True`) |
| Title | `CSE 04 TIMETABLE` |
| Original Filename | `WhatsApp Image 2026-12-11 at 22.05.04.jpeg` (`jpeg`, `310,086` bytes) |
| Category | `timetable` (`high` confidence) |
| Scope Detected | `CSE` · `Semester 3` · `CSE04` (`2026-2027`, w.e.f `2026-09-07`) |
| Processing Source | `local_mac` (`apple_vision`, `1,776` chars, `73.9%` conf, `2,702 ms`) → approved `gemini-3.5-flash-lite` |
| Original File Storage | Private Neon Object Storage (`neon_s3` bucket `saptha-ai-docs`) |
| Status | `published` (`published_at: 2026-12-11 17:05:29 UTC`) |

### Processing & AI Usage Jobs (`document_processing_jobs` & `ai_usage_logs`)
| Stage | Model / Engine | Input Tokens | Output Tokens | Est. Cost (USD) | Latency | Status |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Offline Mac OCR | `local_mac (apple_vision)` | 0 | 0 | `$0.000000` | 2,702 ms | `completed` |
| Approved Image OCR | `gemini-3.5-flash-lite` (`ocr_jpeg`) | 1,174 | 1,031 | `$0.002930` | 9,182 ms | `completed` |
| Approved Timetable Structurer | `gemini-3.5-flash-lite` (`extract_timetable`) | 2,391 | 5,876 | `$0.015407` | 14,235 ms | `completed` |
| **Document Total** | — | **3,565** | **6,907** | **`$0.018337`** | — | **Published (`29` rows)** |

---

## 3. All 29 Extracted Timetable Records (`CSE · Sem 3 · CSE04`)

Verified **29 / 29 scheduled slots** against the uploaded Excel screen photo (including `Tea Break` 11:00–11:15 and `Lunch Break` 1:15–2:15 cleanly excluded, empty Thursday 3:10–5:00 / Monday–Wednesday 4:05–5:00 slots omitted, and Saturday/Sunday free).

| Day | Time | Subject | Code | Room | Faculty | Verification vs. Photo |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Mon | 9:00 AM – 10:00 AM | Computer Organization and Architecture | `25BECSE304` | `A601` | `B.Parkavi` | Exact match |
| Mon | 10:00 AM – 11:00 AM | Computer Networks | `25BECSE306` | `A601` | `Dr Asha PN` | Exact match |
| Mon | 11:15 AM – 12:15 PM | Object Oriented Programming | `25BECSE302` | `A601` | `Suresh J` | Exact match |
| Mon | 12:15 PM – 1:15 PM | Data Base Management Systems | `25BECSE305` | `A601` | `Mohankumar H M` | Exact match |
| Mon | 2:15 PM – 3:10 PM | Cyber Laws and Ethics | `25BECSE308` | `A601` | `SURESH J` | Exact match |
| Mon | 3:10 PM – 4:05 PM | LIBRARY | — | `A601` | — | Exact match |
| Tue | 9:00 AM – 11:00 AM | Object Oriented Programming Lab | `25BECSE302` | `A305` | `Suresh J (B1)` | Exact match (`B1`) |
| Tue | 9:00 AM – 11:00 AM | Data Structures Lab | `25BECSE303` | `A910` | `Sajeevan K (B2)` | Exact match (`B2`) |
| Tue | 11:15 AM – 12:15 PM | Data Base Management Systems | `25BECSE305` | `A607` | `Mohankumar H M` | Exact match |
| Tue | 12:15 PM – 1:15 PM | Computer Networks | `25BECSE306` | `A607` | `Dr Asha PN` | Exact match |
| Tue | 2:15 PM – 3:10 PM | Data Structures | `25BECSE303` | `A607` | `Sujatha D H` | Exact match |
| Tue | 3:10 PM – 4:05 PM | SPORTS | — | `A601` | — | Exact match (`A607/A601` allocation) |
| Wed | 9:00 AM – 10:00 AM | Artificial Intelligence | `25BECSE307` | `A603` | `Rachana R` | Exact match |
| Wed | 10:00 AM – 11:00 AM | Probability and Statistical Methods | `25BECSE301` | `A603` | `Mr Yogesh V` | Exact match |
| Wed | 11:15 AM – 12:15 PM | Object Oriented Programming | `25BECSE302` | `A604` | `Suresh J` | Exact match |
| Wed | 12:15 PM – 1:15 PM | Computer Organization and Architecture | `25BECSE304` | `A604` | `B.Parkavi` | Exact match |
| Wed | 2:15 PM – 4:05 PM | Data Structures Lab | `25BECSE303` | `A605` | `Sujatha D H (B1)` | Exact match (`B1`) |
| Wed | 2:15 PM – 4:05 PM | Object Oriented Programming Lab | `25BECSE302` | `A925` | `Akshatha Rao M(B2)` | Exact match (`B2`) |
| Thu | 9:00 AM – 10:00 AM | Computer Organization and Architecture | `25BECSE304` | `A607` | `B.Parkavi` | Exact match |
| Thu | 10:00 AM – 11:00 AM | Data Structures | `25BECSE303` | `A607` | `Sujatha D H` | Exact match |
| Thu | 11:15 AM – 12:15 PM | Probability and Statistical Methods | `25BECSE301` | `A607` | `Mr Yogesh V` | Exact match |
| Thu | 12:15 PM – 1:15 PM | Data Base Management Systems | `25BECSE305` | `A607` | `Mohankumar H M` | Exact match |
| Thu | 2:15 PM – 3:10 PM | Artificial Intelligence | `25BECSE307` | `A607` | `Rachana R` | Exact match |
| Fri | 9:00 AM – 10:00 AM | Probability and Statistical Methods | `25BECSE301` | `A604` | `Mr Yogesh V` | Exact match |
| Fri | 10:00 AM – 11:00 AM | Computer Networks | `25BECSE306` | `A604` | `Dr Asha PN` | Exact match |
| Fri | 11:15 AM – 1:15 PM | Data Base Management Systems Lab | `25BECSE305` | `A523` | `Mohankumar H M (B1) / Madhushree R (B2)` | Exact match |
| Fri | 2:15 PM – 3:10 PM | Data Structures | `25BECSE303` | `A607` | `Sujatha D H` | Exact match |
| Fri | 3:10 PM – 4:05 PM | Artificial Intelligence | `25BECSE307` | `A607` | `Rachana R` | Exact match |
| Fri | 4:05 PM – 5:00 PM | Proctor Ward Meeting | — | `A604` | `Dr. B Vani (P1), Tara B.N(P2)` | Exact match |

---

## 4. Saved Search Questions (`document_search_index` — 4 rows)

1. `Show details from CSE 04 TIMETABLE` (`chunk`)
2. `Tell me about Image OCR in CSE 04 TIMETABLE` (`chunk`)
3. `What is the Section in CSE 04 TIMETABLE?` (`structured_record`)
4. `What is the Semester in CSE 04 TIMETABLE?` (`structured_record`)

*(Note for future improvement: when Cloud Gemini Fallback runs on a timetable photo, re-generating `generate_search_questions` after the 29 rows are saved would also populate subject-level search questions automatically instead of keeping only the 4 initial OCR-phase cues.)*

---

## 5. Verified Live Student Question & Answer Output (`25SUUBECS0210` · `CSE · Sem 3 · CSE04`)

Checked against live Neon PostgreSQL with `GEMINI_API_KEY` disabled (`0` AI tokens spent):

1. **Question:** `"today classes"` (`used_ai=False`, `source=university_records`)
   ```
   **Today (Friday) Classes** (CSE · Sem 3 · CSE04):
   - 9:00 AM – 10:00 AM: **Probability and Statistical Methods** (A604) — Mr Yogesh V
   - 10:00 AM – 11:00 AM: **Computer Networks** (A604) — Dr Asha PN
   - 11:15 AM – 1:15 PM: **Data Base Management Systems Lab** (A523) — Mohankumar H M (B1) / Madhushree R (B2)
   - 2:15 PM – 3:10 PM: **Data Structures** (A607) — Sujatha D H
   - 3:10 PM – 4:05 PM: **Artificial Intelligence** (A607) — Rachana R
   - 4:05 PM – 5:00 PM: **Proctor Ward Meeting** (A604) — Dr. B Vani (P1), Tara B.N(P2)
   ```

2. **Question:** `"tomorrow classes"` (`used_ai=False`, `source=university_records`)
   ```
   You have no classes scheduled on **Saturday** on your published timetable.
   ```

3. **Question:** `"monday first class"` (`used_ai=False`, `source=university_records`)
   ```
   **First class** on **Monday**:
   **Subject:** Computer Organization and Architecture (`25BECSE304`)
   **Time:** 9:00 AM – 10:00 AM
   **Classroom:** A601
   **Faculty:** B.Parkavi
   ```

4. **Question:** `"What is my next class?"` (`used_ai=False`, `source=university_records`)
   ```
   Your next class (Monday, 14 Dec):
   **Subject:** Computer Organization and Architecture (`25BECSE304`)
   **Time:** 9:00 AM – 10:00 AM
   **Classroom:** A601
   **Faculty:** B.Parkavi
   ```

*(Also tested `"tommor claess"` interactively on the live app: `"tommor"` wasn't in our shorthand typo fixer yet, so Gemini handled it smoothly and still returned Saturday has no classes—good candidate to add `"tommor"` → `"tomorrow"` and `"claess"` → `"classes"` in the next mini-update so even that spelling uses 0 AI tokens!)*
