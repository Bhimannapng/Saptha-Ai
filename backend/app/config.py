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
    {"code": "CSE", "label": "Computer Science & Engineering (CSE)"},
    {"code": "CSE (AI & ML)", "label": "CSE - Artificial Intelligence & Machine Learning (AIML)"},
    {"code": "CSE (AI & DS)", "label": "CSE - Artificial Intelligence & Data Science (AIDS)"},
    {"code": "CSE (AI)", "label": "CSE - Artificial Intelligence (AI)"},
    {"code": "CSE (DS)", "label": "CSE - Data Science (DS)"},
    {"code": "ISE", "label": "Information Science & Engineering (ISE)"},
    {"code": "ECE", "label": "Electronics & Communication Engineering (ECE)"},
    {"code": "EEE", "label": "Electrical & Electronics Engineering (EEE)"},
    {"code": "ME", "label": "Mechanical Engineering (ME)"},
    {"code": "CE", "label": "Civil Engineering (CE)"},
    {"code": "BCA", "label": "Bachelor of Computer Applications (BCA)"},
    {"code": "MCA", "label": "Master of Computer Applications (MCA)"},
    {"code": "M.Tech", "label": "Master of Technology (M.Tech)"},
]

SEMESTER_OPTIONS: list[int] = [1, 2, 3, 4, 5, 6, 7, 8]
SECTION_OPTIONS: list[str] = ["A", "B", "C", "D", "E", "F"]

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
    gemini_extraction_model: str = "gemini-3.8-flash"
    gemini_chat_model: str = "gemini-3.5-flash-lite"
    firebase_project_id: str = "saptha-ai-snpsu"
    firebase_service_account_json: str = ""
    admin_email_allowlist: str = "bhimanna2006@gmail.com"
    allowed_origins: str = "http://localhost:5173,https://saptha-ai-snpsu.web.app,https://saptha-ai-snpsu.firebaseapp.com"
    app_timezone: str = "Asia/Kolkata"
    max_upload_mb: int = 10
    srn_regex: str = r"^\d{2}SUU[A-Z]{2,8}\d{3,4}$"
    environment: str = "development"
    usd_to_inr_rate: float = 93.0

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


def canonicalize_section(raw: str | None) -> str:
    """Normalize section strings such as 'Sec A' or 'a' into 'A'."""
    if not raw:
        return ""
    cleaned = re.sub(r"^(sec(tion)?[\s.:_-]*)", "", raw.strip(), flags=re.IGNORECASE)
    return cleaned.strip().upper()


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
