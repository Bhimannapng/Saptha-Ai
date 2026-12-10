"""Unit tests for time normalization, SRN validation, branch aliases, and PDF/CSV parsing."""

from __future__ import annotations

import io

import pytest
from pypdf import PdfWriter

from app.config import (
    SECTIONS_BY_BRANCH,
    canonicalize_branch,
    canonicalize_section,
    get_sections_for_branch,
    validate_and_normalize_srn,
)
from app.services.ai_engine import estimate_cost_usd, normalize_hhmm
from app.services.file_parser import (
    DocumentParseError,
    DocumentValidationError,
    extract_csv_table,
    inspect_pdf_document,
    validate_upload_file,
)


def test_branch_and_section_canonicalization() -> None:
    assert canonicalize_branch("aiml") == "CSE (AI & ML)"
    assert canonicalize_branch("CSE - AI & DS") == "CSE (AI & DS)"
    assert canonicalize_branch("cse") == "CSE"

    assert len(get_sections_for_branch("CSE")) == 35
    assert get_sections_for_branch("CSE")[0] == "CSE01"
    assert get_sections_for_branch("CSE")[29] == "CSE30"
    assert get_sections_for_branch("CSE")[-1] == "CSE35"
    assert get_sections_for_branch("CSE (AI)")[0] == "CSEAI01"
    assert get_sections_for_branch("CE")[1] == "CIVIL02"
    assert len(SECTIONS_BY_BRANCH) == 13

    assert canonicalize_section("cse01") == "CSE01"
    assert canonicalize_section("3CSE04", branch="CSE") == "CSE04"
    assert canonicalize_section("cse-2") == "CSE02"
    assert canonicalize_section("01", branch="CSE") == "CSE01"
    assert canonicalize_section("civil002", branch="CE") == "CIVIL02"
    assert canonicalize_section("cseai02") == "CSEAI02"


def test_srn_validation_rules() -> None:
    pattern = r"^\d{2}SUU[A-Z]{2,8}\d{3,4}$"
    for valid in ("25SUUBECS0210", "24suubeads142", "24SUUBEAML025", "25 SUU BCA 0012"):
        norm, year = validate_and_normalize_srn(valid, pattern)
        assert norm.startswith(("24SUU", "25SUU"))
        assert year in (2024, 2025)

    for bad in ("", "123456", "25ABCBE001", "25SUUBECS12", "25SUUBECS012345"):
        with pytest.raises(ValueError):
            validate_and_normalize_srn(bad, pattern)


def test_time_normalization_and_cost() -> None:
    assert normalize_hhmm("9:30 AM") == "09:30"
    assert normalize_hhmm("2:15 PM") == "14:15"
    assert normalize_hhmm("14.05") == "14:05"
    assert normalize_hhmm("invalid") is None
    assert estimate_cost_usd("gemini-3.5-flash-lite", 1_000_000, 1_000_000) == 2.80


def test_csv_and_magic_byte_validation() -> None:
    csv_bytes = "SRN;Room;Seat\n25SUUBECS0210;LH-101;A1\n".encode("utf-8-sig")
    table = extract_csv_table(csv_bytes)
    assert "25SUUBECS0210" in table
    assert "LH-101" in table

    with pytest.raises(DocumentValidationError):
        validate_upload_file("malware.exe", b"MZ\x90\x00", 1024 * 1024)

    with pytest.raises(DocumentValidationError):
        validate_upload_file("huge.csv", b"a,b\n1,2", max_bytes=3)

    with pytest.raises(DocumentValidationError):
        validate_upload_file("binary.csv", b"a\x00b", 1024)

    with pytest.raises(DocumentValidationError):
        validate_upload_file("empty.pdf", b"", 1024)


def test_real_pdf_inspection_and_corrupt_handling() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    text, chunks, page_count, is_scanned = inspect_pdf_document(pdf_bytes)
    assert page_count == 1
    assert is_scanned is True  # blank page has < 40 chars text
    assert text == ""
    assert chunks == []

    with pytest.raises(DocumentParseError):
        inspect_pdf_document(b"%PDF-1.4 invalid corrupt body")

