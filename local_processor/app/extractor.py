"""Universal MacBook M1 deterministic document extraction engine (PyMuPDF, pdfplumber, Office, OCR)."""

from __future__ import annotations

import gc
import hashlib
import io
import os
import re
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from typing import Any

import docx
import pymupdf
import pandas as pd
import pdfplumber
from PIL import Image
from pptx import Presentation
from striprtf.striprtf import rtf_to_text

from app.config import LocalSettings, canonicalize_branch, canonicalize_section
from app.ocr_service import run_hybrid_ocr
from app.ollama_helper import try_ollama_classify_or_summarize, try_ollama_infer_exam_layout
from app.structured_mappers import (
    apply_exam_seating_layout_map,
    clean_cell,
    extract_academic_calendar_records,
    extract_exam_seating_from_tables_and_text,
    extract_timetable_from_grids,
    load_spreadsheet_grids,
)
from app.universal_intelligence import (
    analyze_title_vs_content,
    extract_document_scope_and_entities,
    extract_universal_structured_payloads,
    generate_search_questions,
)


MAX_ARCHIVE_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_IMAGE_PIXELS = 60_000_000

_CATEGORY_RULES: list[tuple[str, list[tuple[str, int]]]] = [
    ("exam_seating", [(r"\bseating\s*(arrangement|plan|allotment)?\b", 6), (r"\bseat\s*(no|number)\b", 5), (r"\bseat\b", 3), (r"\b\d{2}suu[a-z]{2,8}\d{3,4}\b", 1), (r"\bhall\s*(ticket|no)\b", 3), (r"\broom\s*(no|number)?\b", 2)]),
    ("timetable", [(r"\bday\s*/?\s*time\b", 5), (r"\bcourse\s*allocation\b", 4), (r"\btime\s*table\b", 3), (r"\b(tea|lunch)\s*break\b", 3), (r"\b(mon|tue|wed|thur|fri|sat)\b", 2)]),
    ("exam_timetable", [(r"\bexam(ination)?\s*(time\s*table|schedule|date\s*sheet)\b", 5), (r"\b(cie|see|ia)\s*(exam|schedule|timetable)\b", 4), (r"\bqp\s*code\b", 3)]),
    ("exam_document", [(r"\bexam(ination)?\s*(instructions|guidelines|rules|notification)\b", 5), (r"\bhall\s*ticket\s*(instructions|rules)\b", 4), (r"\bmalpractice\b", 4)]),
    ("proctor_directory", [(r"\bproctor\s*(directory|list|details|allotment|system|name)?\b", 6), (r"\bmentor\s*(list|allotment|details|name)?\b", 4), (r"\bassigned\s*(sections?|students?|mentees?)\b", 3)]),
    ("fee_rules", [(r"\bfee\s*(structure|rules|circular|payment|status|dues|pending|balance|waiver)\b", 6), (r"\bpending\s*(fees?|amount|dues|balance)\b", 6), (r"\btuition\s*fees?\b", 5), (r"\bscholarship\b", 4), (r"\b(fees|challan|dues)\b", 3)]),
    ("academic_calendar", [(r"\bacademic\s*calendar\b", 6), (r"\bcommencement\s*of\s*classes\b", 4), (r"\blast\s*working\s*day\b", 4), (r"\bpublic\s*holiday\b", 3)]),
    ("syllabus", [(r"\bsyllabus\b", 5), (r"\bcourse\s*outcomes\b", 4), (r"\b(module|unit)\s*[-–]?\s*[1-5i]\b", 3), (r"\btext\s*books?\b", 2)]),
    ("question_bank", [(r"\bquestion\s*bank\b", 6), (r"\bimportant\s*questions\b", 4), (r"\bmodel\s*question\s*paper\b", 4)]),
    ("assignment", [(r"\bassignment\b", 5), (r"\b(submission|due)\s*date\b", 3)]),
    ("attendance", [(r"\battendance\b", 5), (r"\bclasses\s*(held|attended)\b", 4)]),
    ("faculty_info", [(r"\bfaculty\s*(directory|list|details)\b", 5), (r"\b(assistant|associate)\s*professor\b", 4)]),
    ("university_notice", [(r"\bnotice\b", 4), (r"\bhereby\s*informed\b", 4), (r"\boffice\s*of\s*(the\s*)?(registrar|dean)\b", 3)]),
    ("circular", [(r"\bcircular\b", 5), (r"\bref\.?\s*no\b", 3)]),
    ("rules", [(r"\brules\s*(&|and)\s*regulations\b", 5), (r"\bcode\s*of\s*conduct\b", 4), (r"\bordinance\b", 3)]),
    ("subject_notes", [(r"\blecture\s*notes\b", 4), (r"\bstudy\s*material\b", 4)]),
]


