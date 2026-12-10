export type UserRole = 'student' | 'admin';

export interface BranchOption {
  code: string;
  label: string;
  section_prefix?: string;
}

export interface CatalogData {
  branches: BranchOption[];
  semesters: number[];
  sections: string[];
  sections_by_branch: Record<string, string[]>;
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
  doc_category: 'timetable' | 'exam_seating';
  version_number: number;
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
  doc_category: 'timetable' | 'exam_seating';
  title: string;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  status: 'uploaded' | 'processing' | 'review_ready' | 'published' | 'failed' | 'archived';
  error_message?: string | null;
  created_at: string;
  updated_at: string;
  version_id: string;
  version_number: number;
  is_published: boolean;
  published_at?: string | null;
  flagged_count?: number | null;
  model_used?: string | null;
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
  confidence?: string;
  needs_review: boolean;
  review_note?: string | null;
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
  entries: (TimetableEntry | ExamSeatingEntry)[];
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
