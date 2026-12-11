import { getFreshIdToken } from './firebase';
import type { LocalProcessResult } from './localProcessor';
import type {
  AcademicCalendarEntry,
  AskResponse,
  AuthMeResponse,
  DocCategory,
  DocumentDetail,
  DocumentSummary,
  ExamSeatingEntry,
  SearchQuestionEntry,
  StudentProfile,
  StudentRecordEntry,
  TimetableEntry,
  UniversalRecordEntry,
  UsageSummary,
} from '../types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

const DEFAULT_TIMEOUT_MS = 60_000;
const UPLOAD_TIMEOUT_MS = 95_000;

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(504, 'Request timed out. The server took too long to respond — please click Retry.');
    }
    throw new ApiError(0, 'Network error. Unable to reach Saptha AI server — please check your internet and retry.');
  } finally {
    window.clearTimeout(timer);
  }
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  onSlow?: (slow: boolean) => void,
  timeoutMs: number = DEFAULT_TIMEOUT_MS
): Promise<T> {
  const slowTimer = onSlow
    ? window.setTimeout(() => onSlow(true), 3500)
    : null;

  try {
    const token = await getFreshIdToken();
    const headers = new Headers(options.headers || {});
    headers.set('Authorization', `Bearer ${token}`);
    if (!(options.body instanceof FormData) && !headers.has('Content-Type') && options.body) {
      headers.set('Content-Type', 'application/json');
    }

    const res = await fetchWithTimeout(`${API_BASE}${path}`, { ...options, headers }, timeoutMs);

    // Retry once with refreshed ID token if token just expired.
    if (res.status === 401) {
      const freshToken = await getFreshIdToken(true);
      headers.set('Authorization', `Bearer ${freshToken}`);
      const retry = await fetchWithTimeout(`${API_BASE}${path}`, { ...options, headers }, timeoutMs);
      if (!retry.ok) {
        const body = await retry.json().catch(() => ({}));
        throw new ApiError(retry.status, body.detail || 'Authentication failed.');
      }
      return (await retry.json()) as T;
    }

    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body.detail || `Request failed (${res.status}).`);
    }
    return (await res.json()) as T;
  } finally {
    if (slowTimer !== null) {
      window.clearTimeout(slowTimer);
      onSlow?.(false);
    }
  }
}

