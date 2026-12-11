export type UserRole = 'student' | 'admin';

export type DocCategory =
  | 'timetable'
  | 'exam_seating'
  | 'exam_timetable'
  | 'exam_document'
  | 'proctor_directory'
  | 'fee_rules'
  | 'academic_calendar'
  | 'university_notice'
  | 'circular'
  | 'subject_notes'
  | 'question_bank'
  | 'assignment'
  | 'syllabus'
  | 'attendance'
  | 'faculty_info'
  | 'rules'
  | 'unclassified';

export type DocumentStatus =
  | 'uploaded'
  | 'validating'
  | 'extracting'
  | 'analysing'
  | 'classifying'
  | 'structuring'
  | 'validating_records'
  | 'extraction_completed'
  | 'needs_review'
  | 'review_ready'
  | 'approved'
  | 'processing'
  | 'awaiting_cloud_ai'
  | 'published'
  | 'failed'
  | 'archived';

export interface BranchOption {
  code: string;
  label: string;
  section_prefix?: string;
}

export interface DocCategoryOption {
  code: DocCategory;
  label: string;
}

export interface CatalogData {
  branches: BranchOption[];
  semesters: number[];
  sections: string[];
  sections_by_branch: Record<string, string[]>;
  doc_categories?: DocCategoryOption[];
  srn_regex: string;
  srn_example: string;
}

export interface AuthUser {
  id: string;
  firebase_uid: string;
  email: string;
  role: UserRole;
  profile_completed: boolean;
}

export interface StudentProfile {
  full_name: string;
  branch: string;
  semester: number;
  section: string;
  srn: string;
  admission_year?: number | null;
  updated_at?: string | null;
}

export interface AuthMeResponse {
  user: AuthUser;
  profile: StudentProfile | null;
  catalog: CatalogData;
}

export interface SourceReference {
  document_id: string;
  title: string;
  doc_category: string;
  version_number: number;
  source_location?: string | null;
}

export interface AskResponse {
  answer: string;
  source_type: 'university_records' | 'hybrid' | 'general_knowledge' | 'unavailable';
  used_ai: boolean;
  model_used?: string | null;
  references: SourceReference[];
  ist_timestamp: string;
}

export interface DocumentSummary {
  id: string;
  doc_category: DocCategory;
  title: string;
  original_filename: string;
  mime_type: string;
  file_format?: string | null;
  description?: string | null;
  summary_text?: string | null;
  classification_confidence?: string | null;
  department?: string | null;
  semester?: number | null;
  section?: string | null;
  academic_year?: string | null;
  effective_date?: string | null;
  mismatch_warning?: string | null;
  structured_payload?: Record<string, unknown> | null;
  approved_by?: string | null;
  approved_at?: string | null;
  archived_at?: string | null;
  storage_provider?: string | null;
  storage_key?: string | null;
  processing_source?: string | null;
  page_or_sheet_count?: number | null;
  extracted_chars?: number | null;
  ocr_chars?: number | null;
  ocr_confidence_avg?: number | null;
  processing_duration_ms?: number | null;
  file_size_bytes: number;
  status: DocumentStatus;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
  version_id: string;
  version_number: number;
  is_published: boolean;
  published_at?: string | null;
  flagged_count?: number | null;
  model_used?: string | null;
  chunk_count?: number | null;
  entry_count?: number | null;
}

export interface TimetableEntry {
  id?: string;
  academic_term?: string | null;
  branch: string;
  semester: number;
  section: string;
  day_of_week: number;
  subject_name: string;
  subject_code?: string | null;
  start_time: string;
  end_time: string;
  classroom?: string | null;
  faculty?: string | null;
  source_sheet?: string | null;
  source_row?: number | null;
  source_cell?: string | null;
  confidence?: string;
  needs_review: boolean;
  review_note?: string | null;
}

export interface ExamSeatingEntry {
  id?: string;
  exam_name?: string | null;
  exam_date?: string | null;
  start_time?: string | null;
  end_time?: string | null;
  srn: string;
  student_name?: string | null;
  subject_name?: string | null;
  subject_code?: string | null;
  room_number?: string | null;
  seat_number?: string | null;
  block_or_floor?: string | null;
  source_sheet?: string | null;
  source_row?: number | null;
  source_cell?: string | null;
  confidence?: string;
  needs_review: boolean;
  review_note?: string | null;
}

export interface UniversalRecordEntry {
  id?: string;
  record_type: string;
  title: string;
  branch?: string | null;
  semester?: number | null;
  section?: string | null;
  event_date?: string | null;
  details?: Record<string, unknown>;
  summary_text: string;
  source_sheet?: string | null;
  source_page?: number | null;
  source_slide?: number | null;
  source_row?: number | null;
  source_cell?: string | null;
  confidence?: string;
  needs_review: boolean;
  review_note?: string | null;
}

export interface AcademicCalendarEntry {
  id?: string;
  event_title: string;
  event_type: string;
  start_date?: string | null;
  end_date?: string | null;
  branch?: string | null;
  semester?: number | null;
  details?: string | null;
  source_sheet?: string | null;
  source_page?: number | null;
  source_row?: number | null;
  source_cell?: string | null;
  confidence?: string;
  needs_review: boolean;
  review_note?: string | null;
}

export interface DocumentChunkPreview {
  id: string;
  chunk_index: number;
  heading?: string | null;
  source_sheet?: string | null;
  source_page?: number | null;
  source_slide?: number | null;
  source_row?: number | null;
  source_cell?: string | null;
  extraction_method?: string | null;
  ocr_confidence?: number | null;
  chunk_text: string;
}

export interface StudentRecordEntry {
  id?: string;
  srn: string;
  record_category: string;
  title: string;
  data: Record<string, unknown>;
  as_of_date?: string | null;
  source_sheet?: string | null;
  source_row?: number | null;
  source_cell?: string | null;
  confidence?: string | null;
  needs_review?: boolean;
  review_note?: string | null;
}

export interface SearchQuestionEntry {
  id?: string;
  question_text: string;
  keywords_text?: string;
  doc_category?: string | null;
  branch?: string | null;
  semester?: number | null;
  section?: string | null;
  answer_hint_type?: string | null;
}

export interface DocumentDetail extends DocumentSummary {
  job?: {
    model_used?: string;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
    flagged_count: number;
    warnings: string[];
  } | null;
  unreadable_sections?: Array<{ location?: string; reason?: string }>;
  extracted_tables?: Array<{
    source_sheet?: string;
    source_page?: number;
    row_count?: number;
    rows?: string[][];
  }>;
  raw_extracted_text?: string | null;
  entries: (TimetableEntry | ExamSeatingEntry)[];
  academic_calendar_entries?: AcademicCalendarEntry[];
  universal_records?: UniversalRecordEntry[];
  student_records?: StudentRecordEntry[];
  search_questions?: SearchQuestionEntry[];
  chunks?: DocumentChunkPreview[];
}

export interface UsageSummary {
  totals: {
    calls: number;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
    estimated_cost_inr: number;
  };
  recent: Array<{
    feature: string;
    model: string;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
    latency_ms: number;
    created_at: string;
  }>;
}
