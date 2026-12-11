"""Application configuration, university branch/section catalogs, and SRN rules."""

from __future__ import annotations

import os
import re
from functools import lru_cache

import certifi
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ensure outbound HTTPS calls (Firebase JWKS, Gemini API, Neon) use certifi bundle on macOS/Linux.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())


BRANCH_OPTIONS: list[dict[str, str]] = [
    {"code": "CSE", "label": "Computer Science & Engineering (CSE)", "section_prefix": "CSE"},
    {"code": "CSE (AI & ML)", "label": "CSE - Artificial Intelligence & Machine Learning (AIML)", "section_prefix": "CSEAIML"},
    {"code": "CSE (AI & DS)", "label": "CSE - Artificial Intelligence & Data Science (AIDS)", "section_prefix": "CSEAIDS"},
    {"code": "CSE (AI)", "label": "CSE - Artificial Intelligence (AI)", "section_prefix": "CSEAI"},
    {"code": "CSE (DS)", "label": "CSE - Data Science (DS)", "section_prefix": "CSEDS"},
    {"code": "ISE", "label": "Information Science & Engineering (ISE)", "section_prefix": "ISE"},
    {"code": "ECE", "label": "Electronics & Communication Engineering (ECE)", "section_prefix": "ECE"},
    {"code": "EEE", "label": "Electrical & Electronics Engineering (EEE)", "section_prefix": "EEE"},
    {"code": "ME", "label": "Mechanical Engineering (ME)", "section_prefix": "MECH"},
    {"code": "CE", "label": "Civil Engineering (CE)", "section_prefix": "CIVIL"},
    {"code": "BCA", "label": "Bachelor of Computer Applications (BCA)", "section_prefix": "BCA"},
    {"code": "MCA", "label": "Master of Computer Applications (MCA)", "section_prefix": "MCA"},
    {"code": "M.Tech", "label": "Master of Technology (M.Tech)", "section_prefix": "MTECH"},
]

MAX_SECTIONS_PER_BRANCH: int = 35
SEMESTER_OPTIONS: list[int] = [1, 2, 3, 4, 5, 6, 7, 8]

UNIVERSAL_DOC_CATEGORIES: list[dict[str, str]] = [
    {"code": "timetable", "label": "Class Timetable"},
    {"code": "exam_seating", "label": "Exam Seating"},
    {"code": "exam_timetable", "label": "Exam Timetable"},
    {"code": "exam_document", "label": "Examination Document / Instructions"},
    {"code": "proctor_directory", "label": "Proctor Directory"},
    {"code": "academic_calendar", "label": "Academic Calendar"},
    {"code": "university_notice", "label": "University Notice"},
    {"code": "circular", "label": "Student Circular"},
    {"code": "fee_rules", "label": "Fees & Financial Circular"},
    {"code": "subject_notes", "label": "Subject Notes"},
    {"code": "question_bank", "label": "Question Bank"},
    {"code": "assignment", "label": "Assignment"},
    {"code": "syllabus", "label": "Syllabus"},
    {"code": "attendance", "label": "Attendance Document"},
    {"code": "faculty_info", "label": "Faculty Directory & Info"},
    {"code": "rules", "label": "University Rules & Regulations"},
    {"code": "unclassified", "label": "General / Unclassified Document"},
]

BRANCH_SECTION_PREFIXES: dict[str, str] = {
    b["code"]: b["section_prefix"] for b in BRANCH_OPTIONS
}

SECTIONS_BY_BRANCH: dict[str, list[str]] = {
    b["code"]: [f"{b['section_prefix']}{i:02d}" for i in range(1, MAX_SECTIONS_PER_BRANCH + 1)]
    for b in BRANCH_OPTIONS
}

SECTION_OPTIONS: list[str] = [
    sec for b in BRANCH_OPTIONS for sec in SECTIONS_BY_BRANCH[b["code"]]
]

