# Saptha AI — Verified V1 Main Checkpoint & Complete Architecture Guide

- **Date:** 2026-12-11 (`Asia/Kolkata`)
- **Version / Milestone:** **V1 Complete (`v0.8.0`)** — commit base `9c95d41` (Universal Auto Rule Cards + Paired Search Questions + Local-First Hybrid Engine)
- **Live App URL:** https://saptha-ai-snpsu.web.app
- **Live Backend Health:** https://saptha-ai-backend.onrender.com/api/health
- **Institution:** Sapthagiri NPS University (SNPSU), Bengaluru
- **Admin Test Upload:** Camera photo of Excel timetable (`WhatsApp Image 2026-12-11 at 22.05.04.jpeg`)
- **Database Status:** Saved & Published Live in Neon PostgreSQL (`muddy-smoke-15485439`) + Original file stored privately in Neon Object Storage (`saptha-ai-docs`)
- **Next Phase:** V1 frozen and verified — ready to move to **V2** after next week.

---

## 1. Live Image Timetable Upload — Step-by-Step Process Record (Simple Words)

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
   - Total one-time extraction cost: **`$0.018337`** (~₹1.55 worth of free-tier quota), `3` minor informational notes (`LIBRARY`, `SPORTS`, `PWM` have no course code), and **0 errors**.
5. **Admin Review & Live Publish (`is_active = TRUE`):**
   After you clicked **Publish**, version `v1` of `CSE 04 TIMETABLE` became live in Neon PostgreSQL for `CSE · Sem 3 · CSE04`.
6. **Upgraded in `v0.8.0` — Auto Rule Cards + Subject Acronyms (`4 → 54` Rules):**
   In `v0.8.0`, both the backend fallback pipeline and this live published `CSE 04 TIMETABLE` were upgraded so Gemini timetable uploads automatically generate **Search Questions paired with structured Auto Rule Cards** (`rule_spec`) — growing `CSE 04 TIMETABLE` from `4` basic cues to **`54` active Search Questions & Auto Rule Cards** with zero changes to its `29` verified timetable slots. Plus `"tommor"` → `"tomorrow"` and `"claess"` → `"classes"` were added to the typo fixer so misspelled timetable queries also run at **₹0 AI tokens**.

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
| Status | `published` (`29` timetable slots, `54` active Search Questions + Auto Rule Cards) |

### Processing & AI Usage Jobs (`document_processing_jobs` & `ai_usage_logs`)
| Stage | Model / Engine | Input Tokens | Output Tokens | Est. Cost (USD) | Latency | Status |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Offline Mac OCR | `local_mac (apple_vision)` | 0 | 0 | `$0.000000` | 2,702 ms | `completed` |
| Approved Image OCR | `gemini-3.5-flash-lite` (`ocr_jpeg`) | 1,174 | 1,031 | `$0.002930` | 9,182 ms | `completed` |
| Approved Timetable Structurer | `gemini-3.5-flash-lite` (`extract_timetable`) | 2,391 | 5,876 | `$0.015407` | 14,235 ms | `completed` |
| **Document Total (One-Time)** | — | **3,565** | **6,907** | **`$0.018337`** | — | **Published (`29` rows, `54` rules)** |

---

## 3. All 29 Extracted Timetable Records (`CSE · Sem 3 · CSE04`)

Verified **29 / 29 scheduled slots** against the uploaded Excel screen photo (`Tea Break` 11:00–11:15 and `Lunch Break` 1:15–2:15 cleanly excluded, empty Thursday 3:10–5:00 / Monday–Wednesday 4:05–5:00 slots omitted, and Saturday/Sunday free).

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

## 4. Saved Search Questions & Auto Rule Cards (`document_search_index` — 54 rows)

Upgraded from `4` basic placeholder cues in `v0.7.0` to **`54` active Search Questions + Auto Rule Cards (`rule_spec`)** in `v0.8.0`:

- **2 Section Clock Cues (`timetable_clock`):**
  - `What is my timetable for CSE04?`
  - `What classes does CSE04 have today and tomorrow?`
