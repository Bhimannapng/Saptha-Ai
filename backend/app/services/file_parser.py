"""Safe document validation and local extraction for PDF, Excel (.xlsx), and CSV."""

from __future__ import annotations

import csv
import hashlib
import io
import zipfile
from dataclasses import dataclass
from typing import Literal

import openpyxl
from pypdf import PdfReader


SupportedFileType = Literal["pdf", "xlsx", "csv"]


class DocumentValidationError(ValueError):
    """Raised when an uploaded file fails extension, size, or magic-byte checks."""


class DocumentParseError(RuntimeError):
    """Raised when a file appears corrupted, encrypted, or unreadable."""


@dataclass
class ParsedDocumentContent:
    """Intermediate representation passed to the AI extractor or deterministic mapper."""

    file_type: SupportedFileType
    mime_type: str
    sha256_hash: str
    text_representation: str
    raw_pdf_bytes: bytes | None = None
    page_count: int = 1
    is_scanned_pdf: bool = False


def validate_upload_file(filename: str, data: bytes, max_bytes: int) -> tuple[SupportedFileType, str, str]:
    """Validate file size, extension, magic bytes, and compute SHA-256 hash."""
    if not data:
        raise DocumentValidationError("Uploaded file is empty.")
    if len(data) > max_bytes:
        max_mb = max_bytes // (1024 * 1024)
        raise DocumentValidationError(f"File exceeds the maximum limit of {max_mb} MB.")

    lower = (filename or "").lower().strip()
    sha256_hash = hashlib.sha256(data).hexdigest()

    if lower.endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise DocumentValidationError("Invalid PDF file signature. The file is not a genuine PDF.")
        return "pdf", "application/pdf", sha256_hash

    if lower.endswith(".xlsx"):
        if not data.startswith(b"PK\x03\x04"):
            raise DocumentValidationError("Invalid Excel (.xlsx) file signature.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
                if not any(n.startswith("xl/") for n in names):
                    raise DocumentValidationError("Invalid Excel workbook archive.")
        except zipfile.BadZipFile as exc:
            raise DocumentValidationError("Corrupted .xlsx file archive.") from exc
        return (
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            sha256_hash,
        )

    if lower.endswith(".csv"):
        if b"\x00" in data[:4096]:
            raise DocumentValidationError("CSV file contains invalid binary null bytes.")
        return "csv", "text/csv", sha256_hash

    raise DocumentValidationError(
        "Unsupported file format. Please upload a PDF (.pdf), Excel (.xlsx), or CSV (.csv) document."
    )


def _format_cell(val: object) -> str:
    """Format an Excel/CSV cell value compactly."""
    if val is None:
        return ""
    text = str(val).replace("\r\n", " ").replace("\n", " / ").strip()
    return " ".join(text.split())


def extract_xlsx_tables(data: bytes) -> str:
    """Parse .xlsx sheets locally, propagating merged-cell values across spans."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:
        raise DocumentParseError("Unable to read Excel workbook. The file may be corrupted or password-protected.") from exc

    sections: list[str] = []
    for sheet in wb.worksheets:
        max_r = sheet.max_row or 0
        max_c = sheet.max_column or 0
        if max_r == 0 or max_c == 0:
            continue

        grid: list[list[str]] = [
            [_format_cell(sheet.cell(row=r, column=c).value) for c in range(1, max_c + 1)]
            for r in range(1, max_r + 1)
        ]

        # Propagate merged cell headers/labs so time & branch context isn't lost on split cells.
        for merged in sheet.merged_cells.ranges:
            top_val = grid[merged.min_row - 1][merged.min_col - 1]
            if not top_val:
                continue
            for r in range(merged.min_row - 1, merged.max_row):
                for c in range(merged.min_col - 1, merged.max_col):
                    if not grid[r][c]:
                        grid[r][c] = top_val

        non_empty_rows = [row for row in grid if any(cell for cell in row)]
        if not non_empty_rows:
            continue

        lines = [f"### Sheet: {sheet.title}"]
        for idx, row in enumerate(non_empty_rows):
            lines.append("| " + " | ".join(row) + " |")
            if idx == 0:
                lines.append("| " + " | ".join(["---"] * len(row)) + " |")
        sections.append("\n".join(lines))

    if not sections:
        raise DocumentParseError("The uploaded Excel workbook has no readable cells.")
    return "\n\n".join(sections)


def extract_csv_table(data: bytes) -> str:
    """Parse CSV bytes safely with UTF-8/BOM and Latin-1 fallback."""
    decoded = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise DocumentParseError("Unable to decode CSV text encoding.")

    sample = decoded[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment]

    reader = csv.reader(io.StringIO(decoded), dialect=dialect)
    rows = [[_format_cell(c) for c in row] for row in reader if any(_format_cell(c) for c in row)]
    if not rows:
        raise DocumentParseError("The uploaded CSV file contains no data rows.")

    width = max(len(r) for r in rows)
    lines: list[str] = []
    for idx, r in enumerate(rows):
        padded = r + [""] * (width - len(r))
        lines.append("| " + " | ".join(padded) + " |")
        if idx == 0:
            lines.append("| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def inspect_pdf_document(data: bytes) -> tuple[str, int, bool]:
    """Validate PDF readability and extract text locally with pypdf; detect scanned PDFs."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentParseError("PDF is password-protected. Please upload an unlocked PDF.")
        page_count = len(reader.pages)
        if page_count == 0:
            raise DocumentParseError("PDF contains zero pages.")
        extracted_parts: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                extracted_parts.append(f"### Page {idx}\n{text}")
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError("Corrupted or unreadable PDF file.") from exc

    combined_text = "\n\n".join(extracted_parts).strip()
    is_scanned = len(combined_text) < 40
    return combined_text, page_count, is_scanned


def prepare_document_for_extraction(filename: str, data: bytes, max_bytes: int) -> ParsedDocumentContent:
    """Validate uploaded file and produce structured text + optional PDF bytes for Gemini."""
    file_type, mime_type, sha256_hash = validate_upload_file(filename, data, max_bytes)

    if file_type == "xlsx":
        table_text = extract_xlsx_tables(data)
        return ParsedDocumentContent(
            file_type="xlsx",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=table_text,
        )

    if file_type == "csv":
        table_text = extract_csv_table(data)
        return ParsedDocumentContent(
            file_type="csv",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=table_text,
        )

    pdf_text, page_count, is_scanned = inspect_pdf_document(data)
    return ParsedDocumentContent(
        file_type="pdf",
        mime_type=mime_type,
        sha256_hash=sha256_hash,
        text_representation=pdf_text,
        raw_pdf_bytes=data,
        page_count=page_count,
        is_scanned_pdf=is_scanned,
    )
