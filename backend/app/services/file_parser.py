"""Universal multi-format validation, malicious-content guards, and local extraction adapters."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Literal

import docx
import openpyxl
from pptx import Presentation
from pypdf import PdfReader
from striprtf.striprtf import rtf_to_text
import xlrd


SupportedFileType = Literal[
    "pdf",
    "docx",
    "txt",
    "rtf",
    "xlsx",
    "xls",
    "csv",
    "pptx",
    "png",
    "jpg",
    "jpeg",
    "webp",
]

MAX_ARCHIVE_UNCOMPRESSED_BYTES = 50 * 1024 * 1024


class DocumentValidationError(ValueError):
    """Raised when an uploaded file fails extension, size, signature, or security checks."""


class DocumentParseError(RuntimeError):
    """Raised when a file appears corrupted, encrypted, or unreadable."""


@dataclass
class ChunkRecord:
    """Normalized extractable chunk carrying full source location traceability."""

    chunk_index: int
    chunk_text: str
    heading: str | None = None
    source_sheet: str | None = None
    source_page: int | None = None
    source_slide: int | None = None
    source_row: int | None = None
    source_cell: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocumentContent:
    """Intermediate normalized extraction payload across all supported formats."""

    file_type: SupportedFileType
    mime_type: str
    sha256_hash: str
    text_representation: str
    chunks: list[ChunkRecord] = field(default_factory=list)
    raw_pdf_bytes: bytes | None = None
    raw_media_bytes: bytes | None = None
    page_count: int = 1
    sheet_count: int = 0
    slide_count: int = 0
    is_scanned_pdf: bool = False
    needs_ocr: bool = False
    raw_bytes: bytes | None = None


def _check_zip_archive(data: bytes, required_prefix: str | None = None, required_entry: str | None = None, label: str = "file") -> None:
    """Inspect ZIP-backed office documents (.xlsx, .docx, .pptx) for structure and zip bombs."""
    if not data.startswith(b"PK\x03\x04"):
        raise DocumentValidationError(f"Invalid {label} file signature.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise DocumentValidationError(f"{label} uncompressed content exceeds safety limits.")
            names = {info.filename for info in infos}
            if required_prefix and not any(n.startswith(required_prefix) for n in names):
                raise DocumentValidationError(f"Invalid {label} structure (missing {required_prefix}).")
            if required_entry and required_entry not in names:
                raise DocumentValidationError(f"Invalid {label} structure (missing {required_entry}).")
            # Reject VBA macro binaries embedded in OOXML files
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise DocumentValidationError("Macro-enabled Office files are blocked for security.")
    except zipfile.BadZipFile as exc:
        raise DocumentValidationError(f"Corrupted {label} archive.") from exc


def validate_upload_file(filename: str, data: bytes, max_bytes: int) -> tuple[SupportedFileType, str, str]:
    """Validate extension, MIME expectations, size, magic signatures, and dangerous payloads."""
    if not data:
        raise DocumentValidationError("Uploaded file is empty.")
    if len(data) > max_bytes:
        max_mb = max_bytes // (1024 * 1024)
        raise DocumentValidationError(f"File exceeds the maximum limit of {max_mb} MB.")

    lower = (filename or "").lower().strip()
    sha256_hash = hashlib.sha256(data).hexdigest()

    if lower.endswith(".doc"):
        raise DocumentValidationError(
            "Legacy binary .doc files are not safely supported. Please save as .docx or .pdf and upload again."
        )
    if lower.endswith(".ppt"):
        raise DocumentValidationError(
            "Legacy binary .ppt files are not safely supported. Please save as .pptx or .pdf and upload again."
        )

    if lower.endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise DocumentValidationError("Invalid PDF file signature. The file is not a genuine PDF.")
        if re.search(rb"/(Launch|RichMedia)\b", data[:131072]) or re.search(rb"/JS\s*\(", data[:131072]):
            raise DocumentValidationError("PDF contains restricted active script or launch actions.")
        return "pdf", "application/pdf", sha256_hash

    if lower.endswith(".docx"):
        _check_zip_archive(data, required_entry="word/document.xml", label="Word (.docx)")
        return (
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            sha256_hash,
        )

    if lower.endswith(".pptx"):
        _check_zip_archive(data, required_entry="ppt/presentation.xml", label="PowerPoint (.pptx)")
        return (
            "pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            sha256_hash,
        )

    if lower.endswith(".xlsx"):
        _check_zip_archive(data, required_prefix="xl/", label="Excel (.xlsx)")
        return (
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            sha256_hash,
        )

    if lower.endswith(".xls"):
        if not data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise DocumentValidationError("Invalid Excel (.xls) file signature.")
        return "xls", "application/vnd.ms-excel", sha256_hash

    if lower.endswith(".csv"):
        if b"\x00" in data[:4096]:
            raise DocumentValidationError("CSV file contains invalid binary null bytes.")
        return "csv", "text/csv", sha256_hash

    if lower.endswith(".txt"):
        if b"\x00" in data[:4096]:
            raise DocumentValidationError("Text file contains invalid binary null bytes.")
        return "txt", "text/plain", sha256_hash

    if lower.endswith(".rtf"):
        if not data.lstrip().startswith(b"{\\rtf"):
            raise DocumentValidationError("Invalid RTF signature.")
        return "rtf", "application/rtf", sha256_hash

    if lower.endswith(".png"):
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise DocumentValidationError("Invalid PNG image signature.")
        return "png", "image/png", sha256_hash

    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise DocumentValidationError("Invalid JPEG image signature.")
        ext_type: SupportedFileType = "jpg" if lower.endswith(".jpg") else "jpeg"
        return ext_type, "image/jpeg", sha256_hash

    if lower.endswith(".webp"):
        if not (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            raise DocumentValidationError("Invalid WebP image signature.")
        return "webp", "image/webp", sha256_hash

    raise DocumentValidationError(
        "Unsupported format. Accepted formats: PDF (.pdf), Word (.docx), Text (.txt), RTF (.rtf), "
        "Excel (.xlsx, .xls), CSV (.csv), PowerPoint (.pptx), and Images (.png, .jpg, .jpeg, .webp)."
    )


def _format_cell(val: object) -> str:
    """Format an Excel/CSV/table cell value compactly."""
    if val is None:
        return ""
    text = str(val).replace("\r\n", " ").replace("\n", " / ").strip()
    return " ".join(text.split())


def _decode_text_bytes(data: bytes, label: str = "text") -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentParseError(f"Unable to decode {label} character encoding.")


def _split_text_chunks(
    text: str,
    start_index: int = 0,
    max_chars: int = 1200,
    overlap: int = 150,
    **source_kwargs: Any,
) -> list[ChunkRecord]:
    """Split long plain text into overlapping searchable chunks with source location metadata."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [ChunkRecord(chunk_index=start_index, chunk_text=cleaned, **source_kwargs)]

    chunks: list[ChunkRecord] = []
    pos = 0
    idx = start_index
    n = len(cleaned)
    while pos < n:
        end = min(n, pos + max_chars)
        if end < n:
            split_at = cleaned.rfind("\n", pos + max_chars // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind(" ", pos + max_chars // 2, end)
            if split_at > pos:
                end = split_at
        piece = cleaned[pos:end].strip()
        if piece:
            chunks.append(ChunkRecord(chunk_index=idx, chunk_text=piece, **source_kwargs))
            idx += 1
        if end >= n:
            break
        pos = max(pos + 1, end - overlap)
    return chunks


def extract_xlsx_content(data: bytes) -> tuple[str, list[ChunkRecord], int]:
    """Parse .xlsx sheets locally with merged cells propagated and row-batch chunks created."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:
        raise DocumentParseError("Unable to read Excel workbook. The file may be corrupted or password-protected.") from exc

    sections: list[str] = []
    chunks: list[ChunkRecord] = []
    sheet_count = 0

    for sheet in wb.worksheets:
        max_r = sheet.max_row or 0
        max_c = sheet.max_column or 0
        if max_r == 0 or max_c == 0:
            continue
        grid: list[list[str]] = [
            [_format_cell(sheet.cell(row=r, column=c).value) for c in range(1, max_c + 1)]
            for r in range(1, max_r + 1)
        ]
        for merged in sheet.merged_cells.ranges:
            top_val = grid[merged.min_row - 1][merged.min_col - 1]
            if not top_val:
                continue
            for r in range(merged.min_row - 1, merged.max_row):
                for c in range(merged.min_col - 1, merged.max_col):
                    if not grid[r][c]:
                        grid[r][c] = top_val

        indexed_rows = [(r_i + 1, row) for r_i, row in enumerate(grid) if any(cell for cell in row)]
        if not indexed_rows:
            continue

        sheet_count += 1
        lines = [f"### Sheet: {sheet.title}"]
        for idx, (_r_num, row) in enumerate(indexed_rows):
            lines.append("| " + " | ".join(row) + " |")
            if idx == 0:
                lines.append("| " + " | ".join(["---"] * len(row)) + " |")
        sections.append("\n".join(lines))

        # Group every 20 non-empty rows into a traceable chunk
        for batch_start in range(0, len(indexed_rows), 20):
            batch = indexed_rows[batch_start : batch_start + 20]
            first_row_num = batch[0][0]
            batch_lines = [f"Sheet: {sheet.title} (Rows {batch[0][0]}-{batch[-1][0]})"]
            for r_num, row in batch:
                vals = [c for c in row if c]
                if vals:
                    batch_lines.append(f"Row {r_num}: " + " | ".join(vals))
            chunks.append(
                ChunkRecord(
                    chunk_index=len(chunks),
                    chunk_text="\n".join(batch_lines),
                    heading=sheet.title,
                    source_sheet=sheet.title,
                    source_row=first_row_num,
                )
            )

    if not sections:
        raise DocumentParseError("The uploaded Excel workbook has no readable cells.")
    return "\n\n".join(sections), chunks, sheet_count


def extract_xls_content(data: bytes) -> tuple[str, list[ChunkRecord], int]:
    """Parse legacy .xls spreadsheets cleanly with xlrd."""
    try:
        wb = xlrd.open_workbook(file_contents=data)
    except Exception as exc:
        raise DocumentParseError("Unable to read .xls Excel workbook.") from exc

    sections: list[str] = []
    chunks: list[ChunkRecord] = []
    sheet_count = 0
    for sheet in wb.sheets():
        indexed_rows = []
        for r in range(sheet.nrows):
            row = [_format_cell(sheet.cell_value(r, c)) for c in range(sheet.ncols)]
            if any(row):
                indexed_rows.append((r + 1, row))
        if not indexed_rows:
            continue
        sheet_count += 1
        lines = [f"### Sheet: {sheet.name}"]
        for idx, (_r_num, row) in enumerate(indexed_rows):
            lines.append("| " + " | ".join(row) + " |")
            if idx == 0:
                lines.append("| " + " | ".join(["---"] * len(row)) + " |")
        sections.append("\n".join(lines))

        for batch_start in range(0, len(indexed_rows), 20):
            batch = indexed_rows[batch_start : batch_start + 20]
            batch_lines = [f"Sheet: {sheet.name} (Rows {batch[0][0]}-{batch[-1][0]})"]
            for r_num, row in batch:
                vals = [c for c in row if c]
                if vals:
                    batch_lines.append(f"Row {r_num}: " + " | ".join(vals))
            chunks.append(
                ChunkRecord(
                    chunk_index=len(chunks),
                    chunk_text="\n".join(batch_lines),
                    heading=sheet.name,
                    source_sheet=sheet.name,
                    source_row=batch[0][0],
                )
            )

    if not sections:
        raise DocumentParseError("The uploaded .xls workbook has no readable data.")
    return "\n\n".join(sections), chunks, sheet_count


def extract_csv_content(data: bytes) -> tuple[str, list[ChunkRecord]]:
    """Parse CSV bytes safely with UTF-8/BOM and Latin-1 fallback."""
    decoded = _decode_text_bytes(data, "CSV")
    sample = decoded[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment]

    reader = csv.reader(io.StringIO(decoded), dialect=dialect)
    rows = [
        (idx + 1, [_format_cell(c) for c in row])
        for idx, row in enumerate(reader)
        if any(_format_cell(c) for c in row)
    ]
    if not rows:
        raise DocumentParseError("The uploaded CSV file contains no data rows.")

    width = max(len(r) for _, r in rows)
    lines: list[str] = []
    for idx, (_r_num, r) in enumerate(rows):
        padded = r + [""] * (width - len(r))
        lines.append("| " + " | ".join(padded) + " |")
        if idx == 0:
            lines.append("| " + " | ".join(["---"] * width) + " |")

    header_row = rows[0][1]
    chunks: list[ChunkRecord] = []
    for b_start in range(0, len(rows), 25):
        batch = rows[b_start : b_start + 25]
        b_lines = ["Columns: " + " | ".join(h for h in header_row if h)]
        for r_num, r in batch:
            b_lines.append(f"Row {r_num}: " + " | ".join(c for c in r if c))
        chunks.append(
            ChunkRecord(
                chunk_index=len(chunks),
                chunk_text="\n".join(b_lines),
                source_sheet="CSV",
                source_row=batch[0][0],
            )
        )
    return "\n".join(lines), chunks


def extract_xlsx_tables(data: bytes) -> str:
    """Backward-compatible wrapper returning markdown spreadsheet text."""
    text, _, _ = extract_xlsx_content(data)
    return text


def extract_csv_table(data: bytes) -> str:
    """Backward-compatible wrapper returning markdown CSV text."""
    text, _ = extract_csv_content(data)
    return text


def inspect_pdf_document(data: bytes) -> tuple[str, list[ChunkRecord], int, bool]:
    """Extract text page-by-page with pypdf; identify scanned low-text PDFs."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentParseError("PDF is password-protected. Please upload an unlocked PDF.")
        page_count = len(reader.pages)
        if page_count == 0:
            raise DocumentParseError("PDF contains zero pages.")

        extracted_parts: list[str] = []
        chunks: list[ChunkRecord] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                extracted_parts.append(f"### Page {idx}\n{text}")
                page_chunks = _split_text_chunks(
                    text,
                    start_index=len(chunks),
                    source_page=idx,
                    heading=f"Page {idx}",
                )
                chunks.extend(page_chunks)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError("Corrupted or unreadable PDF file.") from exc

    combined_text = "\n\n".join(extracted_parts).strip()
    is_scanned = len(re.sub(r"\s+", "", combined_text)) < 35
    return combined_text, chunks, page_count, is_scanned


def extract_docx_content(data: bytes) -> tuple[str, list[ChunkRecord]]:
    """Extract Word headings, paragraphs, and tables in document order via python-docx."""
    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError("Unable to read Word (.docx) file.") from exc

    blocks: list[tuple[str | None, str]] = []
    current_heading: str | None = None
    para_map = {p._element: p for p in doc.paragraphs}
    table_map = {t._element: t for t in doc.tables}

    for child in doc.element.body.iterchildren():
        if child in para_map:
            p = para_map[child]
            txt = " ".join((p.text or "").split()).strip()
            if not txt:
                continue
            style_name = (p.style.name or "").lower() if p.style else ""
            if "heading" in style_name or "title" in style_name:
                current_heading = txt
                blocks.append((current_heading, f"## {txt}"))
            else:
                blocks.append((current_heading, txt))
        elif child in table_map:
            tbl = table_map[child]
            t_lines: list[str] = []
            for r_i, row in enumerate(tbl.rows):
                cells = [_format_cell(c.text) for c in row.cells]
                if any(cells):
                    t_lines.append("| " + " | ".join(cells) + " |")
                    if r_i == 0:
                        t_lines.append("| " + " | ".join(["---"] * len(cells)) + " |")
            if t_lines:
                blocks.append((current_heading, "\n".join(t_lines)))

    if not blocks:
        raise DocumentParseError("The uploaded Word document contains no readable text or tables.")

    full_text = "\n\n".join(txt for _, txt in blocks)
    chunks: list[ChunkRecord] = []
    buf: list[str] = []
    buf_heading: str | None = None
    buf_len = 0

    for heading, txt in blocks:
        if buf and buf_len + len(txt) > 1200:
            chunks.append(ChunkRecord(chunk_index=len(chunks), chunk_text="\n\n".join(buf), heading=buf_heading))
            buf = []
            buf_len = 0
        if not buf:
            buf_heading = heading
        buf.append(txt)
        buf_len += len(txt)
    if buf:
        chunks.append(ChunkRecord(chunk_index=len(chunks), chunk_text="\n\n".join(buf), heading=buf_heading))
    return full_text, chunks


def extract_pptx_content(data: bytes) -> tuple[str, list[ChunkRecord], int]:
    """Extract slide titles, body text, tables, and notes from PowerPoint (.pptx) files."""
    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError("Unable to read PowerPoint (.pptx) presentation.") from exc

    slide_sections: list[str] = []
    chunks: list[ChunkRecord] = []
    for idx, slide in enumerate(prs.slides, start=1):
        title_text: str | None = None
        parts: list[str] = []
        if slide.shapes.title and slide.shapes.title.text:
            title_text = " ".join(slide.shapes.title.text.split()).strip()
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    line = " ".join(p.text.split()).strip()
                    if line and line != title_text:
                        parts.append(line)
            if shape.has_table:
                for r_i, row in enumerate(shape.table.rows):
                    cells = [_format_cell(c.text) for c in row.cells]
                    if any(cells):
                        parts.append("| " + " | ".join(cells) + " |")
                        if r_i == 0:
                            parts.append("| " + " | ".join(["---"] * len(cells)) + " |")
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = " ".join(slide.notes_slide.notes_text_frame.text.split()).strip()
            if notes:
                parts.append(f"Notes: {notes}")

        combined_slide = "\n".join(([f"### Slide {idx}: {title_text}"] if title_text else [f"### Slide {idx}"]) + parts)
        if parts or title_text:
            slide_sections.append(combined_slide)
            chunks.append(
                ChunkRecord(
                    chunk_index=len(chunks),
                    chunk_text=combined_slide,
                    heading=title_text or f"Slide {idx}",
                    source_slide=idx,
                )
            )

    if not slide_sections:
        raise DocumentParseError("PowerPoint presentation contains no readable slide text.")
    return "\n\n".join(slide_sections), chunks, len(prs.slides)


def extract_txt_content(data: bytes) -> tuple[str, list[ChunkRecord]]:
    """Extract plain text document content cleanly."""
    text = _decode_text_bytes(data, "TXT").strip()
    if not text:
        raise DocumentParseError("Text document is empty.")
    chunks = _split_text_chunks(text)
    return text, chunks


def extract_rtf_content(data: bytes) -> tuple[str, list[ChunkRecord]]:
    """Extract readable text from Rich Text Format (.rtf) documents."""
    raw = _decode_text_bytes(data, "RTF")
    try:
        plain = rtf_to_text(raw).strip()
    except Exception as exc:
        raise DocumentParseError("Unable to parse RTF document.") from exc
    if not plain:
        raise DocumentParseError("RTF document contains no readable text.")
    chunks = _split_text_chunks(plain)
    return plain, chunks


def prepare_document_for_extraction(filename: str, data: bytes, max_bytes: int) -> ParsedDocumentContent:
    """Validate uploaded file and produce structured text + traceable chunks for all supported formats."""
    file_type, mime_type, sha256_hash = validate_upload_file(filename, data, max_bytes)

    if file_type == "xlsx":
        text, chunks, sheet_cnt = extract_xlsx_content(data)
        return ParsedDocumentContent(
            file_type="xlsx",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            sheet_count=sheet_cnt,
            raw_bytes=data,
        )

    if file_type == "xls":
        text, chunks, sheet_cnt = extract_xls_content(data)
        return ParsedDocumentContent(
            file_type="xls",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            sheet_count=sheet_cnt,
            raw_bytes=data,
        )

    if file_type == "csv":
        text, chunks = extract_csv_content(data)
        return ParsedDocumentContent(
            file_type="csv",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            sheet_count=1,
            raw_bytes=data,
        )

    if file_type == "docx":
        text, chunks = extract_docx_content(data)
        return ParsedDocumentContent(
            file_type="docx",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            raw_bytes=data,
        )

    if file_type == "pptx":
        text, chunks, slide_cnt = extract_pptx_content(data)
        return ParsedDocumentContent(
            file_type="pptx",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            slide_count=slide_cnt,
            raw_bytes=data,
        )

    if file_type == "txt":
        text, chunks = extract_txt_content(data)
        return ParsedDocumentContent(
            file_type="txt",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            raw_bytes=data,
        )

    if file_type == "rtf":
        text, chunks = extract_rtf_content(data)
        return ParsedDocumentContent(
            file_type="rtf",
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation=text,
            chunks=chunks,
            raw_bytes=data,
        )

    if file_type in ("png", "jpg", "jpeg", "webp"):
        return ParsedDocumentContent(
            file_type=file_type,
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            text_representation="",
            chunks=[],
            raw_media_bytes=data,
            needs_ocr=True,
            raw_bytes=data,
        )

    pdf_text, chunks, page_count, is_scanned = inspect_pdf_document(data)
    return ParsedDocumentContent(
        file_type="pdf",
        mime_type=mime_type,
        sha256_hash=sha256_hash,
        text_representation=pdf_text,
        chunks=chunks,
        raw_pdf_bytes=data,
        page_count=page_count,
        is_scanned_pdf=is_scanned,
        needs_ocr=is_scanned,
        raw_bytes=data,
    )