- **52 Subject Auto Rule Cards (`when` / `where` / `who` / `code` across all CSE04 subjects & labs, plus automatic subject acronyms `ai`, `coa`, `cn`, `ds`, `dsl`, `dbms`, `dbmsl`, `oop`, `oopl`, `psm`, `cle`, `pwm`):**
  - Sample verified cards saved in Neon:
    - `When do I have Artificial Intelligence class?` (`intent=when`)
    - `Which classroom is Artificial Intelligence in?` (`intent=where`)
    - `Who teaches Artificial Intelligence?` (`intent=who`, keywords include `ai`)
    - `What is the subject code for Artificial Intelligence?` (`intent=code`)
    - `When do I have Computer Networks class?` (`intent=when`)
    - `Which classroom is Computer Networks in?` (`intent=where`)
    - Same auto-generated pattern across all subjects, labs, faculties, rooms, and course codes for `CSE04`.

---

## 5. Verified Live Student Question & Answer Output (`v0.8.0`, `25SUUBECS0210` · `CSE · Sem 3 · CSE04`)

All queries below were tested live against Neon PostgreSQL after the `v0.8.0` update (`0` Gemini tokens spent, `used_ai=False`):

1. **Question:** `"tommor claess"` (`used_ai=False`, `source=university_records`)
   > You have no classes scheduled on **Saturday** on your published timetable.

2. **Question:** `"today classes"` (`used_ai=False`, `source=university_records`)
   > **Today (Friday) Classes** (CSE · Sem 3 · CSE04):
   > - 9:00 AM – 10:00 AM: **Probability and Statistical Methods** (A604) — Mr Yogesh V
   > - 10:00 AM – 11:00 AM: **Computer Networks** (A604) — Dr Asha PN
   > - 11:15 AM – 1:15 PM: **Data Base Management Systems Lab** (A523) — Mohankumar H M (B1) / Madhushree R (B2)
   > - 2:15 PM – 3:10 PM: **Data Structures** (A607) — Sujatha D H
   > - 3:10 PM – 4:05 PM: **Artificial Intelligence** (A607) — Rachana R
   > - 4:05 PM – 5:00 PM: **Proctor Ward Meeting** (A604) — Dr. B Vani (P1), Tara B.N(P2)

3. **Question:** `"monday first class"` (`used_ai=False`, `source=university_records`)
   > **First class** on **Monday**:
   > **Subject:** Computer Organization and Architecture (`25BECSE304`) · **Time:** 9:00 AM – 10:00 AM · **Classroom:** A601 · **Faculty:** B.Parkavi

4. **Question:** `"What is my next class?"` (`used_ai=False`, `source=university_records`)
   > Your next class (Monday, 14 Dec): **Computer Organization and Architecture (`25BECSE304`)**, **9:00 AM – 10:00 AM**, **A601**, **B.Parkavi**

5. **Question:** `"Who teaches Artificial Intelligence?"` (`used_ai=False`, `source=university_records`)
   > **Artificial Intelligence** (`25BECSE307`) for **CSE04** is taught by **Rachana R**.
   > - **Classroom:** A603, A607
   > - **Class Timings:** Wed 09:00-10:00 (A603), Thu 14:15-15:10 (A607), Fri 15:10-16:05 (A607)

6. **Question:** `"Who teaches AI?"` (`used_ai=False`, `source=university_records`)
   > **Artificial Intelligence** (`25BECSE307`) for **CSE04** is taught by **Rachana R**.
   > - **Classroom:** A603, A607
   > - **Class Timings:** Wed 09:00-10:00 (A603), Thu 14:15-15:10 (A607), Fri 15:10-16:05 (A607)

7. **Question:** `"Which classroom is COA in?"` (`used_ai=False`, `source=university_records`)
   > **Computer Organization and Architecture** (`25BECSE304`) for **CSE04** is held in **A601, A604, A607**.
   > - **Faculty:** B.Parkavi
   > - **Class Timings:** Mon 09:00-10:00 (A601), Wed 12:15-13:15 (A604), Thu 09:00-10:00 (A607)