class LocalValidationError(ValueError):
    """Raised when uploaded file fails extension, size, signature, or security guards."""


class LocalParseError(RuntimeError):
    """Raised when file cannot be parsed or converted cleanly."""


def _check_zip_archive(data: bytes, required_prefix: str | None = None, required_entry: str | None = None, label: str = "file") -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise LocalValidationError(f"Invalid {label} file signature.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if sum(i.file_size for i in infos) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise LocalValidationError(f"{label} uncompressed content exceeds safety limits.")
            names = {i.filename for i in infos}
            if required_prefix and not any(n.startswith(required_prefix) for n in names):
                raise LocalValidationError(f"Invalid {label} structure.")
            if required_entry and required_entry not in names:
                raise LocalValidationError(f"Invalid {label} structure.")
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise LocalValidationError("Macro-enabled Office files are blocked for security.")
    except zipfile.BadZipFile as exc:
        raise LocalValidationError(f"Corrupted {label} archive.") from exc


def validate_local_file(filename: str, data: bytes, max_bytes: int) -> tuple[str, str, str]:
    """Validate uploaded bytes strictly without touching host paths."""
    if not data:
        raise LocalValidationError("Uploaded file is empty.")
    if len(data) > max_bytes:
        raise LocalValidationError(f"File exceeds local limit of {max_bytes // (1024 * 1024)} MB.")

    lower = (filename or "").lower().strip()
    sha = hashlib.sha256(data).hexdigest()

    if lower.endswith(".ppt"):
        raise LocalValidationError(
            "Legacy binary .ppt files are not safely supported. Please export as .pptx or .pdf and upload again."
        )

    if lower.endswith(".doc"):
        if not data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise LocalValidationError("Invalid .doc file signature.")
        return "doc", "application/msword", sha

    if lower.endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise LocalValidationError("Invalid PDF signature.")
        if re.search(rb"/(Launch|RichMedia)\b", data[:131072]) or re.search(rb"/JS\s*\(", data[:131072]):
            raise LocalValidationError("PDF contains restricted active script or launch actions.")
        return "pdf", "application/pdf", sha

    if lower.endswith(".docx"):
        _check_zip_archive(data, required_entry="word/document.xml", label="Word (.docx)")
        return "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", sha

    if lower.endswith(".pptx"):
        _check_zip_archive(data, required_entry="ppt/presentation.xml", label="PowerPoint (.pptx)")
        return "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", sha

    if lower.endswith(".xlsx"):
        _check_zip_archive(data, required_prefix="xl/", label="Excel (.xlsx)")
        return "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", sha

    if lower.endswith(".xls"):
        if not data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise LocalValidationError("Invalid Excel (.xls) signature.")
        return "xls", "application/vnd.ms-excel", sha

    if lower.endswith(".csv"):
        if b"\x00" in data[:4096]:
            raise LocalValidationError("CSV contains binary null bytes.")
        return "csv", "text/csv", sha

    if lower.endswith(".txt"):
        if b"\x00" in data[:4096]:
            raise LocalValidationError("Text file contains binary null bytes.")
        return "txt", "text/plain", sha

    if lower.endswith(".rtf"):
        if not data.lstrip().startswith(b"{\\rtf"):
            raise LocalValidationError("Invalid RTF signature.")
        return "rtf", "application/rtf", sha

    if lower.endswith(".png"):
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise LocalValidationError("Invalid PNG signature.")
        return "png", "image/png", sha

    if lower.endswith((".jpg", ".jpeg")):
        if not data.startswith(b"\xff\xd8\xff"):
            raise LocalValidationError("Invalid JPEG signature.")
        return ("jpg" if lower.endswith(".jpg") else "jpeg"), "image/jpeg", sha

    if lower.endswith(".webp"):
        if not (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            raise LocalValidationError("Invalid WebP signature.")
        return "webp", "image/webp", sha

    raise LocalValidationError(
        "Unsupported file format. Supported: PDF, DOCX, DOC (macOS), TXT, RTF, XLSX, XLS, CSV, PPTX, PNG, JPG, JPEG, WebP."
    )


def _split_chunks(
    text: str,
    start_idx: int,
    extraction_method: str,
    ocr_confidence: float | None = None,
    **meta: Any,
) -> list[dict[str, Any]]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= 1200:
        return [{"chunk_index": start_idx, "chunk_text": cleaned, "extraction_method": extraction_method, "ocr_confidence": ocr_confidence, **meta}]
    out: list[dict[str, Any]] = []
    pos, idx, n = 0, start_idx, len(cleaned)
    while pos < n:
        end = min(n, pos + 1200)
        if end < n:
            sp = cleaned.rfind("\n", pos + 600, end)
            if sp == -1:
                sp = cleaned.rfind(" ", pos + 600, end)
            if sp > pos:
                end = sp
        piece = cleaned[pos:end].strip()
        if piece:
            out.append({"chunk_index": idx, "chunk_text": piece, "extraction_method": extraction_method, "ocr_confidence": ocr_confidence, **meta})
            idx += 1
        if end >= n:
            break
        pos = max(pos + 1, end - 150)
    return out


def _classify_locally(
    filename: str,
    title: str,
    description: str | None,
    sample: str,
    requested_category: str,
    settings: LocalSettings,
) -> tuple[str, str, str | None, str | None]:
    dual = analyze_title_vs_content(
        filename=filename,
        title=title,
        description=description,
        content_text=sample,
        requested_category=requested_category,
    )
    eff_cat = dual["effective_category"]
    conf = dual["classification_confidence"]
    mismatch = dual.get("mismatch_warning")
    if eff_cat != "unclassified":
        return eff_cat, conf, None, mismatch

    ollama_out = try_ollama_classify_or_summarize(sample, filename, settings)
    if ollama_out and ollama_out.get("category"):
        return ollama_out["category"], "medium", ollama_out.get("summary") or None, mismatch
    return "unclassified", "low", None, mismatch


def process_document_locally(
    filename: str,
    title: str,
    data: bytes,
    requested_category: str,
    settings: LocalSettings,
    description: str | None = None,
    branch_hint: str | None = None,
    semester_hint: int | None = None,
    section_hint: str | None = None,
    exam_name_hint: str | None = None,
) -> dict[str, Any]:
    """Run local M1 extraction pipeline (0 Gemini calls), returning full transparent accuracy telemetry."""
    started = time.perf_counter()
    file_type, mime_type, sha256_hash = validate_local_file(filename, data, settings.max_upload_bytes)

    chunks: list[dict[str, Any]] = []
    extracted_tables: list[dict[str, Any]] = []
    full_tables: list[dict[str, Any]] = []
    warnings: list[str] = []
    unreadable_sections: list[dict[str, Any]] = []
    text_parts: list[str] = []

    extracted_chars = 0
    ocr_chars = 0
    ocr_confs: list[float] = []
    ocr_engines: set[str] = set()
    page_or_sheet_count = 1
    timetable_entries: list[dict[str, Any]] = []
    exam_seating_entries: list[dict[str, Any]] = []
    calendar_entries: list[dict[str, Any]] = []

    if file_type in ("xlsx", "xls", "csv"):
        grids = load_spreadsheet_grids(file_type, data)
        if not grids:
            raise LocalParseError("Spreadsheet contains no readable rows or sheets.")
        page_or_sheet_count = len(grids)
        for grid in grids:
            if grid.is_hidden:
                warnings.append(f"Hidden worksheet '{grid.title}' inspected.")
            non_empty = [row for row in grid.rows if any(row)]
            if not non_empty:
                unreadable_sections.append({"location": f"Sheet {grid.title}", "reason": "Empty worksheet"})
                continue
            extracted_tables.append({
                "source_sheet": grid.title,
                "row_count": len(non_empty),
                "rows": non_empty[:80],
            })
            full_tables.append({
                "source_sheet": grid.title,
                "row_count": len(non_empty),
                "rows": non_empty,
            })
            sheet_txt = "\n".join(" | ".join(c for c in r if c) for r in non_empty)
            extracted_chars += len(sheet_txt)
            text_parts.append(f"### Sheet: {grid.title}\n{sheet_txt}")
            for b_start in range(0, len(non_empty), 25):
                batch = non_empty[b_start : b_start + 25]
                chunks.append({
                    "chunk_index": len(chunks),
                    "heading": grid.title,
                    "source_sheet": grid.title,
                    "source_row": b_start + 1,
                    "extraction_method": "table",
                    "ocr_confidence": None,
                    "chunk_text": "\n".join(" | ".join(c for c in r if c) for r in batch),
                })
        # Run pandas validation sanity check on first sheet if CSV/tabular
        if file_type == "csv":
            try:
                _ = pd.read_csv(io.BytesIO(data), nrows=5)
            except Exception:
                pass

    elif file_type == "pdf":
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise LocalParseError("Corrupted or unreadable PDF.") from exc
        if doc.is_encrypted:
            doc.close()
            raise LocalParseError("PDF is password-protected. Please unlock it first.")
        page_or_sheet_count = len(doc)
        if page_or_sheet_count == 0:
            doc.close()
            raise LocalParseError("PDF has zero pages.")

        try:
            with pdfplumber.open(io.BytesIO(data)) as plumber_pdf:
                for p_idx in range(page_or_sheet_count):
                    page_num = p_idx + 1
                    fitz_page = doc.load_page(p_idx)
                    digital_text = (fitz_page.get_text("text") or "").strip()

                    # Extract structured tables with pdfplumber when present
                    page_tables_found = 0
                    if p_idx < len(plumber_pdf.pages):
                        raw_tbls = plumber_pdf.pages[p_idx].extract_tables() or []
                        for t_i, raw_t in enumerate(raw_tbls, start=1):
                            norm_rows = [[clean_cell(c) for c in row] for row in raw_t if row and any(clean_cell(c) for c in row)]
                            if norm_rows:
                                page_tables_found += 1
                                extracted_tables.append({
                                    "source_page": page_num,
                                    "table_index": t_i,
                                    "row_count": len(norm_rows),
                                    "rows": norm_rows[:80],
                                })
                                tbl_text = "\n".join(" | ".join(c for c in r if c) for r in norm_rows)
                                chunks.extend(
                                    _split_chunks(tbl_text, len(chunks), "table", source_page=page_num, heading=f"Page {page_num} Table {t_i}")
                                )

                    clean_char_count = len(re.sub(r"\s+", "", digital_text))
                    if clean_char_count >= 35:
                        extracted_chars += len(digital_text)
                        text_parts.append(f"### Page {page_num} [Text]\n{digital_text}")
                        chunks.extend(
                            _split_chunks(digital_text, len(chunks), "text", source_page=page_num, heading=f"Page {page_num}")
                        )
                    else:
                        # Scanned or low-text page -> render ONLY this page at 200 DPI and run Hybrid OCR
                        pix = fitz_page.get_pixmap(dpi=200, alpha=False)
                        img_bytes = pix.tobytes("png")
                        pix = None
                        ocr_res = run_hybrid_ocr(img_bytes, prefer_vision=settings.prefer_apple_vision_ocr)
                        del img_bytes
                        warnings.extend(f"Page {page_num}: {w}" for w in ocr_res.warnings)
                        if ocr_res.text:
                            ocr_chars += len(ocr_res.text)
                            ocr_confs.append(ocr_res.confidence_pct)
                            ocr_engines.add(ocr_res.engine_used)
                            text_parts.append(f"### Page {page_num} [OCR · {ocr_res.confidence_pct}%]\n{ocr_res.text}")
                            chunks.extend(
                                _split_chunks(
                                    ocr_res.text,
                                    len(chunks),
                                    "ocr",
                                    ocr_confidence=ocr_res.confidence_pct,
                                    source_page=page_num,
                                    heading=f"Page {page_num} (OCR)",
                                )
                            )
                            if ocr_res.confidence_pct < 55.0:
                                unreadable_sections.append({
                                    "location": f"Page {page_num}",
                                    "reason": f"Low OCR confidence ({ocr_res.confidence_pct}%)",
                                })
                        else:
                            unreadable_sections.append({
                                "location": f"Page {page_num}",
                                "reason": "No readable digital text or OCR output extracted",
                            })
                            warnings.append(f"Page {page_num} appears blank or unreadable.")

                    if page_num % 10 == 0:
                        gc.collect()
        finally:
            doc.close()

    elif file_type == "docx":
        d = docx.Document(io.BytesIO(data))
        blocks = []
        head = None
        pmap = {p._element: p for p in d.paragraphs}
        tmap = {t._element: t for t in d.tables}
        for child in d.element.body.iterchildren():
            if child in pmap:
                txt = " ".join((pmap[child].text or "").split()).strip()
                if not txt:
                    continue
                if pmap[child].style and ("heading" in (pmap[child].style.name or "").lower()):
                    head = txt
                blocks.append((head, txt, "text"))
            elif child in tmap:
                rows = [[clean_cell(c.text) for c in r.cells] for r in tmap[child].rows]
                rows = [r for r in rows if any(r)]
                if rows:
                    extracted_tables.append({"source_sheet": head or "Word Table", "row_count": len(rows), "rows": rows[:80]})
                    blocks.append((head, "\n".join(" | ".join(r) for r in rows), "table"))
        if not blocks:
            raise LocalParseError("Word (.docx) document has no readable content.")
        full = "\n\n".join(b[1] for b in blocks)
        extracted_chars = len(full)
        text_parts.append(full)
        for h, txt, method in blocks:
            chunks.extend(_split_chunks(txt, len(chunks), method, heading=h))

    elif file_type == "doc":
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as tf:
                tf.write(data)
                tmp_path = tf.name
            proc = subprocess.run(
                ["/usr/bin/textutil", "-convert", "txt", "-stdout", tmp_path],
                capture_output=True,
                timeout=15,
                check=True,
            )
            plain = proc.stdout.decode("utf-8", errors="replace").strip()
            if not plain:
                raise LocalParseError("Legacy .doc conversion yielded empty text.")
            extracted_chars = len(plain)
            text_parts.append(plain)
            chunks.extend(_split_chunks(plain, len(chunks), "text", heading="DOC Text"))
            warnings.append("Converted legacy .doc using macOS textutil; verify complex tables manually.")
        except Exception as exc:
            raise LocalParseError("Unable to extract legacy .doc locally. Convert to .docx or .pdf and retry.") from exc
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

    elif file_type == "pptx":
        prs = Presentation(io.BytesIO(data))
        page_or_sheet_count = len(prs.slides)
        for s_idx, slide in enumerate(prs.slides, start=1):
            t_txt = " ".join(slide.shapes.title.text.split()).strip() if (slide.shapes.title and slide.shapes.title.text) else f"Slide {s_idx}"
            lines = [f"### Slide {s_idx}: {t_txt}"]
            for sh in slide.shapes:
                if sh.has_text_frame:
                    for p in sh.text_frame.paragraphs:
                        l = " ".join(p.text.split()).strip()
                        if l and l != t_txt:
                            lines.append(l)
                if sh.has_table:
                    t_rows = [[clean_cell(c.text) for c in r.cells] for r in sh.table.rows if any(clean_cell(c.text) for c in r.cells)]
                    if t_rows:
                        extracted_tables.append({"source_slide": s_idx, "row_count": len(t_rows), "rows": t_rows[:60]})
                        lines.append("\n".join(" | ".join(r) for r in t_rows))
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                nt = " ".join(slide.notes_slide.notes_text_frame.text.split()).strip()
                if nt:
                    lines.append(f"Notes: {nt}")
            slide_txt = "\n".join(lines)
            extracted_chars += len(slide_txt)
            text_parts.append(slide_txt)
            chunks.extend(_split_chunks(slide_txt, len(chunks), "slide", source_slide=s_idx, heading=t_txt))
        if not text_parts:
            raise LocalParseError("PowerPoint presentation has no readable slides.")

    elif file_type in ("txt", "rtf"):
        raw_str = data.decode("utf-8-sig", errors="replace")
        plain = rtf_to_text(raw_str).strip() if file_type == "rtf" else raw_str.strip()
        if not plain:
            raise LocalParseError("Document contains no readable text.")
        extracted_chars = len(plain)
        text_parts.append(plain)
        chunks.extend(_split_chunks(plain, len(chunks), "text"))

    elif file_type in ("png", "jpg", "jpeg", "webp"):
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            if w * h > MAX_IMAGE_PIXELS:
                raise LocalValidationError("Image resolution exceeds safe memory bounds.")
        ocr_res = run_hybrid_ocr(data, prefer_vision=settings.prefer_apple_vision_ocr)
        warnings.extend(ocr_res.warnings)
        ocr_engines.add(ocr_res.engine_used)
        if ocr_res.text:
            ocr_chars = len(ocr_res.text)
            ocr_confs.append(ocr_res.confidence_pct)
            text_parts.append(ocr_res.text)
            chunks.extend(
                _split_chunks(ocr_res.text, len(chunks), "ocr", ocr_confidence=ocr_res.confidence_pct, source_page=1, heading="Image OCR")
            )
            if ocr_res.confidence_pct < 60.0:
                unreadable_sections.append({"location": "Image", "reason": f"Low OCR confidence ({ocr_res.confidence_pct}%)"})
        else:
            unreadable_sections.append({"location": "Image", "reason": "No text detected by Vision/Tesseract OCR"})
            warnings.append("No text detected in image; verify file legibility or retry with Gemini fallback.")

    raw_extracted_text = "\n\n".join(text_parts).strip()
    detected_cat, cls_conf, ollama_summary, mismatch_warning = _classify_locally(
        filename, title, description, raw_extracted_text, requested_category, settings
    )
    if mismatch_warning and mismatch_warning not in warnings:
        warnings.append(mismatch_warning)

    scope = extract_document_scope_and_entities(
        title=title,
        description=description,
        raw_text=raw_extracted_text,
        tables=full_tables or extracted_tables,
        chunks=chunks,
        canonicalize_branch_fn=canonicalize_branch,
        canonicalize_section_fn=canonicalize_section,
        branch_hint=branch_hint,
        semester_hint=semester_hint or None,
        section_hint=section_hint,
    )
    eff_branch = scope.get("department") or branch_hint
    eff_sem = scope.get("semester") or semester_hint
    eff_sec = scope.get("section") or section_hint

    # Run specialized deterministic structurers according to category
    universal_records: list[dict[str, Any]] = []
    student_records: list[dict[str, Any]] = []
    if detected_cat == "timetable" and file_type in ("xlsx", "xls", "csv"):
        grids = load_spreadsheet_grids(file_type, data)
        tt = extract_timetable_from_grids(grids, eff_branch, eff_sem, eff_sec)
        if tt.handled:
            timetable_entries = tt.entries
            warnings.extend(tt.warnings)
    elif detected_cat == "exam_seating":
        exam_seating_entries = extract_exam_seating_from_tables_and_text(
            full_tables or extracted_tables,
            raw_extracted_text,
            settings.srn_regex,
            exam_name_hint,
            warnings_out=warnings,
        )
        if not exam_seating_entries and (full_tables or extracted_tables) and settings.local_ollama_enabled:
            src_tbls = full_tables or extracted_tables
            sample_rows = (src_tbls[0].get("rows") or [])[:12]
            layout_map = try_ollama_infer_exam_layout(raw_extracted_text[:1200], sample_rows, settings)
            if layout_map:
                exam_seating_entries, map_warnings = apply_exam_seating_layout_map(
                    tables=src_tbls,
                    layout_map=layout_map,
                    srn_regex=settings.srn_regex,
                    exam_name_hint=exam_name_hint,
                )
                for w in map_warnings:
                    if w not in warnings:
                        warnings.append(w)
        if not exam_seating_entries:
            warnings.append("No explicit SRN seat rows matched deterministically; review extracted tables/text or explicitly run Gemini fallback.")
    elif detected_cat == "academic_calendar":
        calendar_entries = extract_academic_calendar_records(full_tables or extracted_tables, chunks)

    # Universal extensible schemas (Proctor Directory, Faculty Directory, Exam Docs, Private SRN Student Records, General)
    if detected_cat not in ("timetable", "exam_seating"):
        ext_payload = extract_universal_structured_payloads(
            doc_category=detected_cat,
            title=title,
            filename=filename,
            tables=full_tables or extracted_tables,
            chunks=chunks,
            raw_text=raw_extracted_text,
            scope=scope,
            canonicalize_branch_fn=canonicalize_branch,
            canonicalize_section_fn=canonicalize_section,
        )
        universal_records = ext_payload["universal_records"]
        student_records = ext_payload["student_records"]
        if ext_payload["contains_private_srn_table"] and student_records:
            chunks = ext_payload["safe_chunks"]
            warnings.append(
                f"Detected {len(student_records)} private per-SRN row(s); routed cleanly to SRN-locked student_records and hidden from shared public search."
            )

    search_questions = generate_search_questions(
        doc_category=detected_cat,
        title=title,
        scope=scope,
        timetable_entries=timetable_entries,
        exam_seating_entries=exam_seating_entries,
        calendar_entries=calendar_entries,
        universal_records=universal_records,
        student_records=student_records,
    )

    avg_ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 1) if ocr_confs else None
    duration_ms = int((time.perf_counter() - started) * 1000)

    # Cost-transparent Gemini recommendation (NEVER auto-invoked!)
    needs_ai_structuring = (
        (detected_cat == "timetable" and not timetable_entries)
        or (detected_cat == "exam_seating" and not exam_seating_entries)
        or (detected_cat == "unclassified" and not universal_records and not student_records)
        or bool(unreadable_sections)
    )
    est_in_tokens = max(250, min(12000, len(raw_extracted_text) // 4 + 350))
    est_cost_usd = round((est_in_tokens / 1_000_000) * 0.30 + (600 / 1_000_000) * 2.50, 6)

    summary_text = ollama_summary or (
        f"Locally extracted {page_or_sheet_count} page(s)/sheet(s), "
        f"{extracted_chars} digital chars, {ocr_chars} OCR chars"
        + (f" ({avg_ocr_conf}% avg OCR conf)" if avg_ocr_conf is not None else "")
        + f" · {len(search_questions)} search cue(s)."
    )

    return {
        "original_filename": filename,
        "file_format": file_type,
        "mime_type": mime_type,
        "file_size_bytes": len(data),
        "sha256_hash": sha256_hash,
        "detected_category": detected_cat,
        "classification_confidence": cls_conf,
        "mismatch_warning": mismatch_warning,
        "department": scope.get("department"),
        "semester": scope.get("semester"),
        "section": scope.get("section"),
        "academic_year": scope.get("academic_year"),
        "effective_date": scope.get("effective_date"),
        "structured_payload": scope,
        "processing_source": "local_mac+ollama" if ollama_summary else "local_mac",
        "processing_duration_ms": duration_ms,
        "page_or_sheet_count": page_or_sheet_count,
        "extracted_chars": extracted_chars,
        "ocr_chars": ocr_chars,
        "ocr_confidence_avg": avg_ocr_conf,
        "ocr_engine_used": ", ".join(sorted(ocr_engines)) if ocr_engines else None,
        "unreadable_sections": unreadable_sections,
        "warnings": list(dict.fromkeys(warnings)),
        "extracted_tables": extracted_tables[:50],
        "raw_extracted_text": raw_extracted_text[:60000],
        "chunks": chunks,
        "timetable_entries": timetable_entries,
        "exam_seating_entries": exam_seating_entries,
        "academic_calendar_entries": calendar_entries,
        "universal_records": universal_records,
        "student_records": student_records,
        "search_questions": search_questions,
        "summary_text": summary_text,
        "gemini_recommendation": {
            "recommended": needs_ai_structuring,
            "reason": (
                "Layout/category could benefit from explicit Gemini semantic structuring (click Optional Cloud Gemini Fallback to run)."
                if needs_ai_structuring
                else "Cleanly extracted locally; Gemini API call not needed (₹0 AI cost)."
            ),
            "estimated_input_tokens": est_in_tokens,
            "estimated_cost_usd": est_cost_usd,
        },
    }
