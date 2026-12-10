import { getFreshIdToken } from './firebase';
import type {
  AskResponse,
  AuthMeResponse,
  DocumentDetail,
  DocumentSummary,
  ExamSeatingEntry,
  StudentProfile,
  TimetableEntry,
  UsageSummary,
} from '../types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  onSlow?: (slow: boolean) => void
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

    const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

    // Retry once with refreshed ID token if token just expired.
    if (res.status === 401) {
      const freshToken = await getFreshIdToken(true);
      headers.set('Authorization', `Bearer ${freshToken}`);
      const retry = await fetch(`${API_BASE}${path}`, { ...options, headers });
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
    return apiRequest<AuthMeResponse>(`/api/auth/me${q}`, {}, onSlow);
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
      onSlow
    );
  },

  askSapthaAI(question: string, onSlow?: (s: boolean) => void) {
    return apiRequest<AskResponse>(
      '/api/student/ask',
      { method: 'POST', body: JSON.stringify({ question }) },
      onSlow
    );
  },

  listDocuments(category?: 'timetable' | 'exam_seating') {
    const q = category ? `?category=${category}` : '';
    return apiRequest<{ documents: DocumentSummary[] }>(`/api/admin/documents${q}`);
  },

  uploadDocument(form: FormData, onSlow?: (s: boolean) => void) {
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      '/api/admin/documents/upload',
      { method: 'POST', body: form },
      onSlow
    );
  },

  reprocessDocument(docId: string, onSlow?: (s: boolean) => void) {
    return apiRequest<{ document: DocumentDetail; extraction: Record<string, unknown> }>(
      `/api/admin/documents/${docId}/reprocess`,
      { method: 'POST' },
      onSlow
    );
  },

  getDocumentDetail(docId: string) {
    return apiRequest<DocumentDetail>(`/api/admin/documents/${docId}`);
  },

  saveReviewDraft(
    docId: string,
    payload: {
      timetable_entries?: TimetableEntry[];
      exam_seating_entries?: ExamSeatingEntry[];
    }
  ) {
    return apiRequest<DocumentDetail>(`/api/admin/documents/${docId}/review`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  publishDocument(
    docId: string,
    options: { replacePreviousExam?: boolean } = {}
  ) {
    const q = options.replacePreviousExam === false ? '?replace_previous_exam=false' : '?replace_previous_exam=true';
    return apiRequest<{ published: Record<string, unknown>; document: DocumentDetail }>(
      `/api/admin/documents/${docId}/publish${q}`,
      { method: 'POST', body: JSON.stringify({}) }
    );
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
