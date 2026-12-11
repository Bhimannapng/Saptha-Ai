"""Pydantic API schemas and structured Gemini extraction models."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


ConfidenceLevel = Literal["high", "medium", "low"]
DocCategory = str
DocumentStatus = Literal[
    "uploaded",
    "validating",
    "extracting",
    "analysing",
    "classifying",
    "structuring",
    "validating_records",
    "processing",
    "awaiting_cloud_ai",
    "extraction_completed",
    "needs_review",
    "review_ready",
    "approved",
    "published",
    "failed",
    "archived",
]


class UserResponse(BaseModel):
    """Authenticated user representation returned to the frontend."""

    id: str
    firebase_uid: str
    email: str
    role: Literal["student", "admin"]
    profile_completed: bool


class StudentProfileData(BaseModel):
    """Stored student profile fields."""

    full_name: str
    branch: str
    semester: int
    section: str
    srn: str
    admission_year: int | None = None
    updated_at: datetime | None = None


class StudentProfileRequest(BaseModel):
    """Payload to create or update a student's academic profile."""

    full_name: str = Field(min_length=2, max_length=120)
    branch: str = Field(min_length=2, max_length=60)
    semester: int = Field(ge=1, le=8)
    section: str = Field(min_length=1, max_length=20)
    srn: str = Field(min_length=6, max_length=24)

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 2:
            raise ValueError("Full Name must be at least 2 characters.")
        return cleaned


class AuthMeResponse(BaseModel):
    """Response for GET /api/auth/me containing identity, profile, and catalog options."""

    user: UserResponse
    profile: StudentProfileData | None = None
    catalog: dict


class AskRequest(BaseModel):
    """Student natural-language question request."""

    question: str = Field(min_length=1, max_length=1000)


class SourceReference(BaseModel):
    """Citation to an uploaded university document version."""

    document_id: str
    title: str
    doc_category: str
    version_number: int
    source_location: str | None = None


class AskResponse(BaseModel):
    """Structured answer returned to Ask Saptha AI."""

    answer: str
    source_type: Literal["university_records", "hybrid", "general_knowledge", "unavailable"]
    used_ai: bool
    model_used: str | None = None
    references: list[SourceReference] = Field(default_factory=list)
    ist_timestamp: str


class TimetableEntryExtracted(BaseModel):
    """Single timetable slot extracted by Gemini or parsed from spreadsheet."""

    academic_term: str | None = Field(default=None, description="Semester or academic term if mentioned")
    branch: str = Field(description="Branch name/code e.g. CSE, CSE (AI & ML), ECE")
    semester: int | None = Field(default=None, description="Semester number 1-8 if explicitly stated")
    section: str = Field(description="Section code e.g. CSE01, CSEAI02, CIVIL02")
    day_of_week: int = Field(ge=0, le=6, description="0=Monday, 1=Tuesday, ..., 5=Saturday, 6=Sunday")
    subject_name: str
    subject_code: str | None = None
    start_time: str = Field(description="24-hour HH:MM format e.g. 09:00 or 14:15")
    end_time: str = Field(description="24-hour HH:MM format e.g. 10:00 or 16:15")
    classroom: str | None = Field(default=None, description="Room or lab identifier; null if unclear")
    faculty: str | None = Field(default=None, description="Faculty name/initials if available")
    source_sheet: str | None = None
    source_row: int | None = None
    source_cell: str | None = None
    confidence: ConfidenceLevel = "high"
    needs_review: bool = False
    review_note: str | None = None