8. **Question:** `"When do I have Computer Networks?"` (`used_ai=False`, `source=university_records`)
   > **Computer Networks** (`25BECSE306`) Schedule (`CSE04`):
   > - **Faculty:** Dr Asha PN
   > - **Classroom:** A601, A607, A604
   > - **Class Timings:** Mon 10:00-11:00 (A601), Tue 12:15-13:15 (A607), Fri 10:00-11:00 (A604)

9. **Question:** `"What is the subject code for Data Structures?"` (`used_ai=False`, `source=university_records`)
   > The course code for **Data Structures** (`CSE04`) is **25BECSE303**.
   > - **Faculty:** Sujatha D H · **Classroom:** A607 · **Class Timings:** Tue 14:15-15:10 (A607), Thu 10:00-11:00 (A607), Fri 14:15-15:10 (A607)

### V1 Automated Verification Summary (Final)
- **Backend Test Suite:** `22 / 22 passed` (`backend/.venv/bin/pytest -v`)
- **Local Mac Processor Test Suite:** `6 / 6 passed` (`local_processor/.venv/bin/pytest -v`)
- **Frontend Production Build:** `tsc -b && vite build` succeeded cleanly

---

## 6. Complete App Working Explained in Simple Words (How `if/else` Rules & Search Questions Work Together — Exam Timetable Example)

### Who Does What in Saptha AI? (The 4 Workers)
Think of Saptha AI like a small college office with 4 workers:
1. **The Website (`https://saptha-ai-snpsu.web.app` — React PWA):** What you and students see on phone or laptop. It only displays screens, buttons, uploads, and answers — it **never** holds database passwords or Gemini API keys.
2. **Your MacBook Helper (`local_processor`, optional & private):** Runs on your Mac when Chrome is open and paired. It reads PDFs, Excel, Word, or images using free local tools (`PyMuPDF`, `openpyxl`, Apple Vision OCR, Tesseract) so you don't pay cloud AI costs for normal files.
3. **The Cloud Brain / Backend (FastAPI on Render):** Checks Google Login (Firebase), protects admin-only actions (`bhimanna2006@gmail.com`), runs the Search Questions + Auto Rule Card Engine, and talks to Gemini **only when truly needed**.
4. **The Filing Cabinet (Neon PostgreSQL + Neon S3 Storage):** Stores the original uploaded files privately in S3, and keeps all extracted rows, Search Questions, Rule Cards, and student profiles safely in PostgreSQL — working **24/7 even when your MacBook is turned off**.

### Part A — What Happens When You Upload an Exam Timetable?
Suppose you upload **"Sem 3 CIE / End-Sem Exam Timetable Dec 2026"**:
1. **Security & Original File Backup:** The backend verifies you are the authorised admin, checks the file format/size to block corrupted or unsafe files, stores the original file privately in Neon Object Storage (S3), and creates a **Draft** (`is_active = FALSE`) invisible to students.
2. **Reading the Document (Free Local Tools First, Gemini Only If Approved):** Digital Excel/Word/PDF files are read locally with Python at **₹0 AI cost**. Photos or scanned PDFs are read locally with Apple Vision / Tesseract OCR first; if a tricky grid needs semantic layout reading, it waits at **`Awaiting Cloud AI`** until you explicitly click **Use Cloud Gemini Fallback** (`gemini-3.5-flash-lite`). It also checks if the title agrees with the document content.
3. **Splitting Data + Auto-Generating Search Questions & Auto Rule Cards Together:** Every extracted row (e.g., `Subject: Data Structures (25BECSE303) | Exam Date: 2026-12-18 | Time: 09:30 AM – 12:30 PM | Rule: Bring Hall Ticket & ID Card`) is saved alongside two paired helpers in `document_search_index`:
   - **Search Questions (Index / Labels):** *"When is the Data Structures examination?"*, *"What are the exam instructions and dates for Data Structures?"*, plus invisible keywords & short forms (`ds`, `25becse303`, `exam`, `date`).
   - **Auto Rule Card (`rule_spec`):** Stores the question intent (`when` / `rules`), branch/semester scope (`CSE · Sem 3`), and ready-to-display verified facts + source reference so factual questions never need to pay Gemini.
