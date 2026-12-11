import { getFreshIdToken } from './firebase';

const LOCAL_PROCESSOR_URL = 'http://127.0.0.1:8765';
const PAIRING_STORAGE_KEY = 'saptha_local_pairing_token';

export interface LocalProcessorHealth {
  running: boolean;
  service: string;
  host: string;
  port: number;
  machine: string;
  ocr: {
    apple_vision_available: boolean;
    tesseract_path: boolean;
  };
  ollama: {
    enabled: boolean;
    model: string;
    available: boolean;
  };
}

export interface LocalPairingResult {
  paired: boolean;
  admin_email: string;
  ocr_apple_vision: boolean;
  ocr_tesseract: boolean;
  ollama: {
    enabled: boolean;
    model: string;
    available: boolean;
  };
}

export interface LocalProcessResult {
  original_filename: string;
  file_format: string;
  mime_type: string;
  file_size_bytes: number;
  sha256_hash: string;
  detected_category: string;
  classification_confidence: string;
  department?: string | null;
  semester?: number | null;
  section?: string | null;
  academic_year?: string | null;
  effective_date?: string | null;
  mismatch_warning?: string | null;
  structured_payload?: Record<string, unknown>;
  processing_source: string;
  processing_duration_ms: number;
  page_or_sheet_count: number;
  extracted_chars: number;
  ocr_chars: number;
  ocr_confidence_avg: number | null;
  ocr_engine_used?: string | null;
  unreadable_sections: Array<Record<string, unknown>>;
  warnings: string[];
  extracted_tables: Array<Record<string, unknown>>;
  raw_extracted_text: string;
  chunks: Array<Record<string, unknown>>;
  timetable_entries: Array<Record<string, unknown>>;
  exam_seating_entries: Array<Record<string, unknown>>;
  academic_calendar_entries: Array<Record<string, unknown>>;
  universal_records: Array<Record<string, unknown>>;
  student_records?: Array<Record<string, unknown>>;
  search_questions?: Array<Record<string, unknown>>;
  summary_text: string;
  gemini_recommendation?: {
    recommended: boolean;
    reason: string;
    estimated_input_tokens?: number;
    estimated_cost_usd?: number;
  };
}

export function getSavedPairingToken(): string {
  try {
    return window.sessionStorage.getItem(PAIRING_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export function savePairingToken(token: string): void {
  try {
    if (token.trim()) {
      window.sessionStorage.setItem(PAIRING_STORAGE_KEY, token.trim());
    } else {
      window.sessionStorage.removeItem(PAIRING_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in restricted browser modes
  }
}

async function fetchLocalWithTimeout(
  path: string,
  init: RequestInit,
  timeoutMs: number
): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(`${LOCAL_PROCESSOR_URL}${path}`, { ...init, signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
  }
}

export const localProcessorClient = {
  async checkHealth(): Promise<LocalProcessorHealth | null> {
    try {
      const res = await fetchLocalWithTimeout('/local/health', { method: 'GET' }, 3000);
      if (!res.ok) return null;
      return (await res.json()) as LocalProcessorHealth;
    } catch {
      return null;
    }
  },

  async verifyPairing(pairingToken: string): Promise<LocalPairingResult> {
    const jwt = await getFreshIdToken();
    const res = await fetchLocalWithTimeout(
      '/local/verify',
      {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${jwt}`,
          'X-Local-Pairing-Token': pairingToken.trim(),
        },
      },
      6000
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `Local processor verification failed (${res.status}).`);
    }
    return (await res.json()) as LocalPairingResult;
  },

  async processDocument(
    file: File,
    options: {
      docCategory: string;
      title: string;
      description?: string;
      branchHint?: string;
      semesterHint?: string;
      sectionHint?: string;
      examNameHint?: string;
      academicYearHint?: string;
      pairingToken: string;
    }
  ): Promise<LocalProcessResult> {
    const jwt = await getFreshIdToken();
    const form = new FormData();
    form.append('file', file);
    form.append('doc_category', options.docCategory);
    form.append('title', options.title);
    if (options.description) form.append('description', options.description);
    if (options.branchHint) form.append('branch_hint', options.branchHint);
    if (options.semesterHint) form.append('semester_hint', options.semesterHint);
    if (options.sectionHint) form.append('section_hint', options.sectionHint);
    if (options.examNameHint) form.append('exam_name_hint', options.examNameHint);
    if (options.academicYearHint) form.append('academic_year_hint', options.academicYearHint);

    const res = await fetchLocalWithTimeout(
      '/local/process',
      {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${jwt}`,
          'X-Local-Pairing-Token': options.pairingToken.trim(),
        },
        body: form,
      },
      120_000
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `Local processing failed (${res.status}).`);
    }
    return (await res.json()) as LocalProcessResult;
  },
};