class TimetableExtractionResult(BaseModel):
    """Full structured timetable payload extracted from a document."""

    document_branch_hint: str | None = None
    document_semester_hint: int | None = None
    document_section_hint: str | None = None
    academic_term: str | None = None
    entries: list[TimetableEntryExtracted] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TableLayoutMap(BaseModel):
    """Compact ~300-token layout mapping inferred by AI for non-standard tabular seating files."""

    header_row_index: int | None = Field(default=None, description="0-based index of header row if present")
    srn_col: int | None = Field(default=None, description="0-based column index containing SRNs/USNs")
    room_col: int | None = Field(default=None, description="0-based column index for Room/Hall")
    seat_col: int | None = Field(default=None, description="0-based column index for Seat/Bench")
    name_col: int | None = Field(default=None, description="0-based column index for Student Name")
    count_col: int | None = Field(default=None, description="0-based column index for student count")
    section_col: int | None = Field(default=None, description="0-based column index for section/branch")
    date_col: int | None = Field(default=None, description="0-based column index for exam date")
    time_col: int | None = Field(default=None, description="0-based column index for exam time slot")
    subject_col: int | None = Field(default=None, description="0-based column index for subject name")
    subject_code_col: int | None = Field(default=None, description="0-based column index for subject code")
    block_col: int | None = Field(default=None, description="0-based column index for block/floor")
    exam_name: str | None = None
    exam_date: str | None = Field(default=None, description="YYYY-MM-DD from banner if present")
    start_time: str | None = Field(default=None, description="24h HH:MM from banner if present")
    end_time: str | None = Field(default=None, description="24h HH:MM from banner if present")
    subject_name: str | None = None
    subject_code: str | None = None


class ExamSeatingEntryExtracted(BaseModel):
    """Single exam seating record extracted from a document."""

    exam_name: str | None = None
    exam_date: str | None = Field(default=None, description="YYYY-MM-DD if stated, else null")
    start_time: str | None = Field(default=None, description="24-hour HH:MM if stated")
    end_time: str | None = Field(default=None, description="24-hour HH:MM if stated")
    srn: str = Field(description="Student Registration Number e.g. 25SUUBECS0210")
    student_name: str | None = None
    subject_name: str | None = None
    subject_code: str | None = None
    room_number: str | None = None
    seat_number: str | None = None
    block_or_floor: str | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    source_cell: str | None = None
    confidence: ConfidenceLevel = "high"
    needs_review: bool = False
    review_note: str | None = None


class ExamSeatingExtractionResult(BaseModel):
    """Full structured exam seating payload extracted from a document."""

    exam_name_hint: str | None = None
    exam_date_hint: str | None = None
    entries: list[ExamSeatingEntryExtracted] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TimetableDraftEntryUpdate(BaseModel):
    """Admin-editable timetable draft record."""

    id: str | None = None
    academic_term: str | None = None
    branch: str
    semester: int | None = None
    section: str
    day_of_week: int = Field(ge=0, le=6)
    subject_name: str
    subject_code: str | None = None
    start_time: str
    end_time: str
    classroom: str | None = None
    faculty: str | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    source_cell: str | None = None
    needs_review: bool = False
    review_note: str | None = None


class ExamSeatingDraftEntryUpdate(BaseModel):
    """Admin-editable exam seating draft record."""

    id: str | None = None
    exam_name: str | None = None
    exam_date: date | None = None
    start_time: str | None = None
    end_time: str | None = None
    srn: str
    student_name: str | None = None
    subject_name: str | None = None
    subject_code: str | None = None
    room_number: str | None = None
    seat_number: str | None = None
    block_or_floor: str | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    source_cell: str | None = None
    needs_review: bool = False
    review_note: str | None = None


class KeyValueDetail(BaseModel):
    """Typed key-value metadata pair safe for Gemini Developer API response_schema."""

    key: str
    value: str


class UniversalRecordExtracted(BaseModel):
    """Flexible structured record extracted from general university documents."""

    record_type: str = Field(description="e.g. exam_schedule, holiday, notice, syllabus_unit, assignment, faculty, rule, general")
    title: str
    branch: str | None = None
    semester: int | None = None
    section: str | None = None
    event_date: str | None = Field(default=None, description="ISO date YYYY-MM-DD or readable date text")
    details_kv: list[KeyValueDetail] = Field(default_factory=list, description="Additional structured attributes as key-value pairs")
    summary_text: str
    source_sheet: str | None = None
    source_page: int | None = None
    source_slide: int | None = None
    source_row: int | None = None
    source_cell: str | None = None
    confidence: ConfidenceLevel = "high"
    needs_review: bool = False
    review_note: str | None = None


