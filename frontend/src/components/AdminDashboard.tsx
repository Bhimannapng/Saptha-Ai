import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ClipboardList,
  FileSpreadsheet,
  FileUp,
  FolderOpen,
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
  DocumentDetail,
  DocumentSummary,
  ExamSeatingEntry,
  TimetableEntry,
  UsageSummary,
} from '../types';

type AdminTab = 'add' | 'documents' | 'timetable' | 'exam_seating';

interface AdminDashboardProps {
  adminEmail: string;
  catalog: CatalogData;
  onSignOut: () => void;
}

const DAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function StatusBadge({ status }: { status: DocumentSummary['status'] }) {
  const styles: Record<DocumentSummary['status'], string> = {
    published: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    review_ready: 'bg-amber-50 text-amber-800 border-amber-200',
    processing: 'bg-blue-50 text-blue-700 border-blue-200',
    uploaded: 'bg-slate-100 text-slate-700 border-slate-200',
    failed: 'bg-red-50 text-red-700 border-red-200',
    archived: 'bg-slate-100 text-slate-500 border-slate-200',
  };
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${styles[status]}`}>
      {status.replace('_', ' ')}
    </span>
  );
}

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  adminEmail,
  catalog,
  onSignOut,
}) => {
  const [tab, setTab] = useState<AdminTab>('add');
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [auditLogs, setAuditLogs] = useState<Array<{ action: string; admin_email: string; created_at: string }>>([]);
  const [showSettings, setShowSettings] = useState(false);
  const [srnRegex, setSrnRegex] = useState(catalog.srn_regex);

  // Upload state
  const [uploadCategory, setUploadCategory] = useState<'timetable' | 'exam_seating'>('timetable');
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
  const [ttDrafts, setTtDrafts] = useState<TimetableEntry[]>([]);
  const [examDrafts, setExamDrafts] = useState<ExamSeatingEntry[]>([]);
  const [replacePrevExam, setReplacePrevExam] = useState(true);
  const [savingReview, setSavingReview] = useState(false);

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
      setReviewDoc(detail);
      if (detail.doc_category === 'timetable') {
        setTtDrafts(detail.entries as TimetableEntry[]);
      } else {
        setExamDrafts(detail.entries as ExamSeatingEntry[]);
      }
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Could not load document entries.' });
    }
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setBanner({ type: 'err', text: 'Please select a PDF, Excel (.xlsx), or CSV file.' });
      return;
    }
    setBanner(null);
    setUploading(true);

    try {
      const form = new FormData();
      form.append('file', selectedFile);
      form.append('doc_category', uploadCategory);
      form.append('title', title.trim());
      if (uploadCategory === 'timetable') {
        if (branchHint) form.append('branch_hint', branchHint);
        if (semesterHint) form.append('semester_hint', semesterHint);
        if (sectionHint) form.append('section_hint', sectionHint);
      } else if (examNameHint.trim()) {
        form.append('exam_name_hint', examNameHint.trim());
      }

      const res = await api.uploadDocument(form, setSlowUpload);
      setTitle('');
      setSelectedFile(null);
      await fetchDocs();
      await fetchUsageAndConfig();

      setReviewDoc(res.document);
      if (res.document.doc_category === 'timetable') {
        setTtDrafts(res.document.entries as TimetableEntry[]);
      } else {
        setExamDrafts(res.document.entries as ExamSeatingEntry[]);
      }
      setBanner({
        type: 'ok',
        text: 'Document uploaded and extracted! Review the extracted rows below and click Publish when ready.',
      });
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
        reviewDoc.doc_category === 'timetable'
          ? { timetable_entries: ttDrafts }
          : { exam_seating_entries: examDrafts }
      );
      if (publishNow) {
        const pub = await api.publishDocument(reviewDoc.id, { replacePreviousExam: replacePrevExam });
        setReviewDoc(pub.document);
        setBanner({ type: 'ok', text: `"${reviewDoc.title}" is now published live to students!` });
      } else {
        const refreshed = await api.getDocumentDetail(reviewDoc.id);
        setReviewDoc(refreshed);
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
      const res = await api.reprocessDocument(docId);
      await fetchDocs();
      await fetchUsageAndConfig();
      setReviewDoc(res.document);
      if (res.document.doc_category === 'timetable') {
        setTtDrafts(res.document.entries as TimetableEntry[]);
      } else {
        setExamDrafts(res.document.entries as ExamSeatingEntry[]);
      }
      setBanner({ type: 'ok', text: 'Re-extraction complete. Ready for review.' });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Reprocess failed.' });
      await fetchDocs();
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
              Upload a Timetable or Exam Seating sheet (PDF, Excel `.xlsx`, or CSV). Gemini extracts structured records into a draft for your review before students see it.
            </p>

            <form onSubmit={handleUpload} className="mt-6 space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={() => setUploadCategory('timetable')}
                  className={`rounded-2xl border p-3.5 text-left transition cursor-pointer ${
                    uploadCategory === 'timetable'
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
                  onClick={() => setUploadCategory('exam_seating')}
                  className={`rounded-2xl border p-3.5 text-left transition cursor-pointer ${
                    uploadCategory === 'exam_seating'
                      ? 'border-[#0B2252] bg-[#0B2252]/[0.04]'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <ClipboardList className="h-5 w-5 text-[#B6915B] mb-1.5" />
                  <p className="text-sm font-semibold text-slate-900">Exam Seating</p>
                  <p className="text-xs text-slate-500">SRN room & seat mapping</p>
                </button>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">Document Title</label>
                <input
                  type="text"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={
                    uploadCategory === 'timetable'
                      ? 'e.g. CSE Sem 3 CSE01 Timetable - Odd 2026'
                      : 'e.g. End Sem Exam Seating Dec 2026'
                  }
                  className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm outline-none focus:border-[#0B2252]"
                />
              </div>

              {uploadCategory === 'timetable' ? (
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
              ) : (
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
              )}

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">
                  File (.pdf, .xlsx, .csv — max 10 MB)
                </label>
                <label className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-4 py-7 text-center transition hover:border-[#0B2252]">
                  <FileSpreadsheet className="h-7 w-7 text-[#0B2252] mb-2" />
                  <span className="text-sm font-medium text-slate-700">
                    {selectedFile ? selectedFile.name : 'Click to choose PDF, Excel (.xlsx), or CSV file'}
                  </span>
                  <span className="mt-1 text-xs text-slate-400">
                    Stored privately — never exposed publicly to students
                  </span>
                  <input
                    type="file"
                    accept=".pdf,.xlsx,.csv"
                    className="hidden"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                  />
                </label>
              </div>

              {slowUpload && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-900">
                  Processing document with Gemini AI (may take 10–60s on free-tier cold start)...
                </div>
              )}

              <button
                type="submit"
                disabled={uploading}
                className="inline-flex items-center justify-center gap-2 rounded-2xl bg-[#0B2252] px-6 py-3 text-sm font-semibold text-white transition hover:bg-[#13316E] disabled:opacity-60 cursor-pointer"
              >
                {uploading && <Loader2 className="h-4 w-4 animate-spin" />}
                <span>{uploading ? 'Uploading & Extracting...' : 'Upload & Extract Structured Data'}</span>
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
                  Click Review & Publish to inspect extracted records or replace old versions safely.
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
                        {doc.doc_category.replace('_', ' ')} · Uploaded{' '}
                        {new Date(doc.created_at).toLocaleDateString('en-IN')}
                      </p>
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
                        title="Re-run Gemini extraction"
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
                <div className="flex items-center gap-2">
                  <h3 className="font-display text-lg font-bold text-[#0B2252]">
                    Review Extracted Data: {reviewDoc.title}
                  </h3>
                  <StatusBadge status={reviewDoc.status} />
                </div>
                {reviewDoc.job?.warnings?.length ? (
                  <p className="text-xs text-amber-800 mt-1">
                    AI Warnings: {reviewDoc.job.warnings.join(' | ')}
                  </p>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => setReviewDoc(null)}
                className="rounded-xl border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-50 cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {reviewDoc.doc_category === 'timetable' ? (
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
                      <th className="p-2">Note</th>
                      <th className="p-2"></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {ttDrafts.map((row, idx) => (
                      <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/70' : ''}>
                        <td className="p-1.5">
                          <input
                            value={row.branch}
                            onChange={(e) =>
                              setTtDrafts((prev) =>
                                prev.map((r, i) => (i === idx ? { ...r, branch: e.target.value } : r))
                              )
                            }
                            className="w-28 rounded border border-slate-200 px-2 py-1"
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
                            className="w-14 rounded border border-slate-200 px-2 py-1"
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
                            className="w-12 rounded border border-slate-200 px-2 py-1"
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
                        <td className="p-1.5 text-amber-800">{row.review_note || (row.needs_review ? 'Verify' : 'OK')}</td>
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
                    ))}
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
                        section: prev[0]?.section || (catalog.sections_by_branch?.[prev[0]?.branch || 'CSE']?.[0]) || 'CSE01',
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
            ) : (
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
