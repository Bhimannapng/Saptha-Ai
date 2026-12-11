import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Cpu,
  Download,
  FileSpreadsheet,
  FileText,
  FileUp,
  FolderOpen,
  Laptop,
  Loader2,
  Lock,
  LogOut,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import {
  getSavedPairingToken,
  localProcessorClient,
  savePairingToken,
  type LocalProcessorHealth,
} from '../lib/localProcessor';
import type {
  AcademicCalendarEntry,
  CatalogData,
  DocCategory,
  DocumentDetail,
  DocumentStatus,
  DocumentSummary,
  ExamSeatingEntry,
  SearchQuestionEntry,
  StudentRecordEntry,
  TimetableEntry,
  UniversalRecordEntry,
  UsageSummary,
} from '../types';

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
  { code: 'exam_document', label: 'Examination Document' },
  { code: 'proctor_directory', label: 'Proctor Directory' },
  { code: 'faculty_info', label: 'Faculty Directory' },
  { code: 'fee_rules', label: 'Fee & Finance Rules' },
  { code: 'academic_calendar', label: 'Academic Calendar' },
  { code: 'university_notice', label: 'University Notice' },
  { code: 'circular', label: 'Student Circular' },
  { code: 'subject_notes', label: 'Subject Notes' },
  { code: 'question_bank', label: 'Question Bank' },
  { code: 'assignment', label: 'Assignment' },
  { code: 'syllabus', label: 'Syllabus' },
  { code: 'attendance', label: 'Attendance Document' },
  { code: 'rules', label: 'University Rules & Regulations' },
  { code: 'unclassified', label: 'General / Unclassified' },
];

const DOC_FILTER_CHIPS: Array<{ id: string; label: string; categories: DocCategory[] | null }> = [
  { id: 'all', label: 'All Active', categories: null },
  { id: 'timetable', label: 'Timetable', categories: ['timetable'] },
  { id: 'exam', label: 'Exams & Seating', categories: ['exam_seating', 'exam_timetable', 'exam_document'] },
  { id: 'people', label: 'Proctor & Faculty', categories: ['proctor_directory', 'faculty_info'] },
  { id: 'calendar', label: 'Calendar', categories: ['academic_calendar'] },
  { id: 'fees', label: 'Fees & Finance', categories: ['fee_rules'] },
  {
    id: 'general',
    label: 'Notices & Other Topics',
    categories: null,
  },
];