class UniversalDocumentAnalysis(BaseModel):
    """AI classification and structured records extraction result for any university document."""

    detected_category: str = "unclassified"
    title_matches_content: bool = True
    mismatch_reason: str | None = None
    subject_and_purpose: str
    records: list[UniversalRecordExtracted] = Field(default_factory=list)
    generated_search_questions: list[str] = Field(
        default_factory=list,
        description="6 to 15 natural student search questions strictly answerable from facts present in this document",
    )
    warnings: list[str] = Field(default_factory=list)


class UniversalRecordDraftUpdate(BaseModel):
    """Admin-editable structured record for universal documents."""

    id: str | None = None
    record_type: str = "general"
    title: str
    branch: str | None = None
    semester: int | None = None
    section: str | None = None
    event_date: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    summary_text: str
    source_sheet: str | None = None
    source_page: int | None = None
    source_slide: int | None = None
    source_row: int | None = None
    source_cell: str | None = None
    needs_review: bool = False
    review_note: str | None = None


class AcademicCalendarDraftEntryUpdate(BaseModel):
    """Admin-editable relational academic calendar entry."""

    id: str | None = None
    event_title: str
    event_type: str = "academic"
    start_date: date | None = None
    end_date: date | None = None
    branch: str | None = None
    semester: int | None = None
    details: str | None = None
    source_sheet: str | None = None
    source_page: int | None = None
    source_row: int | None = None
    source_cell: str | None = None
    needs_review: bool = False
    review_note: str | None = None


class StudentRecordDraftUpdate(BaseModel):
    """Admin-editable private SRN-locked student record (fees, attendance, marks, etc.)."""

    id: str | None = None
    srn: str
    record_category: str = "general"
    title: str
    data: dict[str, Any] = Field(default_factory=dict)
    as_of_date: date | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    source_cell: str | None = None
    confidence: ConfidenceLevel = "high"
    needs_review: bool = False
    review_note: str | None = None


class SearchQuestionDraftUpdate(BaseModel):
    """Admin-inspectable auto-generated student search cue mapped to an extracted document."""

    id: str | None = None
    question_text: str
    keywords_text: str = ""
    doc_category: str | None = None
    branch: str | None = None
    semester: int | None = None
    section: str | None = None
    answer_hint_type: str = "structured_record"
    target_record_id: str | None = None
    rule_spec: dict[str, Any] = Field(default_factory=dict)


class ReviewUpdateRequest(BaseModel):
    """Admin request to save edited draft entries and metadata before approving/publishing."""

    doc_category: DocCategory | None = None
    description: str | None = None
    department: str | None = None
    semester: int | None = Field(default=None, ge=1, le=8)
    section: str | None = None
    academic_year: str | None = None
    effective_date: date | None = None
    timetable_entries: list[TimetableDraftEntryUpdate] | None = None
    exam_seating_entries: list[ExamSeatingDraftEntryUpdate] | None = None
    academic_calendar_entries: list[AcademicCalendarDraftEntryUpdate] | None = None
    universal_records: list[UniversalRecordDraftUpdate] | None = None
    student_records: list[StudentRecordDraftUpdate] | None = None
    search_questions: list[SearchQuestionDraftUpdate] | None = None


class PublishDocumentRequest(BaseModel):
    """Optional override metadata when publishing a document version."""

    doc_category: DocCategory | None = None
    description: str | None = None
    branch: str | None = None
    semester: int | None = Field(default=None, ge=1, le=8)
    section: str | None = None
    academic_year: str | None = None
    exam_name: str | None = None
    replace_previous_scope: bool = True