_BRANCH_ALIAS_MAP: dict[str, str] = {
    "cse": "CSE",
    "cs": "CSE",
    "computer science": "CSE",
    "computer science and engineering": "CSE",
    "computer science & engineering": "CSE",
    "aiml": "CSE (AI & ML)",
    "ai&ml": "CSE (AI & ML)",
    "ai & ml": "CSE (AI & ML)",
    "cse aiml": "CSE (AI & ML)",
    "cse (aiml)": "CSE (AI & ML)",
    "cse (ai & ml)": "CSE (AI & ML)",
    "cse - aiml": "CSE (AI & ML)",
    "artificial intelligence and machine learning": "CSE (AI & ML)",
    "aids": "CSE (AI & DS)",
    "ai&ds": "CSE (AI & DS)",
    "ai & ds": "CSE (AI & DS)",
    "cse aids": "CSE (AI & DS)",
    "cse (aids)": "CSE (AI & DS)",
    "cse (ai & ds)": "CSE (AI & DS)",
    "cse - aids": "CSE (AI & DS)",
    "artificial intelligence and data science": "CSE (AI & DS)",
    "ai": "CSE (AI)",
    "cse ai": "CSE (AI)",
    "cse (ai)": "CSE (AI)",
    "artificial intelligence": "CSE (AI)",
    "ds": "CSE (DS)",
    "cse ds": "CSE (DS)",
    "cse (ds)": "CSE (DS)",
    "cse (data science)": "CSE (DS)",
    "data science": "CSE (DS)",
    "ise": "ISE",
    "information science": "ISE",
    "information science and engineering": "ISE",
    "ece": "ECE",
    "electronics and communication": "ECE",
    "electronics and communication engineering": "ECE",
    "eee": "EEE",
    "electrical and electronics": "EEE",
    "electrical and electronics engineering": "EEE",
    "me": "ME",
    "mechanical": "ME",
    "mechanical engineering": "ME",
    "ce": "CE",
    "civil": "CE",
    "civil engineering": "CE",
    "bca": "BCA",
    "mca": "MCA",
    "mtech": "M.Tech",
    "m.tech": "M.Tech",
}