export const api = {
  getMe(mode?: 'student' | 'admin', onSlow?: (s: boolean) => void) {
    const q = mode ? `?mode=${mode}` : '';
    return apiRequest<AuthMeResponse>(`/api/auth/me${q}`, {}, onSlow, DEFAULT_TIMEOUT_MS);
  },

  saveProfile(
    payload: {
      full_name: string;
      branch: string;
      semester: number;
      section: string;
      srn: string;
    },
    onSlow?: (s: boolean) => void
  ) {
    return apiRequest<StudentProfile>(
      '/api/student/profile',
      { method: 'PUT', body: JSON.stringify(payload) },
      onSlow,
      DEFAULT_TIMEOUT_MS
    );
  },

  askSapthaAI(question: string, onSlow?: (s: boolean) => void) {
    return apiRequest<AskResponse>(
      '/api/student/ask',
      { method: 'POST', body: JSON.stringify({ question }) },
      onSlow,
      DEFAULT_TIMEOUT_MS
    );
  },

  listDocuments(category?: string) {
    const q = category ? `?category=${encodeURIComponent(category)}` : '';
    return apiRequest<{ documents: DocumentSummary[] }>(`/api/admin/documents${q}`);
  },

  uploadDocument(form: FormData, onSlow?: (s: boolean) => void) {
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      '/api/admin/documents/upload',
      { method: 'POST', body: form },
      onSlow,
      UPLOAD_TIMEOUT_MS
    );
  },

  ingestLocalDocument(
    file: File,
    title: string,
    extraction: LocalProcessResult,
    onSlow?: (s: boolean) => void,
    metadata?: {
      description?: string;
      academicYearHint?: string;
    }
  ) {
    const form = new FormData();
    form.append('file', file);
    form.append('title', title);
    form.append('extraction_json', JSON.stringify(extraction));
    if (metadata?.description) form.append('description', metadata.description);
    if (metadata?.academicYearHint) form.append('academic_year_hint', metadata.academicYearHint);
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      '/api/admin/documents/ingest-local',
      { method: 'POST', body: form },
      onSlow,
      UPLOAD_TIMEOUT_MS
    );
  },

  runGeminiFallback(
    docId: string,
    options: { docCategory?: DocCategory } = {},
    onSlow?: (s: boolean) => void
  ) {
    const params = new URLSearchParams({ confirm: 'true' });
    if (options.docCategory) params.set('doc_category', options.docCategory);
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      `/api/admin/documents/${docId}/gemini-fallback?${params.toString()}`,
      { method: 'POST' },
      onSlow,
      UPLOAD_TIMEOUT_MS
    );
  },

  reprocessDocument(docId: string, onSlow?: (s: boolean) => void) {
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      `/api/admin/documents/${docId}/reprocess`,
      { method: 'POST' },
      onSlow,
      UPLOAD_TIMEOUT_MS
    );
  },

  getDocumentDetail(docId: string) {
    return apiRequest<DocumentDetail>(`/api/admin/documents/${docId}`);
  },

  saveReviewDraft(
    docId: string,
    payload: {
      doc_category?: DocCategory;
      description?: string | null;
      department?: string | null;
      semester?: number | null;
      section?: string | null;
      academic_year?: string | null;
      effective_date?: string | null;
      timetable_entries?: TimetableEntry[];
      exam_seating_entries?: ExamSeatingEntry[];
      academic_calendar_entries?: AcademicCalendarEntry[];
      universal_records?: UniversalRecordEntry[];
      student_records?: StudentRecordEntry[];
      search_questions?: SearchQuestionEntry[];
    }
  ) {
    return apiRequest<DocumentDetail>(`/api/admin/documents/${docId}/review`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  approveDocument(docId: string, options: { docCategory?: DocCategory } = {}) {
    return apiRequest<{ approved: boolean; document: DocumentDetail }>(
      `/api/admin/documents/${docId}/approve`,
      {
        method: 'POST',
        body: JSON.stringify(options.docCategory ? { doc_category: options.docCategory } : {}),
      }
    );
  },

  publishDocument(
    docId: string,
    options: { replacePreviousExam?: boolean; docCategory?: DocCategory } = {}
  ) {
    const q = options.replacePreviousExam === false ? '?replace_previous_exam=false' : '?replace_previous_exam=true';
    return apiRequest<{ published: Record<string, unknown>; document: DocumentDetail }>(
      `/api/admin/documents/${docId}/publish${q}`,
      {
        method: 'POST',
        body: JSON.stringify(options.docCategory ? { doc_category: options.docCategory } : {}),
      }
    );
  },

  archiveDocument(docId: string) {
    return apiRequest<{ archived: boolean; document: DocumentDetail }>(
      `/api/admin/documents/${docId}/archive`,
      { method: 'POST' }
    );
  },

  replaceDocument(docId: string, form: FormData, onSlow?: (s: boolean) => void) {
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      `/api/admin/documents/${docId}/replace`,
      { method: 'POST', body: form },
      onSlow,
      UPLOAD_TIMEOUT_MS
    );
  },

  async downloadTemplate(format: 'xlsx' | 'docx') {
    const token = await getFreshIdToken();
    const res = await fetchWithTimeout(
      `${API_BASE}/api/admin/template?format=${format}`,
      { headers: { Authorization: `Bearer ${token}` } },
      DEFAULT_TIMEOUT_MS
    );
    if (!res.ok) {
      throw new ApiError(res.status, `Failed to download ${format.toUpperCase()} template.`);
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `saptha_ai_document_template.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  },

  deleteDocument(docId: string) {
    return apiRequest<{ deleted: boolean }>(`/api/admin/documents/${docId}`, { method: 'DELETE' });
  },

  getUsage() {
    return apiRequest<UsageSummary>('/api/admin/usage');
  },

  getAuditLogs() {
    return apiRequest<{ logs: Array<{ action: string; admin_email: string; created_at: string }> }>('/api/admin/audit-logs');
  },

  getAdminConfig() {
    return apiRequest<{ srn_regex: string }>('/api/admin/config');
  },

  updateSrnRegex(pattern: string) {
    return apiRequest<{ srn_regex: string }>('/api/admin/config/srn-regex', {
      method: 'PUT',
      body: JSON.stringify({ pattern }),
    });
  },
};