function StatusBadge({ status }: { status: DocumentStatus }) {
  const styles: Record<DocumentStatus, string> = {
    published: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    approved: 'bg-indigo-50 text-indigo-700 border-indigo-200',
    review_ready: 'bg-amber-50 text-amber-800 border-amber-200',
    needs_review: 'bg-amber-50 text-amber-900 border-amber-300',
    extraction_completed: 'bg-sky-50 text-sky-700 border-sky-200',
    validating: 'bg-blue-50 text-blue-700 border-blue-200',
    extracting: 'bg-blue-50 text-blue-700 border-blue-200',
    analysing: 'bg-blue-50 text-blue-700 border-blue-200',
    classifying: 'bg-blue-50 text-blue-700 border-blue-200',
    structuring: 'bg-blue-50 text-blue-700 border-blue-200',
    validating_records: 'bg-blue-50 text-blue-700 border-blue-200',
    processing: 'bg-blue-50 text-blue-700 border-blue-200',
    awaiting_cloud_ai: 'bg-purple-50 text-purple-800 border-purple-200',
    uploaded: 'bg-slate-100 text-slate-700 border-slate-200',
    failed: 'bg-red-50 text-red-700 border-red-200',
    archived: 'bg-slate-100 text-slate-500 border-slate-200',
  };
  const label =
    status === 'review_ready'
      ? 'awaiting review'
      : status === 'awaiting_cloud_ai'
        ? 'awaiting AI consent'
        : status.replace(/_/g, ' ');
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
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [reviewDoc, setReviewDoc] = useState<DocumentDetail | null>(null);
  const categoryOptions = useMemo(() => {
    const map = new Map<string, { code: DocCategory; label: string }>();
    DEFAULT_CATEGORIES.forEach((c) => map.set(c.code, c));
    (catalog.doc_categories || []).forEach((c) => {
      if (!map.has(c.code)) map.set(c.code, c);
    });
    docs.forEach((d) => {
      if (d.doc_category && !map.has(d.doc_category)) {
        map.set(d.doc_category, {
          code: d.doc_category,
          label: d.doc_category.replace(/_/g, ' ').replace(/\b\w/g, (m) => m.toUpperCase()),
        });
      }
    });
    if (reviewDoc?.doc_category && !map.has(reviewDoc.doc_category)) {
      map.set(reviewDoc.doc_category, {
        code: reviewDoc.doc_category,
        label: reviewDoc.doc_category.replace(/_/g, ' ').replace(/\b\w/g, (m) => m.toUpperCase()),
      });
    }
    return Array.from(map.values());
  }, [catalog.doc_categories, docs, reviewDoc?.doc_category]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [docCategoryFilter, setDocCategoryFilter] = useState<string>('all');
  const [docSearchQuery, setDocSearchQuery] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [auditLogs, setAuditLogs] = useState<Array<{ action: string; admin_email: string; created_at: string }>>([]);
  const [showSettings, setShowSettings] = useState(false);
  const [srnRegex, setSrnRegex] = useState(catalog.srn_regex);

  // Unified Upload state
  const [selectedCategory, setSelectedCategory] = useState<string>('auto');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [branchHint, setBranchHint] = useState('');
  const [semesterHint, setSemesterHint] = useState('');
  const [sectionHint, setSectionHint] = useState('');
  const [academicYearHint, setAcademicYearHint] = useState('');
  const [examNameHint, setExamNameHint] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [downloadingTpl, setDownloadingTpl] = useState<'xlsx' | 'docx' | null>(null);
  const [uploadPhaseText, setUploadPhaseText] = useState('Extracting & Structuring...');
  const [slowUpload, setSlowUpload] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  // Replace document helper state
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const [replaceTargetDoc, setReplaceTargetDoc] = useState<DocumentSummary | null>(null);

  // MacBook M1 Local Processor state
  const [localHealth, setLocalHealth] = useState<LocalProcessorHealth | null>(null);
  const [checkingLocal, setCheckingLocal] = useState(false);
  const [pairingToken, setPairingToken] = useState(() => getSavedPairingToken());
  const [localPaired, setLocalPaired] = useState(false);
  const [pairedEmail, setPairedEmail] = useState('');
  const [localStatusNote, setLocalStatusNote] = useState('');

  // Review & Publish drawer state
  const [reviewCategory, setReviewCategory] = useState<DocCategory>('timetable');
  const [reviewDescription, setReviewDescription] = useState('');
  const [reviewDepartment, setReviewDepartment] = useState('');
  const [reviewSemester, setReviewSemester] = useState<string>('');
  const [reviewSection, setReviewSection] = useState('');
  const [reviewAcademicYear, setReviewAcademicYear] = useState('');
  const [reviewEffectiveDate, setReviewEffectiveDate] = useState('');
  const [ttDrafts, setTtDrafts] = useState<TimetableEntry[]>([]);
  const [examDrafts, setExamDrafts] = useState<ExamSeatingEntry[]>([]);
  const [calDrafts, setCalDrafts] = useState<AcademicCalendarEntry[]>([]);
  const [universalDrafts, setUniversalDrafts] = useState<UniversalRecordEntry[]>([]);
  const [studentDrafts, setStudentDrafts] = useState<StudentRecordEntry[]>([]);
  const [searchQuestionDrafts, setSearchQuestionDrafts] = useState<SearchQuestionEntry[]>([]);
  const [replacePrevExam, setReplacePrevExam] = useState(true);
  const [savingReview, setSavingReview] = useState(false);
  const [runningGeminiFallback, setRunningGeminiFallback] = useState(false);
  const [ttFilterSection, setTtFilterSection] = useState('');
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [reviewPage, setReviewPage] = useState(0);
  const [examSearch, setExamSearch] = useState('');
  const [examRoomFilter, setExamRoomFilter] = useState('all');
  const [examPage, setExamPage] = useState(0);
  const [showChunks, setShowChunks] = useState(false);
  const [showTables, setShowTables] = useState(false);
  const [showRawText, setShowRawText] = useState(false);
  const [showSearchQuestions, setShowSearchQuestions] = useState(false);
  const [showEntities, setShowEntities] = useState(false);
  const [geminiEstNote, setGeminiEstNote] = useState<string | null>(null);

  const loadIntoReview = (detail: DocumentDetail, estNote: string | null = null) => {
    setReviewDoc(detail);
    setReviewCategory(detail.doc_category);
    setReviewDescription(detail.description || '');
    setReviewDepartment(detail.department || '');
    setReviewSemester(detail.semester ? String(detail.semester) : '');
    setReviewSection(detail.section || '');
    setReviewAcademicYear(detail.academic_year || '');
    setReviewEffectiveDate(detail.effective_date || '');
    setTtFilterSection('');
    setFlaggedOnly(false);
    setReviewPage(0);
    setExamSearch('');
    setExamRoomFilter('all');
    setExamPage(0);
    setShowChunks(false);
    setShowTables(false);
    setShowRawText(false);
    setShowSearchQuestions(false);
    setShowEntities(false);
    setGeminiEstNote(estNote);
    setStudentDrafts(detail.student_records || []);
    setSearchQuestionDrafts(detail.search_questions || []);
    if (detail.doc_category === 'timetable') {
      setTtDrafts((detail.entries || []) as TimetableEntry[]);
      setExamDrafts([]);
      setCalDrafts([]);
      setUniversalDrafts([]);
    } else if (detail.doc_category === 'exam_seating') {
      setExamDrafts((detail.entries || []) as ExamSeatingEntry[]);
      setTtDrafts([]);
      setCalDrafts([]);
      setUniversalDrafts([]);
    } else if (detail.doc_category === 'academic_calendar') {
      setCalDrafts(detail.academic_calendar_entries || []);
      setUniversalDrafts(detail.universal_records || []);
      setTtDrafts([]);
      setExamDrafts([]);
    } else {
      setUniversalDrafts(detail.universal_records || []);
      setCalDrafts(detail.academic_calendar_entries || []);
      setTtDrafts([]);
      setExamDrafts([]);
    }
  };

  const refreshLocalProcessor = useCallback(async (tokenToVerify?: string) => {
    setCheckingLocal(true);
    setLocalStatusNote('');
    try {
      const h = await localProcessorClient.checkHealth();
      setLocalHealth(h);
      if (!h) {
        setLocalPaired(false);
        setPairedEmail('');
        return;
      }
      const activeTok = (tokenToVerify ?? pairingToken).trim();
      if (activeTok) {
        try {
          const verified = await localProcessorClient.verifyPairing(activeTok);
          setLocalPaired(verified.paired);
          setPairedEmail(verified.admin_email);
          savePairingToken(activeTok);
          setLocalStatusNote(`Connected as ${verified.admin_email}`);
        } catch (err: unknown) {
          setLocalPaired(false);
          setPairedEmail('');
          setLocalStatusNote((err as Error)?.message || 'Pairing token rejected.');
        }
      } else {
        setLocalPaired(false);
      }
    } finally {
      setCheckingLocal(false);
    }
  }, [pairingToken]);

  const disconnectLocalProcessor = () => {
    setPairingToken('');
    savePairingToken('');
    setLocalPaired(false);
    setPairedEmail('');
    setLocalStatusNote('Disconnected local Mac processor for this browser session.');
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
    refreshLocalProcessor();
  }, [fetchDocs, fetchUsageAndConfig, refreshLocalProcessor]);

  const openReview = async (docId: string) => {
    setBanner(null);
    try {
      const detail = await api.getDocumentDetail(docId);
      loadIntoReview(detail);
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Could not load document entries.' });
    }
  };

  const handleDownloadTemplate = async (format: 'xlsx' | 'docx') => {
    setDownloadingTpl(format);
    setBanner(null);
    try {
      await api.downloadTemplate(format);
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || `Could not download ${format.toUpperCase()} template.` });
    } finally {
      setDownloadingTpl(null);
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

    const effectiveCategory = selectedCategory;

    try {
      if (localPaired && localHealth?.running && pairingToken.trim()) {
        setUploadPhaseText('Extracting locally on MacBook M1 (Apple Vision + Tesseract · ₹0 AI)...');
        const localRes = await localProcessorClient.processDocument(selectedFile, {
          docCategory: effectiveCategory,
          title: title.trim(),
          description: description.trim() || undefined,
          branchHint: branchHint || undefined,
          semesterHint: semesterHint || undefined,
          sectionHint: sectionHint || undefined,
          academicYearHint: academicYearHint.trim() || undefined,
          examNameHint: examNameHint.trim() || undefined,
          pairingToken,
        });
        setUploadPhaseText('Uploading original file to Neon Object Storage & saving draft...');
        const ingestRes = await api.ingestLocalDocument(selectedFile, title.trim(), localRes, setSlowUpload, {
          description: description.trim() || undefined,
          academicYearHint: academicYearHint.trim() || undefined,
        });
        setTitle('');
        setDescription('');
        setSelectedFile(null);
        await fetchDocs();
        await fetchUsageAndConfig();

        const rec = localRes.gemini_recommendation;
        const estNote =
          rec?.recommended
            ? `${rec.reason} (Est. ~${rec.estimated_input_tokens ?? '?'} input tokens, $${rec.estimated_cost_usd ?? 0})`
            : null;
        loadIntoReview(ingestRes.document, estNote);
        if (ingestRes.extraction?.duplicate_reused) {
          setBanner({ type: 'ok', text: String(ingestRes.extraction.message || 'Duplicate file reused safely.') });
        } else {
          setBanner({
            type: 'ok',
            text: `Processed locally on MacBook in ${localRes.processing_duration_ms} ms (${localRes.extracted_chars} digital + ${localRes.ocr_chars} OCR chars, ₹0 AI)! Detected type: ${ingestRes.document.doc_category.replace(/_/g, ' ')} — review below before publishing.`,
          });
        }
        return;
      }

      setUploadPhaseText('Uploading & running deterministic cloud extraction (0 auto-Gemini)...');
      const form = new FormData();
      form.append('file', selectedFile);
      form.append('doc_category', effectiveCategory);
      form.append('title', title.trim());
      if (description.trim()) form.append('description', description.trim());
      if (branchHint) form.append('branch_hint', branchHint);
      if (semesterHint) form.append('semester_hint', semesterHint);
      if (sectionHint) form.append('section_hint', sectionHint);
      if (academicYearHint.trim()) form.append('academic_year_hint', academicYearHint.trim());
      if (examNameHint.trim()) form.append('exam_name_hint', examNameHint.trim());

      const res = await api.uploadDocument(form, setSlowUpload);
      setTitle('');
      setDescription('');
      setSelectedFile(null);
      await fetchDocs();
      await fetchUsageAndConfig();

      const gemRec = res.extraction?.gemini_recommendation as
        | { recommended?: boolean; reason?: string; estimated_input_tokens?: number; estimated_cost_usd?: number }
        | undefined;
      const estNote =
        gemRec?.reason
          ? `${gemRec.reason} (Est. ~${gemRec.estimated_input_tokens ?? '?'} tokens, ~$${gemRec.estimated_cost_usd ?? 0})`
          : null;
      loadIntoReview(res.document, estNote);
      if (res.extraction?.duplicate_reused) {
        setBanner({ type: 'ok', text: String(res.extraction.message || 'Duplicate file reused safely.') });
      } else if (res.document.status === 'awaiting_cloud_ai') {
        setBanner({
          type: 'ok',
          text: 'Stored safely without calling Gemini automatically. Connect your MacBook Local Processor or click "Run Cloud Gemini Fallback" below to consent to cloud AI.',
        });
      } else {
        const modeNote = res.extraction?.extraction_mode === 'deterministic' ? ' (deterministic · 0 AI tokens)' : '';
        setBanner({
          type: 'ok',
          text: `Document processed cleanly${modeNote}! Detected type: ${res.document.doc_category.replace(/_/g, ' ')}. Review extracted data below before publishing.`,
        });
      }
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Upload or extraction failed.' });
      await fetchDocs();
    } finally {
      setUploading(false);
      setSlowUpload(false);
      setUploadPhaseText('Extracting & Structuring...');
    }
  };

  const handleSaveAndPublish = async (publishNow: boolean, approveOnly = false) => {
    if (!reviewDoc) return;
    setSavingReview(true);
    setBanner(null);
    try {
      await api.saveReviewDraft(reviewDoc.id, {
        doc_category: reviewCategory,
        description: reviewDescription.trim() || null,
        department: reviewDepartment.trim() || null,
        semester: reviewSemester ? Number(reviewSemester) : null,
        section: reviewSection.trim() || null,
        academic_year: reviewAcademicYear.trim() || null,
        effective_date: reviewEffectiveDate.trim() || null,
        ...(reviewCategory === 'timetable'
          ? { timetable_entries: ttDrafts }
          : reviewCategory === 'exam_seating'
            ? { exam_seating_entries: examDrafts }
            : reviewCategory === 'academic_calendar'
              ? { academic_calendar_entries: calDrafts }
              : { universal_records: universalDrafts }),
        student_records: studentDrafts,
        search_questions: searchQuestionDrafts,
      });
      if (publishNow) {
        const pub = await api.publishDocument(reviewDoc.id, {
          replacePreviousExam: replacePrevExam,
          docCategory: reviewCategory,
        });
        loadIntoReview(pub.document, geminiEstNote);
        setBanner({ type: 'ok', text: `"${reviewDoc.title}" is now published live to students!` });
      } else if (approveOnly) {
        const appr = await api.approveDocument(reviewDoc.id, { docCategory: reviewCategory });
        loadIntoReview(appr.document, geminiEstNote);
        setBanner({ type: 'ok', text: `"${reviewDoc.title}" marked as Approved. Click Publish Live whenever ready.` });
      } else {
        const refreshed = await api.getDocumentDetail(reviewDoc.id);
        loadIntoReview(refreshed, geminiEstNote);
        setBanner({ type: 'ok', text: 'Draft edits & metadata saved.' });
      }
      await fetchDocs();
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Failed to save, approve, or publish.' });
    } finally {
      setSavingReview(false);
    }
  };

  const handleQuickApprove = async (doc: DocumentSummary) => {
    setBanner(null);
    try {
      const res = await api.approveDocument(doc.id);
      if (reviewDoc?.id === doc.id) loadIntoReview(res.document, geminiEstNote);
      await fetchDocs();
      setBanner({
        type: 'ok',
        text: `"${doc.title}" marked as Approved (Hold). Click "Publish Live" when ready for students.`,
      });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Approve failed.' });
    }
  };

  const handleQuickPublish = async (doc: DocumentSummary) => {
    setBanner(null);
    try {
      const res = await api.publishDocument(doc.id, {
        docCategory: doc.doc_category,
      });
      if (reviewDoc?.id === doc.id) loadIntoReview(res.document, geminiEstNote);
      await fetchDocs();
      setBanner({ type: 'ok', text: `"${doc.title}" is now published live to students!` });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Publish failed.' });
    }
  };

  const handleArchive = async (doc: DocumentSummary) => {
    if (!window.confirm(`Archive "${doc.title}"? Its active published records will be removed from student search without deleting history.`)) return;
    setBanner(null);
    try {
      const res = await api.archiveDocument(doc.id);
      if (reviewDoc?.id === doc.id) loadIntoReview(res.document, geminiEstNote);
      await fetchDocs();
      setBanner({ type: 'ok', text: `Archived "${doc.title}".` });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Archive failed.' });
    }
  };

  const triggerReplace = (doc: DocumentSummary) => {
    setReplaceTargetDoc(doc);
    replaceInputRef.current?.click();
  };

  const handleReplaceFileChosen = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    const targetDoc = replaceTargetDoc;
    setReplaceTargetDoc(null);
    if (!file || !targetDoc) return;
    setBanner(null);
    setUploading(true);
    setUploadPhaseText(`Replacing "${targetDoc.title}" with ${file.name}...`);
    try {
      const form = new FormData();
      form.append('file', file);
      form.append('doc_category', targetDoc.doc_category || 'auto');
      form.append('title', targetDoc.title);
      if (targetDoc.description) form.append('description', targetDoc.description);
      const res = await api.replaceDocument(targetDoc.id, form, setSlowUpload);
      await fetchDocs();
      loadIntoReview(res.document);
      setBanner({ type: 'ok', text: `"${targetDoc.title}" replaced & re-extracted cleanly. Review and publish the new version.` });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Replace failed.' });
    } finally {
      setUploading(false);
      setSlowUpload(false);
      setUploadPhaseText('Extracting & Structuring...');
    }
  };

  const handleExplicitGeminiFallback = async () => {
    if (!reviewDoc) return;
    setRunningGeminiFallback(true);
    setBanner(null);
    try {
      const res = await api.runGeminiFallback(reviewDoc.id, { docCategory: reviewCategory }, setSlowUpload);
      await fetchDocs();
      await fetchUsageAndConfig();
      loadIntoReview(res.document, null);
      setBanner({
        type: 'ok',
        text: `Cloud Gemini fallback completed using ${res.extraction?.model_used || 'Gemini'}. Review records below before publishing.`,
      });
    } catch (err: unknown) {
      setBanner({ type: 'err', text: (err as Error)?.message || 'Cloud Gemini fallback failed.' });
      await fetchDocs();
    } finally {
      setRunningGeminiFallback(false);
      setSlowUpload(false);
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

  const visibleDocs = useMemo(() => {
    const activeChip = DOC_FILTER_CHIPS.find((c) => c.id === docCategoryFilter);
    const specializedCategories = new Set([
      'timetable',
      'exam_seating',
      'exam_timetable',
      'exam_document',
      'proctor_directory',
      'faculty_info',
      'academic_calendar',
      'fee_rules',
    ]);
    const q = docSearchQuery.trim().toLowerCase();
    return docs.filter((d) => {
      if (!showArchived && d.status === 'archived') return false;
      if (activeChip?.id === 'general') {
        if (specializedCategories.has(d.doc_category)) return false;
      } else if (activeChip?.categories && !activeChip.categories.includes(d.doc_category)) {
        return false;
      }
      if (q) {
        const blob = `${d.title} ${d.original_filename} ${d.doc_category} ${d.department || ''} ${d.section || ''} ${d.description || ''}`.toLowerCase();
        if (!blob.includes(q)) return false;
      }
      return true;
    });
  }, [docs, docCategoryFilter, docSearchQuery, showArchived]);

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

        {/* Unified Document Management Strip */}
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-2.5 sm:px-6 border-t border-slate-100 text-xs text-slate-600">
          <div className="inline-flex items-center gap-2 font-semibold text-[#0B2252]">
            <FolderOpen className="h-4 w-4" />
            <span>Document Management</span>
            <span className="font-normal text-slate-500">
              · Upload any university file → Auto-classify & extract → Review search index & approve → Publish live
            </span>
          </div>
          <span className="text-[11px] font-medium text-slate-500">
            {docs.filter((d) => d.is_published).length} published · {docs.length} total
          </span>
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

        {/* UNIFIED DOCUMENT MANAGEMENT: UPLOAD + LOCAL PROCESSOR */}
        <div className="space-y-5">
          {/* Hidden replace file picker */}
          <input
            ref={replaceInputRef}
            type="file"
            accept=".pdf,.docx,.doc,.txt,.rtf,.xlsx,.xls,.csv,.pptx,.png,.jpg,.jpeg,.webp"
            className="hidden"
            onChange={handleReplaceFileChosen}
          />

          {/* MacBook M1 Local Processor Connection Card */}
          <div className="rounded-3xl border border-slate-200 bg-white p-5 sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div
                    className={`flex h-10 w-10 items-center justify-center rounded-2xl ${
                      localPaired && localHealth?.running
                        ? 'bg-emerald-50 text-emerald-700'
                        : localHealth?.running
                          ? 'bg-amber-50 text-amber-700'
                          : 'bg-slate-100 text-slate-500'
                    }`}
                  >
                    <Laptop className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-display text-sm font-bold text-[#0B2252]">
                        MacBook M1 Local Processor
                      </h3>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                          localPaired && localHealth?.running
                            ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                            : localHealth?.running
                              ? 'border-amber-200 bg-amber-50 text-amber-800'
                              : 'border-slate-200 bg-slate-100 text-slate-600'
                        }`}
                      >
                        {localPaired && localHealth?.running
                          ? 'Paired & Active (127.0.0.1:8765)'
                          : localHealth?.running
                            ? 'Running · Enter Pairing Token'
                            : 'Offline'}
                      </span>
                    </div>
                    <p className="text-xs text-slate-500 mt-0.5">
                      {localHealth?.running
                        ? `OCR: ${localHealth.ocr.apple_vision_available ? 'Apple Vision + ' : ''}${localHealth.ocr.tesseract_path ? 'Tesseract 5' : 'Unavailable'} · Ollama: ${localHealth.ollama.enabled ? localHealth.ollama.model : 'Disabled'} · Works in Chrome`
                        : 'Start ./local_processor/start_local_processor.sh in Terminal (Chrome only) for offline OCR, .doc, and heavy PDF extraction with ₹0 AI cost. Existing published records stay live 24/7 even while your Mac is off.'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => refreshLocalProcessor()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${checkingLocal ? 'animate-spin' : ''}`} />
                  Check Status
                </button>
              </div>

              {localHealth?.running && (
                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                  <input
                    type="password"
                    value={pairingToken}
                    onChange={(e) => setPairingToken(e.target.value)}
                    placeholder="Paste terminal pairing token..."
                    className="flex-1 min-w-[200px] rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-mono outline-none focus:border-[#0B2252]"
                  />
                  {localPaired ? (
                    <button
                      type="button"
                      onClick={disconnectLocalProcessor}
                      className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
                    >
                      Disconnect ({pairedEmail.split('@')[0]})
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => refreshLocalProcessor(pairingToken)}
                      className="rounded-xl bg-[#0B2252] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#13316E] cursor-pointer"
                    >
                      Pair Browser Session
                    </button>
                  )}
                  {localStatusNote && (
                    <span className="text-xs text-slate-600">{localStatusNote}</span>
                  )}
                </div>
              )}
            </div>

            <div className="rounded-3xl border border-slate-200 bg-white p-6 sm:p-8">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="font-display text-xl font-bold text-[#0B2252]">Upload University Document</h2>
                  <p className="mt-1 text-sm text-slate-500 max-w-2xl">
                    {localPaired && localHealth?.running
                      ? 'Local-First Mode active: files extract on your MacBook M1 first (Apple Vision + Tesseract + deterministic adapters), store privately in Neon Object Storage, and auto-detect category & search variations with ₹0 AI cost.'
                      : 'Deterministic Cloud Mode: timetables, seating, proctor lists, calendars, DOCX/PPTX/PDFs extract automatically with 0 AI tokens. Scanned PDFs/images pause safely for Local Processor or explicit Gemini consent.'}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={downloadingTpl !== null}
                    onClick={() => handleDownloadTemplate('xlsx')}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-[#0B2252] hover:bg-slate-100 disabled:opacity-60 cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {downloadingTpl === 'xlsx' ? 'Downloading...' : 'Excel Template (.xlsx)'}
                  </button>
                  <button
                    type="button"
                    disabled={downloadingTpl !== null}
                    onClick={() => handleDownloadTemplate('docx')}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-[#0B2252] hover:bg-slate-100 disabled:opacity-60 cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {downloadingTpl === 'docx' ? 'Downloading...' : 'Word Template (.docx)'}
                  </button>
                </div>
              </div>

              <form onSubmit={handleUpload} className="mt-6 space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-1">Document Title *</label>
                    <input
                      type="text"
                      required
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder="e.g. CSE 04 Proctor Details / Sem 3 Timetable / Pending Fees Sheet"
                      className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm outline-none focus:border-[#0B2252]"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-1">Document Type (Optional)</label>
                    <select
                      value={selectedCategory}
                      onChange={(e) => setSelectedCategory(e.target.value)}
                      className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm outline-none focus:border-[#0B2252]"
                    >
                      <option value="auto">Auto-detect Document Type (Recommended)</option>
                      {categoryOptions.map((c) => (
                        <option key={c.code} value={c.code}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1">
                    Description / Context Note <span className="text-xs font-normal text-slate-400">(optional — verified against file contents)</span>
                  </label>
                  <textarea
                    rows={2}
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="Optional short note (e.g. 'Applies to Odd 2026 3rd Sem CSE Sections 01–04' or 'Pending tuition fee list as of Dec 2026')."
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2 text-sm outline-none focus:border-[#0B2252]"
                  />
                </div>

                <div className="rounded-2xl border border-slate-100 bg-slate-50/60 p-3.5 space-y-2.5">
                  <p className="text-xs font-semibold text-slate-600">
                    Optional Scope Hints (auto-detected from file contents if left blank)
                  </p>
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                    <div>
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Department</label>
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
                        className="w-full rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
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
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Semester</label>
                      <select
                        value={semesterHint}
                        onChange={(e) => setSemesterHint(e.target.value)}
                        className="w-full rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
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
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Section</label>
                      <select
                        value={sectionHint}
                        onChange={(e) => setSectionHint(e.target.value)}
                        className="w-full rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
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
                    <div>
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Academic Year</label>
                      <input
                        type="text"
                        value={academicYearHint}
                        onChange={(e) => setAcademicYearHint(e.target.value)}
                        placeholder="e.g. 2026-27"
                        className="w-full rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-[#0B2252]"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Exam Name</label>
                      <input
                        type="text"
                        value={examNameHint}
                        onChange={(e) => setExamNameHint(e.target.value)}
                        placeholder="e.g. CIE-2 / SEE"
                        className="w-full rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-[#0B2252]"
                      />
                    </div>
                  </div>
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1.5">
                    File (PDF, Word .docx/.doc*, Excel .xlsx/.xls, CSV, PPTX, TXT, RTF, PNG/JPG/WebP — max 10 MB)
                  </label>
                  <label className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-4 py-6 text-center transition hover:border-[#0B2252]">
                    <FileSpreadsheet className="h-7 w-7 text-[#0B2252] mb-2" />
                    <span className="text-sm font-medium text-slate-700">
                      {selectedFile ? selectedFile.name : 'Click to choose university document'}
                    </span>
                    <span className="mt-1 text-xs text-slate-400">
                      Original file stays unmodified in Neon Object Storage. Templates are optional helpers, never required.
                    </span>
                    <input
                      type="file"
                      accept=".pdf,.docx,.doc,.txt,.rtf,.xlsx,.xls,.csv,.pptx,.png,.jpg,.jpeg,.webp"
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
                  {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileUp className="h-4 w-4" />}
                  <span>{uploading ? uploadPhaseText : localPaired && localHealth?.running ? 'Process Locally on Mac & Stage Draft' : 'Upload & Auto-Extract'}</span>
                </button>
              </form>
            </div>
          </div>

          {/* UNIFIED DOCUMENT LIBRARY */}
          <div className="rounded-3xl border border-slate-200 bg-white overflow-hidden">
            <div className="border-b border-slate-100 px-6 py-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="font-display text-lg font-bold text-[#0B2252]">Document Library</h2>
                  <p className="text-xs text-slate-500">
                    Unified registry of all uploaded university documents. Review extracted content, approve, publish live, replace, or archive.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={docSearchQuery}
                      onChange={(e) => setDocSearchQuery(e.target.value)}
                      placeholder="Filter title or branch..."
                      className="rounded-xl border border-slate-200 pl-8 pr-3 py-1.5 text-xs outline-none focus:border-[#0B2252]"
                    />
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 cursor-pointer px-2">
                    <input
                      type="checkbox"
                      checked={showArchived}
                      onChange={(e) => setShowArchived(e.target.checked)}
                    />
                    Show archived
                  </label>
                  <button
                    type="button"
                    onClick={fetchDocs}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${loadingDocs ? 'animate-spin' : ''}`} />
                    Refresh
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {DOC_FILTER_CHIPS.map((chip) => {
                  const active = docCategoryFilter === chip.id;
                  return (
                    <button
                      key={chip.id}
                      type="button"
                      onClick={() => setDocCategoryFilter(chip.id)}
                      className={`rounded-full px-3 py-1 text-xs font-medium transition cursor-pointer ${
                        active
                          ? 'bg-[#0B2252] text-white'
                          : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                      }`}
                    >
                      {chip.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {visibleDocs.length === 0 ? (
              <div className="p-10 text-center text-sm text-slate-500">
                No documents match the current filter. Upload a document above to begin.
              </div>
            ) : (
              <div className="divide-y divide-slate-100">
                {visibleDocs.map((doc) => (
                  <div
                    key={doc.id}
                    className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 px-6 py-4 hover:bg-slate-50/70"
                  >
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-sm text-slate-900">{doc.title}</span>
                        <StatusBadge status={doc.status} />
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700 capitalize">
                          {doc.doc_category.replace(/_/g, ' ')}
                        </span>
                        {(doc.department || doc.semester || doc.section || doc.academic_year) && (
                          <span className="rounded-full bg-[#0B2252]/5 px-2 py-0.5 text-[11px] font-medium text-[#0B2252]">
                            {[doc.department, doc.semester ? `Sem ${doc.semester}` : null, doc.section, doc.academic_year]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                        )}
                        {doc.mismatch_warning && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-medium text-red-800">
                            <AlertTriangle className="h-3 w-3" /> Title/Content Check
                          </span>
                        )}
                        {doc.flagged_count ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                            <AlertTriangle className="h-3 w-3" /> {doc.flagged_count} flagged
                          </span>
                        ) : null}
                      </div>
                      <p className="text-xs text-slate-500">
                        {doc.original_filename} · v{doc.version_number} · {(doc.file_size_bytes / 1024).toFixed(1)} KB
                        {doc.processing_source ? ` · ${doc.processing_source}` : ''}
                        {doc.storage_provider ? ` · ${doc.storage_provider}` : ''}
                        {typeof doc.entry_count === 'number' ? ` · ${doc.entry_count} records` : ''}
                        {typeof doc.chunk_count === 'number' ? ` · ${doc.chunk_count} chunks` : ''}
                        {' · '}
                        {new Date(doc.created_at).toLocaleDateString('en-IN')}
                      </p>
                      {(doc.description || doc.summary_text) && (
                        <p className="text-xs text-slate-600 line-clamp-1">{doc.description || doc.summary_text}</p>
                      )}
                      {doc.error_message && (
                        <p className="text-xs text-red-700 bg-red-50 rounded-lg px-2.5 py-1 inline-block">
                          Error: {doc.error_message}
                        </p>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => openReview(doc.id)}
                        className="rounded-xl bg-[#0B2252] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#13316E] cursor-pointer"
                      >
                        Review & Publish
                      </button>
                      {doc.status !== 'published' && doc.status !== 'archived' && doc.status !== 'failed' && doc.status !== 'awaiting_cloud_ai' && (
                        <button
                          type="button"
                          onClick={() => handleQuickPublish(doc)}
                          title="Make this document active and searchable by students immediately"
                          className="rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700 cursor-pointer"
                        >
                          Publish Live
                        </button>
                      )}
                      {doc.status !== 'published' && doc.status !== 'approved' && doc.status !== 'archived' && doc.status !== 'failed' && doc.status !== 'awaiting_cloud_ai' && (
                        <button
                          type="button"
                          onClick={() => handleQuickApprove(doc)}
                          title="Mark as reviewed/approved on hold without publishing live to students yet"
                          className="rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 cursor-pointer"
                        >
                          Approve (Hold)
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => triggerReplace(doc)}
                        title="Upload new file version to replace this document"
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-2.5 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100 cursor-pointer"
                      >
                        <Upload className="h-3.5 w-3.5" /> Replace
                      </button>
                      <button
                        type="button"
                        onClick={() => handleReprocess(doc.id)}
                        title="Re-run extraction"
                        className="rounded-xl border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 cursor-pointer"
                      >
                        <RefreshCw className="h-4 w-4" />
                      </button>
                      {doc.status !== 'archived' && (
                        <button
                          type="button"
                          onClick={() => handleArchive(doc)}
                          title="Archive document"
                          className="rounded-xl border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 cursor-pointer"
                        >
                          <Archive className="h-4 w-4" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => handleDelete(doc)}
                        title="Delete document permanently"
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
                <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-slate-600">
                  {reviewDoc.processing_source && (
                    <span className="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2 py-0.5">
                      <Cpu className="h-3 w-3" /> {reviewDoc.processing_source}
                    </span>
                  )}
                  {reviewDoc.storage_provider && (
                    <span className="rounded-lg bg-slate-100 px-2 py-0.5">
                      Storage: {reviewDoc.storage_provider}
                    </span>
                  )}
                  {typeof reviewDoc.page_or_sheet_count === 'number' && (
                    <span className="rounded-lg bg-slate-100 px-2 py-0.5">
                      Pages/Sheets: {reviewDoc.page_or_sheet_count}
                    </span>
                  )}
                  {typeof reviewDoc.extracted_chars === 'number' && (
                    <span className="rounded-lg bg-slate-100 px-2 py-0.5">
                      Digital chars: {reviewDoc.extracted_chars.toLocaleString()}
                    </span>
                  )}
                  {typeof reviewDoc.ocr_chars === 'number' && reviewDoc.ocr_chars > 0 && (
                    <span className="rounded-lg bg-blue-50 text-blue-800 px-2 py-0.5">
                      OCR chars: {reviewDoc.ocr_chars.toLocaleString()}
                      {reviewDoc.ocr_confidence_avg !== null && reviewDoc.ocr_confidence_avg !== undefined
                        ? ` (${reviewDoc.ocr_confidence_avg}% avg conf)`
                        : ''}
                    </span>
                  )}
                  {typeof reviewDoc.processing_duration_ms === 'number' && reviewDoc.processing_duration_ms > 0 && (
                    <span className="rounded-lg bg-slate-100 px-2 py-0.5">
                      Time: {reviewDoc.processing_duration_ms} ms
                    </span>
                  )}
                </div>
                {reviewDoc.mismatch_warning && (
                  <div className="mt-2 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
                    <strong>Title vs Content Verification Flag:</strong> {reviewDoc.mismatch_warning}
                  </div>
                )}
                {reviewDoc.unreadable_sections && reviewDoc.unreadable_sections.length > 0 && (
                  <div className="mt-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                    <strong>Flagged / Unreadable Sections ({reviewDoc.unreadable_sections.length}):</strong>{' '}
                    {reviewDoc.unreadable_sections
                      .map((u) => `${u.location || 'Section'}: ${u.reason || 'Verify'}`)
                      .join(' · ')}
                  </div>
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

            {/* Editable Scope & Description Metadata */}
            <div className="rounded-2xl border border-slate-100 bg-slate-50/70 p-3.5 space-y-2.5">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Department</label>
                  <input
                    value={reviewDepartment}
                    onChange={(e) => setReviewDepartment(e.target.value)}
                    placeholder="e.g. CSE"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Semester</label>
                  <input
                    type="number"
                    min={1}
                    max={8}
                    value={reviewSemester}
                    onChange={(e) => setReviewSemester(e.target.value)}
                    placeholder="1–8"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Section</label>
                  <input
                    value={reviewSection}
                    onChange={(e) => setReviewSection(e.target.value)}
                    placeholder="e.g. CSE04"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Academic Year</label>
                  <input
                    value={reviewAcademicYear}
                    onChange={(e) => setReviewAcademicYear(e.target.value)}
                    placeholder="e.g. 2026-27"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Effective Date</label>
                  <input
                    value={reviewEffectiveDate}
                    onChange={(e) => setReviewEffectiveDate(e.target.value)}
                    placeholder="YYYY-MM-DD"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                  />
                </div>
              </div>
              <div className="text-xs">
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Description / Admin Note</label>
                <input
                  value={reviewDescription}
                  onChange={(e) => setReviewDescription(e.target.value)}
                  placeholder="Optional admin context description"
                  className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1"
                />
              </div>
            </div>

            {(reviewDoc.status === 'awaiting_cloud_ai' || geminiEstNote) && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-purple-200 bg-purple-50/70 px-4 py-3 text-xs text-purple-950">
                <div className="space-y-0.5 max-w-2xl">
                  <p className="font-semibold flex items-center gap-1.5">
                    <Sparkles className="h-3.5 w-3.5 text-purple-700" />
                    Optional Cloud Gemini Fallback (Explicit Admin Consent Required)
                  </p>
                  <p className="text-purple-800">
                    {geminiEstNote ||
                      reviewDoc.error_message ||
                      'Saptha AI never calls Gemini automatically on uploads. Approve below only if you want Gemini to analyze or structure this document.'}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={runningGeminiFallback}
                  onClick={handleExplicitGeminiFallback}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-purple-700 px-3.5 py-2 font-semibold text-white hover:bg-purple-800 disabled:opacity-60 cursor-pointer"
                >
                  {runningGeminiFallback && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  <span>{runningGeminiFallback ? 'Running Gemini...' : 'Run Cloud Gemini Fallback'}</span>
                </button>
              </div>
            )}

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
            ) : reviewCategory === 'exam_seating' ? (() => {
              const EXAM_PAGE_SIZE = 40;
              const roomCounts = new Map<string, number>();
              let flaggedExamCount = 0;
              for (const row of examDrafts) {
                const rm = (row.room_number || '').trim();
                if (rm) roomCounts.set(rm, (roomCounts.get(rm) || 0) + 1);
                if (row.needs_review) flaggedExamCount += 1;
              }
              const sortedRooms = Array.from(roomCounts.keys()).sort((a, b) => a.localeCompare(b));
              const q = examSearch.trim().toLowerCase();
              const filteredExamIndices: number[] = [];
              examDrafts.forEach((row, idx) => {
                if (flaggedOnly && !row.needs_review) return;
                if (examRoomFilter !== 'all' && (row.room_number || '').trim() !== examRoomFilter) return;
                if (q) {
                  const hay = [
                    row.srn,
                    row.student_name || '',
                    row.exam_name || '',
                    row.subject_name || '',
                    row.subject_code || '',
                    row.room_number || '',
                    row.block_or_floor || '',
                  ]
                    .join(' ')
                    .toLowerCase();
                  if (!hay.includes(q)) return;
                }
                filteredExamIndices.push(idx);
              });
              const totalExamPages = Math.max(1, Math.ceil(filteredExamIndices.length / EXAM_PAGE_SIZE));
              const safeExamPage = Math.min(examPage, totalExamPages - 1);
              const startSlice = safeExamPage * EXAM_PAGE_SIZE;
              const pagedExamIndices = filteredExamIndices.slice(startSlice, startSlice + EXAM_PAGE_SIZE);

              return (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                    <input
                      type="checkbox"
                      checked={replacePrevExam}
                      onChange={(e) => setReplacePrevExam(e.target.checked)}
                    />
                    Archive previous active exam seating records when publishing (prevents mixing old & new exams)
                  </label>
                  <span className="text-xs text-slate-500">
                    Showing {filteredExamIndices.length === 0 ? 0 : startSlice + 1}–{Math.min(startSlice + EXAM_PAGE_SIZE, filteredExamIndices.length)} of {filteredExamIndices.length} ({examDrafts.length} total)
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-slate-50/70 p-2">
                  <input
                    type="text"
                    value={examSearch}
                    onChange={(e) => {
                      setExamSearch(e.target.value);
                      setExamPage(0);
                    }}
                    placeholder="Filter by SRN, subject, code, room..."
                    className="min-w-[200px] flex-1 rounded border border-slate-200 bg-white px-2.5 py-1 text-xs"
                  />
                  <select
                    value={examRoomFilter}
                    onChange={(e) => {
                      setExamRoomFilter(e.target.value);
                      setExamPage(0);
                    }}
                    className="rounded border border-slate-200 bg-white px-2 py-1 text-xs"
                  >
                    <option value="all">All Rooms ({examDrafts.length})</option>
                    {sortedRooms.map((rm) => (
                      <option key={rm} value={rm}>
                        Room {rm} ({roomCounts.get(rm)})
                      </option>
                    ))}
                  </select>
                  <label className="inline-flex items-center gap-1.5 rounded border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={flaggedOnly}
                      onChange={(e) => {
                        setFlaggedOnly(e.target.checked);
                        setExamPage(0);
                      }}
                    />
                    Flagged only ({flaggedExamCount})
                  </label>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="p-2">SRN</th>
                        <th className="p-2">Exam</th>
                        <th className="p-2">Subject &amp; Code</th>
                        <th className="p-2">Date</th>
                        <th className="p-2">Start – End</th>
                        <th className="p-2">Room / Section</th>
                        <th className="p-2">Seat</th>
                        <th className="p-2">Note / Flag</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {pagedExamIndices.map((idx) => {
                        const row = examDrafts[idx];
                        return (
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
                              value={row.exam_name || ''}
                              placeholder="III - IA-II"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, exam_name: e.target.value || null } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5 space-y-1">
                            <input
                              value={row.subject_name || ''}
                              placeholder="Subject Name"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, subject_name: e.target.value || null } : r))
                                )
                              }
                              className="w-40 rounded border border-slate-200 px-2 py-1 block"
                            />
                            <input
                              value={row.subject_code || ''}
                              placeholder="Code (e.g. 25BECSE305)"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, subject_code: e.target.value.toUpperCase() || null } : r))
                                )
                              }
                              className="w-40 rounded border border-slate-200 px-2 py-0.5 text-[11px] font-mono text-slate-600 block"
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
                            <div className="flex items-center gap-1">
                              <input
                                value={row.start_time || ''}
                                placeholder="HH:MM"
                                onChange={(e) =>
                                  setExamDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, start_time: e.target.value || null } : r))
                                  )
                                }
                                className="w-14 rounded border border-slate-200 px-1.5 py-1"
                              />
                              <span className="text-slate-400">–</span>
                              <input
                                value={row.end_time || ''}
                                placeholder="HH:MM"
                                onChange={(e) =>
                                  setExamDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, end_time: e.target.value || null } : r))
                                  )
                                }
                                className="w-14 rounded border border-slate-200 px-1.5 py-1"
                              />
                            </div>
                          </td>
                          <td className="p-1.5 space-y-1">
                            <input
                              value={row.room_number || ''}
                              placeholder="Room"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, room_number: e.target.value || null } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1 font-medium block"
                            />
                            <input
                              value={row.block_or_floor || ''}
                              placeholder="Section / Block"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, block_or_floor: e.target.value || null } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 block"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.seat_number || ''}
                              placeholder="—"
                              onChange={(e) =>
                                setExamDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, seat_number: e.target.value || null } : r))
                                )
                              }
                              className="w-16 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5 max-w-[180px]">
                            <label className="inline-flex items-center gap-1 text-[11px] text-slate-600 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={Boolean(row.needs_review)}
                                onChange={(e) =>
                                  setExamDrafts((prev) =>
                                    prev.map((r, i) => (i === idx ? { ...r, needs_review: e.target.checked } : r))
                                  )
                                }
                              />
                              <span className={row.needs_review ? 'text-amber-800 font-medium' : 'text-emerald-700'}>
                                {row.needs_review ? 'Review' : 'OK'}
                              </span>
                            </label>
                            {row.review_note && (
                              <p className="mt-0.5 text-[11px] text-amber-800 leading-tight">{row.review_note}</p>
                            )}
                          </td>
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
                        );
                      })}
                      {pagedExamIndices.length === 0 && (
                        <tr>
                          <td colSpan={9} className="p-4 text-center text-xs text-slate-500">
                            No exam seating entries match the current filter.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setExamSearch('');
                        setExamRoomFilter('all');
                        setFlaggedOnly(false);
                        const nextLen = examDrafts.length + 1;
                        setExamDrafts((prev) => [
                          ...prev,
                          {
                            srn: '',
                            exam_name: null,
                            exam_date: null,
                            start_time: '09:30',
                            end_time: null,
                            subject_name: '',
                            subject_code: null,
                            room_number: '',
                            seat_number: null,
                            block_or_floor: null,
                            needs_review: false,
                          },
                        ]);
                        setExamPage(Math.max(0, Math.ceil(nextLen / EXAM_PAGE_SIZE) - 1));
                      }}
                      className="rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                    >
                      + Add Seat Row
                    </button>
                    {totalExamPages > 1 && (
                      <div className="flex items-center gap-2 text-xs">
                        <button
                          type="button"
                          disabled={safeExamPage === 0}
                          onClick={() => setExamPage((p) => Math.max(0, p - 1))}
                          className="rounded border border-slate-200 px-2.5 py-1 disabled:opacity-40 hover:bg-slate-50 cursor-pointer"
                        >
                          Previous
                        </button>
                        <span className="text-slate-600">
                          Page {safeExamPage + 1} of {totalExamPages}
                        </span>
                        <button
                          type="button"
                          disabled={safeExamPage + 1 >= totalExamPages}
                          onClick={() => setExamPage((p) => Math.min(totalExamPages - 1, p + 1))}
                          className="rounded border border-slate-200 px-2.5 py-1 disabled:opacity-40 hover:bg-slate-50 cursor-pointer"
                        >
                          Next
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
              );
            })() : reviewCategory === 'academic_calendar' ? (
              <div className="space-y-3">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="p-2">Event Title</th>
                        <th className="p-2">Type</th>
                        <th className="p-2">Start Date</th>
                        <th className="p-2">End Date</th>
                        <th className="p-2">Details</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {calDrafts.map((row, idx) => (
                        <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/70' : ''}>
                          <td className="p-1.5">
                            <input
                              value={row.event_title}
                              onChange={(e) =>
                                setCalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, event_title: e.target.value } : r))
                                )
                              }
                              className="w-52 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.event_type}
                              onChange={(e) =>
                                setCalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, event_type: e.target.value } : r))
                                )
                              }
                              className="w-24 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.start_date || ''}
                              placeholder="YYYY-MM-DD"
                              onChange={(e) =>
                                setCalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, start_date: e.target.value || null } : r))
                                )
                              }
                              className="w-28 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.end_date || ''}
                              placeholder="YYYY-MM-DD"
                              onChange={(e) =>
                                setCalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, end_date: e.target.value || null } : r))
                                )
                              }
                              className="w-28 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <input
                              value={row.details || ''}
                              onChange={(e) =>
                                setCalDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, details: e.target.value || null } : r))
                                )
                              }
                              className="w-48 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setCalDrafts((prev) => prev.filter((_, i) => i !== idx))}
                              className="text-red-500 hover:text-red-700 cursor-pointer"
                              title="Remove event"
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
                      setCalDrafts((prev) => [
                        ...prev,
                        {
                          event_title: '',
                          event_type: 'academic',
                          start_date: null,
                          end_date: null,
                          details: null,
                          needs_review: false,
                        },
                      ])
                    }
                    className="mt-2 rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    + Add Calendar Event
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

            {studentDrafts.length > 0 && (
              <div className="rounded-2xl border border-indigo-200 bg-indigo-50/40 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs font-bold text-[#0B2252]">
                    <Lock className="h-3.5 w-3.5 text-indigo-700" />
                    <span>SRN-Locked Private Student Records ({studentDrafts.length})</span>
                  </div>
                  <span className="text-[11px] text-indigo-800">
                    Strictly isolated per authenticated SRN — excluded from shared public search.
                  </span>
                </div>
                <div className="overflow-x-auto max-h-64 overflow-y-auto rounded-xl border border-indigo-100 bg-white">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600 sticky top-0">
                      <tr>
                        <th className="p-2">SRN</th>
                        <th className="p-2">Category</th>
                        <th className="p-2">Record Title</th>
                        <th className="p-2">Private Fields (JSON)</th>
                        <th className="p-2">As of</th>
                        <th className="p-2"></th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {studentDrafts.slice(0, 60).map((row, idx) => (
                        <tr key={row.id || idx} className={row.needs_review ? 'bg-amber-50/60' : ''}>
                          <td className="p-1.5 font-mono font-semibold text-[#0B2252]">{row.srn}</td>
                          <td className="p-1.5">{row.record_category}</td>
                          <td className="p-1.5">
                            <input
                              value={row.title || ''}
                              onChange={(e) =>
                                setStudentDrafts((prev) =>
                                  prev.map((r, i) => (i === idx ? { ...r, title: e.target.value } : r))
                                )
                              }
                              className="w-36 rounded border border-slate-200 px-2 py-1"
                            />
                          </td>
                          <td className="p-1.5 font-mono text-[11px] text-slate-700 max-w-sm">
                            {Object.entries(row.data || {})
                              .map(([k, v]) => `${k}: ${String(v)}`)
                              .join(' | ') || '—'}
                          </td>
                          <td className="p-1.5 text-slate-500">{row.as_of_date || '—'}</td>
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setStudentDrafts((prev) => prev.filter((_, i) => i !== idx))}
                              className="text-red-500 hover:text-red-700 cursor-pointer"
                              title="Remove student record"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {studentDrafts.length > 60 && (
                    <p className="p-2 text-[11px] text-slate-500">
                      Showing first 60 of {studentDrafts.length} SRN-locked records (all {studentDrafts.length} are preserved).
                    </p>
                  )}
                </div>
              </div>
            )}

            {reviewDoc.structured_payload && Object.keys(reviewDoc.structured_payload).length > 0 && (
              <div className="border-t border-slate-100 pt-3">
                <button
                  type="button"
                  onClick={() => setShowEntities((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0B2252] cursor-pointer"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {showEntities ? 'Hide' : 'Preview'} Universal Structured Representation & Entities
                </button>
                {showEntities && (
                  <pre className="mt-2 max-h-52 overflow-y-auto whitespace-pre-wrap rounded-2xl border border-slate-200 bg-slate-50 p-3 text-[11px] font-mono text-slate-700">
                    {JSON.stringify(reviewDoc.structured_payload, null, 2).slice(0, 6000)}
                  </pre>
                )}
              </div>
            )}

            <div className="border-t border-slate-100 pt-3">
              <button
                type="button"
                onClick={() => setShowSearchQuestions((v) => !v)}
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0B2252] cursor-pointer"
              >
                <Search className="h-3.5 w-3.5" />
                {showSearchQuestions ? 'Hide' : 'Review & Edit'} Auto-Generated Student Search Variations ({searchQuestionDrafts.length})
              </button>
              {showSearchQuestions && (
                <div className="mt-2 space-y-2 rounded-2xl border border-slate-200 bg-slate-50 p-3 text-xs">
                  <p className="text-[11px] text-slate-500">
                    Generated strictly from verified extracted fields to improve natural-language discovery. Answers always come from verified DB records.
                  </p>
                  <div className="max-h-48 overflow-y-auto space-y-1.5">
                    {searchQuestionDrafts.map((sq, sIdx) => (
                      <div key={sq.id || sIdx} className="flex items-center gap-2">
                        <input
                          value={sq.question_text}
                          onChange={(e) =>
                            setSearchQuestionDrafts((prev) =>
                              prev.map((q, i) => (i === sIdx ? { ...q, question_text: e.target.value } : q))
                            )
                          }
                          className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs"
                        />
                        <button
                          type="button"
                          onClick={() => setSearchQuestionDrafts((prev) => prev.filter((_, i) => i !== sIdx))}
                          className="text-red-500 hover:text-red-700 cursor-pointer"
                          title="Remove question"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setSearchQuestionDrafts((prev) => [
                        ...prev,
                        { question_text: '', doc_category: reviewCategory },
                      ])
                    }
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100 cursor-pointer"
                  >
                    + Add Search Question
                  </button>
                </div>
              )}
            </div>

            {reviewDoc.extracted_tables && reviewDoc.extracted_tables.length > 0 && (
              <div className="border-t border-slate-100 pt-3">
                <button
                  type="button"
                  onClick={() => setShowTables((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0B2252] cursor-pointer"
                >
                  <FileSpreadsheet className="h-3.5 w-3.5" />
                  {showTables ? 'Hide' : 'Preview'} Extracted Tables ({reviewDoc.extracted_tables.length})
                </button>
                {showTables && (
                  <div className="mt-2 max-h-56 overflow-y-auto space-y-2 rounded-2xl border border-slate-200 bg-slate-50 p-3 text-xs">
                    {reviewDoc.extracted_tables.map((t, tIdx) => (
                      <div key={tIdx} className="rounded-xl bg-white p-2.5 border border-slate-200/70">
                        <p className="font-semibold text-[#0B2252] mb-1">
                          Table #{tIdx + 1}
                          {t.source_sheet ? ` · Sheet ${t.source_sheet}` : ''}
                          {t.source_page ? ` · Page ${t.source_page}` : ''}
                          {typeof t.row_count === 'number' ? ` (${t.row_count} rows)` : ''}
                        </p>
                        {(t.rows || []).slice(0, 6).map((r, rIdx) => (
                          <p key={rIdx} className="font-mono text-[11px] text-slate-600 truncate">
                            {r.join(' | ')}
                          </p>
                        ))}
                      </div>
                    ))}
                  </div>
                )}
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
                          {c.extraction_method ? ` · ${c.extraction_method}` : ''}
                          {c.ocr_confidence !== null && c.ocr_confidence !== undefined ? ` (${c.ocr_confidence}% OCR)` : ''}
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

            {reviewDoc.raw_extracted_text && (
              <div className="border-t border-slate-100 pt-3">
                <button
                  type="button"
                  onClick={() => setShowRawText((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-600 cursor-pointer"
                >
                  <FileText className="h-3.5 w-3.5" />
                  {showRawText ? 'Hide' : 'Preview'} Raw Extracted Transcript ({reviewDoc.raw_extracted_text.length.toLocaleString()} chars)
                </button>
                {showRawText && (
                  <pre className="mt-2 max-h-52 overflow-y-auto whitespace-pre-wrap rounded-2xl border border-slate-200 bg-slate-50 p-3 text-[11px] font-mono text-slate-700">
                    {reviewDoc.raw_extracted_text.slice(0, 6000)}
                  </pre>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-4">
              <button
                type="button"
                disabled={savingReview}
                onClick={() => handleSaveAndPublish(false, false)}
                className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
              >
                Save Draft Edits
              </button>
              <button
                type="button"
                disabled={savingReview}
                onClick={() => handleSaveAndPublish(false, true)}
                className="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2 text-xs font-semibold text-indigo-800 hover:bg-indigo-100 cursor-pointer"
              >
                Approve (Hold)
              </button>
              <button
                type="button"
                disabled={savingReview}
                onClick={() => handleSaveAndPublish(true, false)}
                className="inline-flex items-center gap-2 rounded-xl bg-[#0B2252] px-5 py-2 text-xs font-semibold text-white hover:bg-[#13316E] cursor-pointer"
              >
                {savingReview && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Approve & Publish Live
              </button>
            </div>
          </div>
        )}
      </main>
    </div>
  );
};