class Settings(BaseSettings):
    """Runtime settings loaded strictly from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = ""
    gemini_api_key: str = ""
    gemini_use_vertexai: bool = False
    gemini_extraction_model: str = "gemini-3.5-flash-lite"
    gemini_chat_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: str = "gemini-3.7-flash,gemini-3.6-flash,gemini-3.1-flash-lite"
    gemini_timeout_ms: int = 20000
    firebase_project_id: str = "saptha-ai-snpsu"
    firebase_service_account_json: str = ""
    admin_email_allowlist: str = "bhimanna2006@gmail.com"
    allowed_origins: str = "http://localhost:5173,https://saptha-ai-snpsu.web.app,https://saptha-ai-snpsu.firebaseapp.com"
    app_timezone: str = "Asia/Kolkata"
    max_upload_mb: int = 10
    srn_regex: str = r"^\d{2}SUU[A-Z]{2,8}\d{3,4}$"
    environment: str = "development"
    usd_to_inr_rate: float = 93.0
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_endpoint_url_s3: str = ""
    aws_region: str = "ap-southeast-1"
    s3_bucket_name: str = "saptha-ai-docs"

    @property
    def has_s3_storage(self) -> bool:
        """Return True when Neon / S3-compatible private object storage is configured."""
        return bool(
            self.aws_access_key_id.strip()
            and self.aws_secret_access_key.strip()
            and self.aws_endpoint_url_s3.strip()
            and self.s3_bucket_name.strip()
        )

    @property
    def admin_emails(self) -> set[str]:
        """Return lowercase set of authorized admin email addresses."""
        return {e.strip().lower() for e in self.admin_email_allowlist.split(",") if e.strip()}

    @property
    def cors_origins(self) -> list[str]:
        """Return allowed CORS origin strings."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        """Return max allowed upload size in bytes."""
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def canonicalize_branch(raw: str | None) -> str:
    """Map branch variations (e.g. 'AIML', 'CSE - AI & ML') to a canonical branch code."""
    if not raw:
        return ""
    cleaned = re.sub(r"\s+", " ", raw.strip())
    key = cleaned.lower()
    if key in _BRANCH_ALIAS_MAP:
        return _BRANCH_ALIAS_MAP[key]
    # Normalize punctuation like "CSE - AI & DS" -> "cse ai ds"
    compact = re.sub(r"[\s\-–—()&]+", " ", key).strip()
    compact_map = {
        "cse ai ml": "CSE (AI & ML)",
        "cse aiml": "CSE (AI & ML)",
        "cse ai ds": "CSE (AI & DS)",
        "cse aids": "CSE (AI & DS)",
        "cse data science": "CSE (DS)",
        "cse ds": "CSE (DS)",
        "cse ai": "CSE (AI)",
    }
    if compact in compact_map:
        return compact_map[compact]
    for opt in BRANCH_OPTIONS:
        if opt["code"].lower() == key or opt["label"].lower() == key:
            return opt["code"]
    return cleaned.upper() if len(cleaned) <= 6 else cleaned


def get_sections_for_branch(branch: str | None) -> list[str]:
    """Return valid section codes (01-35) for a canonical branch."""
    canonical = canonicalize_branch(branch)
    return SECTIONS_BY_BRANCH.get(canonical, [])


def canonicalize_section(raw: str | None, branch: str | None = None) -> str:
    """Normalize section strings such as '3CSE04', 'cse-1', 'civil002', or '01' into e.g. 'CSE04' or 'CIVIL02'."""
    if not raw:
        return ""
    cleaned = re.sub(r"^(sec(tion)?[\s.:_-]*)", "", raw.strip(), flags=re.IGNORECASE)
    compact = re.sub(r"[\s._-]+", "", cleaned).upper()
    # Strip optional leading semester digit on SNPSU codes like 3CSE04 -> CSE04 or 5AIML01 -> AIML01
    compact = re.sub(r"^[1-8](?=[A-Z]{2,})", "", compact)

    # Pure numeric section (e.g. '1' or '02') paired with a known branch -> prefix + 2-digit number.
    if compact.isdigit() and branch:
        num = int(compact)
        prefix = BRANCH_SECTION_PREFIXES.get(canonicalize_branch(branch))
        if prefix and 1 <= num <= MAX_SECTIONS_PER_BRANCH:
            return f"{prefix}{num:02d}"

    # Prefix + digits (handles extra leading zeros like CIVIL002 -> CIVIL02, CE02 -> CIVIL02, ME02 -> MECH02).
    m = re.match(r"^([A-Z]+?)0*(\d{1,3})$", compact)
    if m:
        raw_prefix, num_str = m.groups()
        num = int(num_str)
        prefix_aliases = {
            "CE": "CIVIL",
            "CIVIL": "CIVIL",
            "ME": "MECH",
            "MECH": "MECH",
            "AIML": "CSEAIML",
            "CSEAIML": "CSEAIML",
            "AIDS": "CSEAIDS",
            "CSEAIDS": "CSEAIDS",
            "AI": "CSEAI",
            "CSEAI": "CSEAI",
            "DS": "CSEDS",
            "CSEDS": "CSEDS",
            "MTECH": "MTECH",
        }
        mapped_prefix = prefix_aliases.get(raw_prefix, raw_prefix)
        if branch:
            branch_prefix = BRANCH_SECTION_PREFIXES.get(canonicalize_branch(branch))
            if branch_prefix and mapped_prefix == branch_prefix and 1 <= num <= MAX_SECTIONS_PER_BRANCH:
                return f"{branch_prefix}{num:02d}"
        if 1 <= num <= MAX_SECTIONS_PER_BRANCH:
            return f"{mapped_prefix}{num:02d}"

    return compact


def validate_and_normalize_srn(raw_srn: str, srn_regex: str) -> tuple[str, int | None]:
    """Validate an SRN against configurable regex and return (normalized_srn, admission_year)."""
    normalized = re.sub(r"\s+", "", raw_srn or "").upper()
    if not normalized:
        raise ValueError("SRN is required.")
    if not re.match(srn_regex, normalized):
        raise ValueError(
            "Invalid SRN format. Expected university pattern like 25SUUBECS0210 or 24SUUBEADS142."
        )
    year_match = re.match(r"^(\d{2})", normalized)
    admission_year = 2000 + int(year_match.group(1)) if year_match else None
    return normalized, admission_year
