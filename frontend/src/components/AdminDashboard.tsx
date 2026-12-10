import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ClipboardList,
  FileSpreadsheet,
  FileText,
  FileUp,
  FolderOpen,
  Layers,
  Loader2,
  LogOut,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import type {
  CatalogData,
  DocCategory,
  DocumentDetail,
  DocumentStatus,
  DocumentSummary,
  ExamSeatingEntry,
  TimetableEntry,
  UniversalRecordEntry,
  UsageSummary,
} from '../types';

type AdminTab = 'add' | 'documents' | 'timetable' | 'exam_seating';
type UploadCategoryChoice = 'timetable' | 'exam_seating' | 'universal';

interface AdminDashboardProps {
  adminEmail: string;
  catalog: CatalogData;
  onSignOut: () => void;
}

const DAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const REVIEW_PAGE_SIZE = 40;

const DEFAULT_CATEGORIES: Array<{ code: DocCategory; label: string }> = [
  { code: 'timetable', label: 'Class Timetable' },
  { code: 'exam_seating', label: 'Exam Seating' },
  { code: 'exam_timetable', label: 'Exam Timetable' },
  { code: 'academic_calendar', label: 'Academic Calendar' },
  { code: 'university_notice', label: 'University Notice' },
  { code: 'circular', label: 'Student Circular' },
  { code: 'subject_notes', label: 'Subject Notes' },
  { code: 'question_bank', label: 'Question Bank' },
  { code: 'assignment', label: 'Assignment' },
  { code: 'syllabus', label: 'Syllabus' },
  { code: 'attendance', label: 'Attendance Document' },
  { code: 'faculty_info', label: 'Faculty Information' },
  { code: 'rules', label: 'University Rules & Regulations' },
  { code: 'unclassified', label: 'Unclassified Document' },
];