4. **Admin Review & Publish Live:** Nothing goes to students until you review and click **Publish Live** (`is_active = TRUE`), which automatically archives older superseded versions of the same scope.

### Part B — What Happens When a Student Asks a Question? (4 Checkpoints)

```text
Student asks a question
   │
   ▼
[Checkpoint 1: Typo Fixer + Topic Guard (if/else)]
   ├─ Fixes typos ("tommor" -> "tomorrow", "claess" -> "classes", "exm" -> "exam")
   ├─ Greeting ("hi") or Cricket/Weather? ──► Quick polite reply (0 DB, ₹0 AI)
   │
   ▼
[Checkpoint 2: Live Calculators (3 general if/else engines)]
   ├─ Live class time? ("next class", "today classes", "monday first class")
   │     ──► Timetable Clock Engine calculates IST day/time in DB (₹0 AI)
   ├─ Exam room/bench? ("Where is my exam seat?")
   │     ──► Exam Seating Engine checks student's exact SRN + IST date (₹0 AI)
   ├─ Personal fees/marks/attendance?
   │     ──► Private SRN Locker checks ONLY that student's SRN (₹0 AI)
   │
   ▼
[Checkpoint 3: Search Questions + Auto Rule Card Engine (ANY uploaded document)]
   ├─ 1. Search Questions find the top matching index cards for Branch/Sem/Section
   ├─ 2. Unified Rule Card Engine runs smart if/else checks on those Rule Cards:
   │       • Student asked to "summarize" / "explain" / "compare"? ──► Checkpoint 4
   │       • Two active published documents conflict?             ──► Checkpoint 4
   │       • Student's topic words + requested fact cleanly match the Rule Card?
   │            └─► YES: Formats a clean Choice A answer card immediately! (₹0 AI)
   │
   ▼
[Checkpoint 4: Gemini AI Fallback (Only When Needed)]
   └─ Receives ONLY the small relevant paragraphs/records (never whole files!)
      and writes a clear grounded reply with source document citations.
```

### Real-Life Exam Timetable Examples
1. **"When is my DS exam?"** → Checkpoint 1 passes → Checkpoint 2 sees it's not class clock / seat number → **Search Questions** match `"ds"` + `"exam"` to *"When is the Data Structures examination?"* → **Auto Rule Card** verifies date/time facts exist → returns exact date & timing card at **₹0 AI**.
2. **"What are the exam instructions?"** → **Search Questions** match exam instruction card → **Auto Rule Card** returns verified rules (`"Bring Hall Ticket & ID Card"`) at **₹0 AI**.
3. **"Where is my DS exam seat tomorrow?"** → **Checkpoint 2 (Live Seating `if/else`)** matches `"tomorrow"` (IST) + the student's saved `SRN` → returns exact Room & Seat (or says unavailable — never guesses).
4. **"Summarize all rules and compare gap days between my exams"** → Rule Engine detects `"summarize"` / `"compare"` → sends **only** the small retrieved exam records to **Gemini (`gemini-3.5-flash-lite`)** to summarize clearly.

### Summary in One Line: Which Tool Does What?
- **`if/else` Rules (General Engines):** Handle live time, dates, typos, student SRN/section privacy locks, and checking whether a Rule Card genuinely answers what the student asked.
- **Search Questions:** Smart bookmarks generated automatically on every upload so Saptha AI finds the right record even with synonyms, short forms (`DS`, `AI`, `COA`), or different phrasing.
- **Auto Rule Cards (`rule_spec`):** Sit inside those bookmarks so factual lookups from **any future file** return clean answers immediately for **₹0**.
- **Gemini AI:** Stays on standby as the backup reader and summarizer — used only for tricky photo grids (when you approve it) or open-ended reasoning (`summarize`, `explain`, `compare`).
