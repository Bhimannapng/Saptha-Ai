"""Configuration, canonical academic rules, and ephemeral pairing token persistence."""

from __future__ import annotations

import json
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


MAX_SECTIONS_PER_BRANCH = 35
BRANCH_OPTIONS = [
    {"code": "CSE", "section_prefix": "CSE"},
    {"code": "CSE (AI & ML)", "section_prefix": "CSEAIML"},
    {"code": "CSE (AI & DS)", "section_prefix": "CSEAIDS"},
    {"code": "CSE (AI)", "section_prefix": "CSEAI"},
    {"code": "CSE (DS)", "section_prefix": "CSEDS"},
    {"code": "ISE", "section_prefix": "ISE"},
    {"code": "ECE", "section_prefix": "ECE"},
    {"code": "EEE", "section_prefix": "EEE"},
    {"code": "ME", "section_prefix": "MECH"},
    {"code": "CE", "section_prefix": "CIVIL"},
    {"code": "BCA", "section_prefix": "BCA"},
    {"code": "MCA", "section_prefix": "MCA"},
    {"code": "M.Tech", "section_prefix": "MTECH"},
]

BRANCH_SECTION_PREFIXES = {b["code"]: b["section_prefix"] for b in BRANCH_OPTIONS}

_BRANCH_ALIAS_MAP = {
    "cse": "CSE",
    "cs": "CSE",
    "computer science": "CSE",
    "computer science and engineering": "CSE",
    "computer science & engineering": "CSE",
    "aiml": "CSE (AI & ML)",
    "ai&ml": "CSE (AI & ML)",
    "ai & ml": "CSE (AI & ML)",
    "cse (ai & ml)": "CSE (AI & ML)",
    "aids": "CSE (AI & DS)",
    "ai&ds": "CSE (AI & DS)",
    "ai & ds": "CSE (AI & DS)",
    "cse (ai & ds)": "CSE (AI & DS)",
    "ai": "CSE (AI)",
    "cse (ai)": "CSE (AI)",
    "ds": "CSE (DS)",
    "cse (ds)": "CSE (DS)",
    "ise": "ISE",
    "ece": "ECE",
    "eee": "EEE",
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


class LocalSettings(BaseSettings):
    """Settings loaded cleanly from local_processor/.env or environment."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8765
    firebase_project_id: str = "saptha-ai-snpsu"
    admin_email_allowlist: str = "bhimanna2006@gmail.com"
    allowed_origins: str = (
        "https://saptha-ai-snpsu.web.app,"
        "https://saptha-ai-snpsu.firebaseapp.com,"
        "http://localhost:5173,"
        "http://127.0.0.1:5173"
    )
    max_upload_mb: int = 25
    srn_regex: str = r"^\d{2}SUU[A-Z]{2,8}\d{3,4}$"
    pairing_token: str = ""
    prefer_apple_vision_ocr: bool = True
    local_ollama_enabled: bool = False
    local_ollama_model: str = "qwen2.5:1.5b"
    local_ollama_url: str = "http://127.0.0.1:11434"
    gemini_api_key: str = ""
    gemini_fallback_model: str = "gemini-3.5-flash-lite"

    @property
    def admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_email_allowlist.split(",") if e.strip()}

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def init_or_load_pairing_token(override: str = "") -> str:
    """Create or load an ephemeral local session pairing token stored with 0600 permissions."""
    if override.strip():
        return override.strip()
    state_dir = Path.home() / ".saptha-local"
    state_dir.mkdir(mode=0o700, exist_ok=True)
    token_file = state_dir / "session.json"
    token = secrets.token_urlsafe(24)
    token_file.write_text(json.dumps({"pairing_token": token}), encoding="utf-8")
    os.chmod(token_file, 0o600)
    return token


@lru_cache
def get_local_settings() -> LocalSettings:
    return LocalSettings()


def canonicalize_branch(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"\s+", " ", raw.strip())
    key = cleaned.lower()
    if key in _BRANCH_ALIAS_MAP:
        return _BRANCH_ALIAS_MAP[key]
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
    return cleaned.upper() if len(cleaned) <= 6 else cleaned


def canonicalize_section(raw: str | None, branch: str | None = None) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"^(sec(tion)?[\s.:_-]*)", "", raw.strip(), flags=re.IGNORECASE)
    compact = re.sub(r"[\s._-]+", "", cleaned).upper()
    compact = re.sub(r"^[1-8](?=[A-Z]{2,})", "", compact)

    if compact.isdigit() and branch:
        num = int(compact)
        prefix = BRANCH_SECTION_PREFIXES.get(canonicalize_branch(branch))
        if prefix and 1 <= num <= MAX_SECTIONS_PER_BRANCH:
            return f"{prefix}{num:02d}"

    m = re.match(r"^([A-Z]+?)0*(\d{1,3})$", compact)
    if m:
        raw_prefix, num_str = m.groups()
        num = int(num_str)
        aliases = {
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
        mapped = aliases.get(raw_prefix, raw_prefix)
        if 1 <= num <= MAX_SECTIONS_PER_BRANCH:
            return f"{mapped}{num:02d}"
    return compact