function StatusBadge({ status }: { status: DocumentStatus }) {
  const styles: Record<DocumentStatus, string> = {
    published: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    review_ready: 'bg-amber-50 text-amber-800 border-amber-200',
    validating: 'bg-blue-50 text-blue-700 border-blue-200',
    extracting: 'bg-blue-50 text-blue-700 border-blue-200',
    analysing: 'bg-blue-50 text-blue-700 border-blue-200',
    classifying: 'bg-blue-50 text-blue-700 border-blue-200',
    structuring: 'bg-blue-50 text-blue-700 border-blue-200',
    validating_records: 'bg-blue-50 text-blue-700 border-blue-200',
    processing: 'bg-blue-50 text-blue-700 border-blue-200',
    uploaded: 'bg-slate-100 text-slate-700 border-slate-200',
    failed: 'bg-red-50 text-red-700 border-red-200',
    archived: 'bg-slate-100 text-slate-500 border-slate-200',
  };
  const label = status === 'review_ready' ? 'awaiting review' : status.replace(/_/g, ' ');
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize ${styles[status] || styles.uploaded}`}>
      {label}
    </span>
  );
}

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  adminEmail,
  catalog,
  onSignOut,
}) => {
  const categoryOptions = catalog.doc_categories?.length ? catalog.doc_categories : DEFAULT_CATEGORIES;

  const [tab, setTab] = useState<AdminTab>('add');
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [auditLogs, setAuditLogs] = useState<Array<{ action: string; admin_email: string; created_at: string }>>([]);
  const [showSettings, setShowSettings] = useState(false);
  const [srnRegex, setSrnRegex] = useState(catalog.srn_regex);

  // Upload state
  const [uploadMode, setUploadMode] = useState<UploadCategoryChoice>('timetable');
  const [universalCategory, setUniversalCategory] = useState<string>('auto');
  const [title, setTitle] = useState('');
  const [branchHint, setBranchHint] = useState('');
  const [semesterHint, setSemesterHint] = useState('');
  const [sectionHint, setSectionHint] = useState('');
  const [examNameHint, setExamNameHint] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [slowUpload, setSlowUpload] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  // Review & Publish drawer state
  const [reviewDoc, setReviewDoc] = useState<DocumentDetail | null>(null);
  const [reviewCategory, setReviewCategory] = useState<DocCategory>('timetable');
  const [ttDrafts, setTtDrafts] = useState<TimetableEntry[]>([]);
  const [examDrafts, setExamDrafts] = useState<ExamSeatingEntry[]>([]);
  const [universalDrafts, setUniversalDrafts] = useState<UniversalRecordEntry[]>([]);
  const [replacePrevExam, setReplacePrevExam] = useState(true);
  const [savingReview, setSavingReview] = useState(false);
  const [ttFilterSection, setTtFilterSection] = useState('');
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [reviewPage, setReviewPage] = useState(0);
  const [showChunks, setShowChunks] = useState(false);

  const loadIntoReview = (detail: DocumentDetail) => {
    setReviewDoc(detail);
    setReviewCategory(detail.doc_category);
    setTtFilterSection('');
    setFlaggedOnly(false);
    setReviewPage(0);
    setShowChunks(false);
    if (detail.doc_category === 'timetable') {
      setTtDrafts((detail.entries || []) as TimetableEntry[]);
      setExamDrafts([]);
      setUniversalDrafts([]);
    } else if (detail.doc_category === 'exam_seating') {
      setExamDrafts((detail.entries || []) as ExamSeatingEntry[]);
      setTtDrafts([]);
      setUniversalDrafts([]);
    } else {
      setUniversalDrafts(detail.universal_records || []);
      setTtDrafts([]);
      setExamDrafts([]);
    }
  };

  const fetchDocs = useCallback(async () => {
    setLoadingDocs(true);
    try {
      const res = await api.listDocuments();
      setDocs(res.documents);
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Failed to load documents.' });
    } finally {
      setLoadingDocs(false);
    }
  }, []);

  const fetchUsageAndConfig = useCallback(async () => {
    try {
      const [u, cfg, audits] = await Promise.all([api.getUsage(), api.getAdminConfig(), api.getAuditLogs()]);
      setUsage(u);
      setSrnRegex(cfg.srn_regex);
      setAuditLogs(audits.logs.slice(0, 5));
    } catch {
      // Non-critical summary strip
    }
  }, []);

  useEffect(() => {
    fetchDocs();
    fetchUsageAndConfig();
  }, [fetchDocs, fetchUsageAndConfig]);

  const openReview = async (docId: string) => {
    setBanner(null);
    try {
      const detail = await api.getDocumentDetail(docId);
      loadIntoReview(detail);
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Could not load document entries.' });
    }
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setBanner({ type: 'err', text: 'Please select a supported university document first.' });
      return;
    }
    setBanner(null);
    setUploading(true);

    const effectiveCategory =
      uploadMode === 'timetable'
        ? 'timetable'
        : uploadMode === 'exam_seating'
          ? 'exam_seating'
          : universalCategory;

    try {
      const form = new FormData();
      form.append('file', selectedFile);
      form.append('doc_category', effectiveCategory);
      form.append('title', title.trim());
      if (effectiveCategory === 'timetable') {
        if (branchHint) form.append('branch_hint', branchHint);
        if (semesterHint) form.append('semester_hint', semesterHint);
        if (sectionHint) form.append('section_hint', sectionHint);
      } else if (effectiveCategory === 'exam_seating' && examNameHint.trim()) {
        form.append('exam_name_hint', examNameHint.trim());
      }

      const res = await api.uploadDocument(form, setSlowUpload);
      setTitle('');
      setSelectedFile(null);
      await fetchDocs();
      await fetchUsageAndConfig();

      loadIntoReview(res.document);
      if (res.extraction?.duplicate_reused) {
        setBanner({ type: 'ok', text: String(res.extraction.message || 'Duplicate file reused safely.') });
      } else {
        const modeNote = res.extraction?.extraction_mode === 'deterministic' ? ' (deterministic Excel engine · 0 AI tokens)' : '';
        setBanner({
          type: 'ok',
          text: `Document processed cleanly${modeNote}! Review extracted data below and click Confirm & Publish Live.`,
        });
      }
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Upload or extraction failed.' });
      await fetchDocs();
    } finally {
      setUploading(false);
      setSlowUpload(false);
    }
  };

  const handleSaveAndPublish = async (publishNow: boolean) => {
    if (!reviewDoc) return;
    setSavingReview(true);
    setBanner(null);
    try {
      await api.saveReviewDraft(
        reviewDoc.id,
        reviewCategory === 'timetable'
          ? { doc_category: reviewCategory, timetable_entries: ttDrafts }
          : reviewCategory === 'exam_seating'
            ? { doc_category: reviewCategory, exam_seating_entries: examDrafts }
            : { doc_category: reviewCategory, universal_records: universalDrafts }
      );
      if (publishNow) {
        const pub = await api.publishDocument(reviewDoc.id, {
          replacePreviousExam: replacePrevExam,
          docCategory: reviewCategory,
        });
        loadIntoReview(pub.document);
        setBanner({ type: 'ok', text: `"${reviewDoc.title}" is now published live to students!` });
      } else {
        const refreshed = await api.getDocumentDetail(reviewDoc.id);
        loadIntoReview(refreshed);
        setBanner({ type: 'ok', text: 'Draft edits saved.' });
      }
      await fetchDocs();
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Failed to save or publish.' });
    } finally {
      setSavingReview(false);
    }
  };

  const handleDelete = async (doc: DocumentSummary) => {
    if (!window.confirm(`Delete "${doc.title}" and all its extracted records?`)) return;
    try {
      await api.deleteDocument(doc.id);
      if (reviewDoc?.id === doc.id) setReviewDoc(null);
      await fetchDocs();
      setBanner({ type: 'ok', text: `Deleted "${doc.title}".` });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Delete failed.' });
    }
  };

  const handleReprocess = async (docId: string) => {
    setBanner(null);
    try {
      const res = await api.reprocessDocument(docId, setSlowUpload);
      await fetchDocs();
      await fetchUsageAndConfig();
      loadIntoReview(res.document);
      setBanner({ type: 'ok', text: 'Re-extraction complete. Ready for review.' });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Reprocess failed.' });
      await fetchDocs();
    } finally {
      setSlowUpload(false);
    }
  };

  const saveSrnRule = async () => {
    try {
      await api.updateSrnRegex(srnRegex);
      setBanner({ type: 'ok', text: 'SRN validation rule updated.' });
      setShowSettings(false);
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Invalid regex.' });
    }
  };

  const visibleDocs =
    tab === 'timetable'
      ? docs.filter((d) => d.doc_category === 'timetable')
      : tab === 'exam_seating'
        ? docs.filter((d) => d.doc_category === 'exam_seating')
        : docs;

  const ttSections = useMemo(
    () => Array.from(new Set(ttDrafts.map((r) => r.section))).sort(),
    [ttDrafts]
  );

  const filteredTtIndices = useMemo(() => {
    const out: number[] = [];
    ttDrafts.forEach((row, idx) => {
      if (ttFilterSection && row.section !== ttFilterSection) return;
      if (flaggedOnly && !row.needs_review) return;
      out.push(idx);
    });
    return out;
  }, [ttDrafts, ttFilterSection, flaggedOnly]);

  const pagedTtIndices = filteredTtIndices.slice(
    reviewPage * REVIEW_PAGE_SIZE,
    (reviewPage + 1) * REVIEW_PAGE_SIZE
  );

  return (
    <div className="min-h-screen bg-[#F8F9FC]">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <img src="/snpsu-shield.jpg" alt="SNPSU" className="h-9 w-9 rounded-lg object-cover" />
            <div>
              <div className="flex items-center gap-2">
                <span className="font-display text-base font-bold text-[#0B2252]">Saptha AI Admin</span>
                <span className="inline-flex items-center gap-1 rounded-full bg-[#B6915B]/15 px-2 py-0.5 text-[11px] font-semibold text-[#8C6D3F]">
                  <ShieldCheck className="h-3 w-3" /> Authorised
                </span>
              </div>
              <p className="text-xs text-slate-500">{adminEmail}</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setShowSettings((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
            >
              <Settings2 className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Usage & SRN Rule</span>
            </button>
            <button
              type="button"
              onClick={onSignOut}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign out</span>
            </button>
          </div>
        </div>

        {/* 4 Primary V1 Tabs */}
        <div className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-4 sm:px-6 border-t border-slate-100">
          {(
            [
              { id: 'add', label: 'Add Document', icon: FileUp },
              { id: 'documents', label: 'Uploaded Documents', icon: FolderOpen },
              { id: 'timetable', label: 'Timetable', icon: Calendar },
              { id: 'exam_seating', label: 'Exam Seating', icon: ClipboardList },
            ] as const
          ).map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`inline-flex items-center gap-2 border-b-2 px-4 py-3 text-sm font-semibold whitespace-nowrap transition cursor-pointer ${
                  active
                    ? 'border-[#0B2252] text-[#0B2252]'
                    : 'border-transparent text-slate-500 hover:text-slate-800'
                }`}
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </button>
            );
          })}
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6 space-y-6">
        {banner && (
          <div
            className={`flex items-start justify-between gap-3 rounded-2xl border px-4 py-3 text-sm ${
              banner.type === 'ok'
                ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
                : 'border-red-200 bg-red-50 text-red-900'
            }`}
          >
            <div className="flex items-start gap-2">
              {banner.type === 'ok' ? (
                <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0 text-emerald-600" />
              ) : (
                <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0 text-red-600" />
              )}
              <span>{banner.text}</span>
            </div>
            <button type="button" onClick={() => setBanner(null)} className="cursor-pointer">
              <X className="h-4 w-4" />
            </button>
          </div>
        )}

        {showSettings && (
          <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="font-display text-sm font-bold text-[#0B2252]">Gemini API Usage Monitor</h2>
                {usage ? (
                  <p className="text-xs text-slate-600 mt-1">
                    Total Calls: <strong>{usage.totals.calls}</strong> · Input Tokens:{' '}
                    <strong>{usage.totals.input_tokens.toLocaleString()}</strong> · Output Tokens:{' '}
                    <strong>{usage.totals.output_tokens.toLocaleString()}</strong> · Est. Paid Equivalent:{' '}
                    <strong>₹{usage.totals.estimated_cost_inr}</strong> (${usage.totals.estimated_cost_usd})
                  </p>
                ) : (
                  <p className="text-xs text-slate-400">No AI usage recorded yet.</p>
                )}
              </div>
              <div className="flex items-center gap-2">
                <label className="text-xs font-medium text-slate-600">SRN Regex:</label>
                <input
                  type="text"
                  value={srnRegex}
                  onChange={(e) => setSrnRegex(e.target.value)}
                  className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-mono"
                />
                <button
                  type="button"
                  onClick={saveSrnRule}
                  className="rounded-lg bg-[#0B2252] px-3 py-1 text-xs font-semibold text-white cursor-pointer"
                >
                  Save Rule
                </button>
              </div>
            </div>
            {auditLogs.length > 0 && (
              <div className="border-t border-slate-100 pt-3">
                <p className="text-xs font-semibold text-slate-700 mb-1">Recent Admin Activity</p>
                <div className="flex flex-wrap gap-2">
                  {auditLogs.map((a, i) => (
                    <span key={i} className="rounded-lg bg-slate-100 px-2.5 py-1 text-[11px] text-slate-600">
                      {a.action} · {new Date(a.created_at).toLocaleString('en-IN')}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 1: ADD DOCUMENT */}
        {tab === 'add' && (
          <div className="rounded-3xl border border-slate-200 bg-white p-6 sm:p-8 max-w-2xl">
            <h2 className="font-display text-xl font-bold text-[#0B2252]">Upload University Document</h2>
            <p className="mt-1 text-sm text-slate-500">
              Supports timetables, exam seating, notices, circulars, syllabi, calendars, slides, and scanned images. Clean Excel timetables parse deterministically with zero AI calls; you always review before publishing.
            </p>

            <form onSubmit={handleUpload} className="mt-6 space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <button
                  type="button"
                  onClick={() => setUploadMode('timetable')}
                  className={`rounded-2xl border p-3.5 text-left transition cursor-pointer ${
                    uploadMode === 'timetable'
                      ? 'border-[#0B2252] bg-[#0B2252]/[0.04]'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <Calendar className="h-5 w-5 text-[#0B2252] mb-1.5" />
                  <p className="text-sm font-semibold text-slate-900">Timetable</p>
                  <p className="text-xs text-slate-500">Class schedules & rooms</p>
                </button>
                <button
                  type="button"
                  onClick={() => setUploadMode('exam_seating')}
                  className={`rounded-2xl border p-3.5 text-left transition cursor-pointer ${
                    uploadMode === 'exam_seating'
                      ? 'border-[#0B2252] bg-[#0B2252]/[0.04]'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <ClipboardList className="h-5 w-5 text-[#B6915B] mb-1.5" />
                  <p className="text-sm font-semibold text-slate-900">Exam Seating</p>
                  <p className="text-xs text-slate-500">SRN room & seat map</p>
                </button>
                <button
                  type="button"
                  onClick={() => setUploadMode('universal')}
                  className={`rounded-2xl border p-3.5 text-left transition cursor-pointer ${
                    uploadMode === 'universal'
                      ? 'border-[#0B2252] bg-[#0B2252]/[0.04]'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <Layers className="h-5 w-5 text-emerald-700 mb-1.5" />
                  <p className="text-sm font-semibold text-slate-900">Universal Doc</p>
                  <p className="text-xs text-slate-500">Notices, syllabus, PDF, PPTX</p>
                </button>
              </div>

              {uploadMode === 'universal' && (
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1">Document Category</label>
                  <select
                    value={universalCategory}
                    onChange={(e) => setUniversalCategory(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm outline-none focus:border-[#0B2252]"
                  >
                    <option value="auto">Auto-detect Document Category (Recommended)</option>
                    {categoryOptions.map((c) => (
                      <option key={c.code} value={c.code}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">Document Title</label>
                <input
                  type="text"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={
                    uploadMode === 'timetable'
                      ? 'e.g. CSE Sem 3 All Sections Timetable - Odd 2026'
                      : uploadMode === 'exam_seating'
                        ? 'e.g. End Sem Exam Seating Dec 2026'
                        : 'e.g. Academic Calendar / CIE Circular / DS Syllabus'
                  }
                  className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm outline-none focus:border-[#0B2252]"
                />
              </div>

              {uploadMode === 'timetable' ? (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Branch Hint (optional)</label>
                    <select
                      value={branchHint}
                      onChange={(e) => {
                        const nextBranch = e.target.value;
                        setBranchHint(nextBranch);
                        if (nextBranch && sectionHint) {
                          const allowed = catalog.sections_by_branch?.[nextBranch] || [];
                          if (!allowed.includes(sectionHint)) setSectionHint('');
                        }
                      }}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    >
                      <option value="">Auto-detect</option>
                      {catalog.branches.map((b) => (
                        <option key={b.code} value={b.code}>
                          {b.code}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Semester Hint (optional)</label>
                    <select
                      value={semesterHint}
                      onChange={(e) => setSemesterHint(e.target.value)}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    >
                      <option value="">Auto-detect</option>
                      {catalog.semesters.map((s) => (
                        <option key={s} value={s}>
                          Sem {s}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Section Hint (optional)</label>
                    <select
                      value={sectionHint}
                      onChange={(e) => setSectionHint(e.target.value)}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    >
                      <option value="">Auto-detect</option>
                      {(branchHint
                        ? catalog.sections_by_branch?.[branchHint] || []
                        : catalog.sections
                      ).map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              ) : uploadMode === 'exam_seating' ? (
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Exam Name Hint (optional)</label>
                  <input
                    type="text"
                    value={examNameHint}
                    onChange={(e) => setExamNameHint(e.target.value)}
                    placeholder="e.g. CIE-2 / Semester End Exam"
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2 text-sm outline-none focus:border-[#0B2252]"
                  />
                </div>
              ) : null}

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">
                  File (PDF, Word .docx, Excel .xlsx/.xls, CSV, PPTX, TXT, RTF, PNG/JPG/WebP — max 10 MB)
                </label>
                <label className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-4 py-7 text-center transition hover:border-[#0B2252]">
                  <FileSpreadsheet className="h-7 w-7 text-[#0B2252] mb-2" />
                  <span className="text-sm font-medium text-slate-700">
                    {selectedFile ? selectedFile.name : 'Click to choose university document'}
                  </span>
                  <span className="mt-1 text-xs text-slate-400">
                    Stored privately — SHA-256 duplicate protection enabled
                  </span>
                  <input
                    type="file"
                    accept=".pdf,.docx,.txt,.rtf,.xlsx,.xls,.csv,.pptx,.png,.jpg,.jpeg,.webp"
                    className="hidden"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                  />
                </label>
              </div>

              {slowUpload && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-900">
                  Processing document (may take 10–60s on free-tier server wake-up or large files)...
                </div>
              )}

              <button
                type="submit"
                disabled={uploading}
                className="inline-flex items-center justify-center gap-2 rounded-2xl bg-[#0B2252] px-6 py-3 text-sm font-semibold text-white transition hover:bg-[#13316E] disabled:opacity-60 cursor-pointer"
              >
                {uploading && <Loader2 className="h-4 w-4 animate-spin" />}
                <span>{uploading ? 'Extracting & Structuring...' : 'Upload & Extract Structured Data'}</span>
              </button>
            </form>
          </div>
        )}

        {/* TAB 2, 3, 4: DOCUMENT LISTS */}
        {tab !== 'add' && (
          <div className="rounded-3xl border border-slate-200 bg-white overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="font-display text-lg font-bold text-[#0B2252]">
                  {tab === 'documents'
                    ? 'All Uploaded Documents'
                    : tab === 'timetable'
                      ? 'Timetable Documents'
                      : 'Exam Seating Documents'}
                </h2>
                <p className="text-xs text-slate-500">
                  Click Review & Publish to inspect extracted records, chunks, or replace old versions safely.
                </p>
              </div>
              <button
                type="button"
                onClick={fetchDocs}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingDocs ? 'animate-spin' : ''}`} />
                Refresh
              </button>
            </div>

            {visibleDocs.length === 0 ? (
              <div className="p-10 text-center text-sm text-slate-500">
                No documents uploaded in this section yet. Use <strong>Add Document</strong> to upload one.
              </div>
            ) : (
              <div className="divide-y divide-slate-100">
                {visibleDocs.map((doc) => (
                  <div
                    key={doc.id}
                    className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 px-6 py-4 hover:bg-slate-50/70"
                  >
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-sm text-slate-900">{doc.title}</span>
                        <StatusBadge status={doc.status} />
                        {doc.flagged_count ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                            <AlertTriangle className="h-3 w-3" /> {doc.flagged_count} flagged
                          </span>
                        ) : null}
                      </div>
                      <p className="text-xs text-slate-500">
                        {doc.original_filename} · {(doc.file_size_bytes / 1024).toFixed(1)} KB ·{' '}
                        {doc.doc_category.replace(/_/g, ' ')}
                        {typeof doc.entry_count === 'number' ? ` · ${doc.entry_count} records` : ''}
                        {typeof doc.chunk_count === 'number' ? ` · ${doc.chunk_count} chunks` : ''}
                        {' · Uploaded '}
                        {new Date(doc.created_at).toLocaleDateString('en-IN')}
                      </p>
                      {doc.summary_text && (
                        <p className="text-xs text-slate-600 line-clamp-1">{doc.summary_text}</p>
                      )}
                      {doc.error_message && (
                        <p className="text-xs text-red-700 bg-red-50 rounded-lg px-2.5 py-1 inline-block">
                          Error: {doc.error_message}
                        </p>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => openReview(doc.id)}
                        className="rounded-xl bg-[#0B2252] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#13316E] cursor-pointer"
                      >
                        Review & Publish
                      </button>
                      <button
                        type="button"
                        onClick={() => handleReprocess(doc.id)}
                        title="Re-run extraction"
                        className="rounded-xl border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 cursor-pointer"
                      >
                        <RefreshCw className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(doc)}
                        title="Delete document"
                        className="rounded-xl border border-red-200 p-2 text-red-600 hover:bg-red-50 cursor-pointer"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* REVIEW & PUBLISH PANEL */}
        {reviewDoc && (
          <div className="rounded-3xl border border-[#0B2252]/20 bg-white p-6 shadow-md space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-display text-lg font-bold text-[#0B2252]">
                    Review Extracted Data: {reviewDoc.title}
                  </h3>
                  <StatusBadge status={reviewDoc.status} />
                </div>
                {reviewDoc.summary_text && (
                  <p className="text-xs text-slate-600 mt-1">{reviewDoc.summary_text}</p>
                )}
                {reviewDoc.job?.warnings?.length ? (
                  <p className="text-xs text-amber-800 mt-1">
                    Warnings: {reviewDoc.job.warnings.join(' | ')}
                  </p>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                <select
                  value={reviewCategory}
                  onChange={(e) => setReviewCategory(e.target.value as DocCategory)}
                  className="rounded-xl border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700"
                >
                  {categoryOptions.map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => setReviewDoc(null)}
                  className="rounded-xl border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-50 cursor-pointer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            {reviewCategory === 'timetable' ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-slate-600">
                      Showing {filteredTtIndices.length} of {ttDrafts.length} rows
                    </span>
                    <select
                      value={ttFilterSection}
                      onChange={(e) => {
                        setTtFilterSection(e.target.value);
                        setReviewPage(0);
                      }}
                      className="rounded-lg border border-slate-200 px-2 py-1"
                    >
                      <option value="">All sections ({ttSections.length})</option>
                      {ttSections.map((sec) => (
                        <option key={sec} value={sec}>
                          {sec}
                        </option>
                      ))}
                    </select>
                    <label className="inline-flex items-center gap-1.5 text-slate-600">
                      <input
                        type="checkbox"
                        checked={flaggedOnly}
                        onChange={(e) => {
                          setFlaggedOnly(e.target.checked);
                          setReviewPage(0);
                        }}
                      />
                      Flagged only
                    </label>
                  </div>
                  {filteredTtIndices.length > REVIEW_PAGE_SIZE && (
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={reviewPage === 0}
                        onClick={() => setReviewPage((p) => Math.max(0, p - 1))}
                        className="rounded-lg border border-slate-200 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                      >
                        Prev
                      </button>
                      <span>
                        Page {reviewPage + 1} / {Math.ceil(filteredTtIndices.length / REVIEW_PAGE_SIZE)}
                      </span>
                      <button
                        type="button"
                        disabled={(reviewPage + 1) * REVIEW_PAGE_SIZE >= filteredTtIndices.length}
                        onClick={() => setReviewPage((p) => p + 1)}
                        className="rounded-lg border border-slate-200 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                      >
                        Next
                      </button>
                    </div>
                  )}
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="p-2">Branch</th>
                        <th className="p-2">Sem</th>
                        <th className="p-2">Sec</th>
                        <th className="p-2">Day</th>
                        <th className="p-2">Start</th>
                        <th className="p-2">End</th>
                        <th className="p-2">Subject</th>
                        <th className="p-2">Room</th>
                        <th className="p-2">Faculty</th>
                        <th className="p-2">Note / Source</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {pagedTtIndices.map((idx) => {
                        const row = ttDrafts[idx];
                        return (
                          <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/70' : ''}>
                            <td className="p-1.5">
                              <input
                                value={row.branch}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, branch: e.target.value } : r))
                                  )
                                }
                                className="w-24 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                type="number"
                                min={1}
                                max={8}
                                value={row.semester}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, semester: Number(e.target.value) } : r))
                                  )
                                }
                                className="w-12 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.section}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, section: e.target.value } : r))
                                  )
                                }
                                className="w-16 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <select
                                value={row.day_of_week}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, day_of_week: Number(e.target.value) } : r))
                                  )
                                }
                                className="rounded border border-slate-200 px-1.5 py-1"
                              >
                                {DAY_LABELS.map((d, dIdx) => (
                                  <option key={d} value={dIdx}>
                                    {d}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.start_time}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, start_time: e.target.value } : r))
                                  )
                                }
                                className="w-16 rounded border border-slate-200 px-1.5 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.end_time}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, end_time: e.target.value } : r))
                                  )
                                }
                                className="w-16 rounded border border-slate-200 px-1.5 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.subject_name}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, subject_name: e.target.value } : r))
                                  )
                                }
                                className="w-40 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.classroom || ''}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, classroom: e.target.value } : r))
                                  )
                                }
                                className="w-24 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5">
                              <input
                                value={row.faculty || ''}
                                onChange={(e) =>
                                  setTtDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, faculty: e.target.value } : r))
                                  )
                                }
                                className="w-28 rounded border border-slate-200 px-2 py-1"
                              />
                            </td>
                            <td className="p-1.5 text-amber-800">
                              {row.review_note || (row.needs_review ? 'Verify' : row.source_cell ? `Cell ${row.source_cell}` : 'OK')}
                            </td>
                            <td className="p-1.5">
                              <button
                                type="button"
                                onClick={() => setTtDrafts((prev) => prev.filter((_, i) => i !== idx))}
                                className="text-red-500 hover:text-red-700 cursor-pointer"
                                title="Remove row"
                              >
                                <X className="h-3.5 w-3.5" />
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <button
                    type="button"
                    onClick={() =>
                      setTtDrafts((prev) => [
                        ...prev,
                        {
                          branch: prev[0]?.branch || 'CSE',
                          semester: prev[0]?.semester || 1,
                          section: prev[0]?.section || catalog.sections_by_branch?.[prev[0]?.branch || 'CSE']?.[0] || 'CSE01',
                          day_of_week: 0,
                          subject_name: '',
                          start_time: '09:00',
                          end_time: '10:00',
                          classroom: '',
                          faculty: '',
                          needs_review: false,
                        },
                      ])
                    }
                    className="mt-2 rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    + Add Class Row
                  </button>
                </div>
              </div>
            ) : reviewCategory === 'exam_seating' ? (
              <div className="space-y-3">
                <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                  <input
                    type="checkbox"
                    checked={replacePrevExam}
                    onChange={(e) => setReplacePrevExam(e.target.checked)}
                  />
                  Archive previous active exam seating records when publishing (prevents mixing old & new exams)
                </label>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="p-2">SRN</th>
                        <th className="p-2">Exam Date</th>
                        <th className="p-2">Start</th>
                        <th className="p-2">Subject</th>
                        <th className="p-2">Room</th>
                        <th className="p-2">Seat</th>
                        <th className="p-2">Note</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {examDrafts.map((row, idx) => (
                        <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/70' : ''}>
                          <td className="p-1.5">
                            <input
                              value={row.srn}
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, srn: e.target.value.toUpperCase() } : r))
                                )
                              }
                              className="w-32 rounded border border-slate-200 px-2 py-1 font-mono"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.exam_date || ''}
                              placeholder="YYYY-MM-DD"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, exam_date: e.target.value || null } : r))
                                )
                              }
                              className="w-28 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.start_time || ''}
                              placeholder="HH:MM"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, start_time: e.target.value || null } : r))
                                )
                              }
                              className="w-16 rounded border border-slate-200 px-1.5 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.subject_name || ''}
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, subject_name: e.target.value } : r))
                                )
                              }
                              className="w-40 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.room_number || ''}
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, room_number: e.target.value } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.seat_number || ''}
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, seat_number: e.target.value } : r))
                                )
                              }
                              className="w-20 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5 text-amber-800">{row.review_note || (row.needs_review ? 'Verify' : 'OK')}</td>
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setExamDrafts((prev) => prev.filter((_, i) => i !== idx))}
                              className="text-red-500 hover:text-red-700 cursor-pointer"
                              title="Remove row"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <button
                    type="button"
                    onClick={() =>
                      setExamDrafts((prev) => [
                        ...prev,
                        {
                          srn: '',
                          exam_date: null,
                          start_time: '09:30',
                          subject_name: '',
                          room_number: '',
                          seat_number: '',
                          needs_review: false,
                        },
                      ])
                    }
                    className="mt-2 rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    + Add Seat Row
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="p-2">Type</th>
                        <th className="p-2">Title</th>
                        <th className="p-2">Date</th>
                        <th className="p-2">Branch / Sem</th>
                        <th className="p-2">Summary</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {universalDrafts.map((row, idx) => (
                        <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/70' : ''}>
                          <td className="p-1.5">
                            <input
                              value={row.record_type}
                              onChange={(e) =>
                                setUniversalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, record_type: e.target.value } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.title}
                              onChange={(e) =>
                                setUniversalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, title: e.target.value } : r))
                                )
                              }
                              className="w-40 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.event_date || ''}
                              onChange={(e) =>
                                setUniversalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, event_date: e.target.value || null } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.branch || 'All'}
                              onChange={(e) =>
                                setUniversalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, branch: e.target.value || null } : r))
                                )
                              }
                              className="w-20 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.summary_text}
                              onChange={(e) =>
                                setUniversalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, summary_text: e.target.value } : r))
                                )
                              }
                              className="w-64 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setUniversalDrafts((prev) => prev.filter((_, i) => i !== idx))}
                              className="text-red-500 hover:text-red-700 cursor-pointer"
                              title="Remove record"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <button
                    type="button"
                    onClick={() =>
                      setUniversalDrafts((prev) => [
                        ...prev,
                        {
                          record_type: 'notice',
                          title: '',
                          summary_text: '',
                          needs_review: false,
                        },
                      ])
                    }
                    className="mt-2 rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    + Add Record
                  </button>
                </div>
              </div>
            )}

            {reviewDoc.chunks && reviewDoc.chunks.length > 0 && (
              <div className="border-t border-slate-100 pt-3">
                <button
                  type="button"
                  onClick={() => setShowChunks((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0B2252] cursor-pointer"
                >
                  <FileText className="h-3.5 w-3.5" />
                  {showChunks ? 'Hide' : 'Preview'} Extracted Searchable Chunks ({reviewDoc.chunks.length})
                </button>
                {showChunks && (
                  <div className="mt-2 max-h-56 overflow-y-auto space-y-2 rounded-2xl border border-slate-200 bg-slate-50 p-3 text-xs">
                    {reviewDoc.chunks.map((c) => (
                      <div key={c.id} className="rounded-xl bg-white p-2.5 border border-slate-200/70">
                        <p className="font-semibold text-[#0B2252]">
                          Chunk #{c.chunk_index + 1}
                          {c.heading ? ` · ${c.heading}` : ''}
                          {c.source_page ? ` · Page ${c.source_page}` : ''}
                          {c.source_slide ? ` · Slide ${c.source_slide}` : ''}
                          {c.source_sheet ? ` · Sheet ${c.source_sheet}` : ''}
                          {c.source_row ? ` (Row ${c.source_row})` : ''}
                        </p>
                        <p className="mt-1 whitespace-pre-wrap text-slate-600 line-clamp-4">{c.chunk_text}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-4">
              <button
                type="button"
                disabled={savingReview}
                onClick={() => handleSaveAndPublish(false)}
                className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
              >
                Save Draft Edits
              </button>
              <button
                type="button"
                disabled={savingReview}
                onClick={() => handleSaveAndPublish(true)}
                className="inline-flex items-center gap-2 rounded-xl bg-[#0B2252] px-5 py-2 text-xs font-semibold text-white hover:bg-[#13316E] cursor-pointer"
              >
                {savingReview && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Confirm & Publish Live
              </button>
            </div>
          </div>
        )}
      </main>
    </div>
  );
};
