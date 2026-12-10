import React, { useMemo, useState } from 'react';
import { AlertCircle, CheckCircle2, Loader2, LogOut } from 'lucide-react';
import type { CatalogData, StudentProfile } from '../types';

interface ProfileSetupScreenProps {
  email: string;
  initialDisplayName: string;
  catalog: CatalogData;
  slowServer: boolean;
  onSave: (payload: {
    full_name: string;
    branch: string;
    semester: number;
    section: string;
    srn: string;
  }) => Promise<StudentProfile>;
  onSignOut: () => void;
}

export const ProfileSetupScreen: React.FC<ProfileSetupScreenProps> = ({
  email,
  initialDisplayName,
  catalog,
  slowServer,
  onSave,
  onSignOut,
}) => {
  const [fullName, setFullName] = useState(initialDisplayName);
  const [branch, setBranch] = useState('');
  const [semester, setSemester] = useState('');
  const [section, setSection] = useState('');
  const [srn, setSrn] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const normalizedSrn = srn.replace(/\s+/g, '').toUpperCase();
  const branchSections = useMemo(
    () => (branch ? catalog.sections_by_branch?.[branch] || [] : []),
    [branch, catalog.sections_by_branch]
  );

  const handleBranchChange = (nextBranch: string) => {
    setBranch(nextBranch);
    const allowed = nextBranch ? catalog.sections_by_branch?.[nextBranch] || [] : [];
    if (!allowed.includes(section)) {
      setSection('');
    }
  };
  const srnRegex = useMemo(() => {
    try {
      return new RegExp(catalog.srn_regex);
    } catch {
      return /^\d{2}SUU[A-Z]{2,8}\d{3,4}$/;
    }
  }, [catalog.srn_regex]);

  const srnValid = normalizedSrn.length > 0 && srnRegex.test(normalizedSrn);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (fullName.trim().length < 2) {
      setError('Please enter your full name.');
      return;
    }
    if (!branch) {
      setError('Please select your branch.');
      return;
    }
    if (!semester) {
      setError('Please select your semester.');
      return;
    }
    if (!section) {
      setError('Please select your section.');
      return;
    }
    if (!srnValid) {
      setError(`Invalid SRN format. Example format: ${catalog.srn_example}`);
      return;
    }

    setSubmitting(true);
    try {
      await onSave({
        full_name: fullName.trim(),
        branch,
        semester: Number(semester),
        section,
        srn: normalizedSrn,
      });
    } catch (err: unknown) {
      setError((err as Error)?.message || 'Unable to save profile. Please verify your details.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#F8F9FC] px-4 py-8 sm:px-6 flex flex-col justify-center">
      <div className="mx-auto w-full max-w-lg animate-fade-up">
        <div className="mb-4 flex items-center justify-between px-1">
          <div className="flex items-center gap-2.5">
            <img src="/snpsu-shield.jpg" alt="SNPSU" className="h-8 w-8 rounded-lg object-cover" />
            <div>
              <p className="font-display text-sm font-bold text-[#0B2252]">Saptha AI</p>
              <p className="text-xs text-slate-500">{email}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onSignOut}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
          >
            <LogOut className="h-3.5 w-3.5" />
            Sign out
          </button>
        </div>

        <div className="bg-white border border-slate-200/80 rounded-3xl shadow-[0_12px_40px_-12px_rgba(11,34,82,0.08)] p-6 sm:p-8">
          <div className="mb-6">
            <span className="inline-block rounded-full bg-[#B6915B]/15 px-3 py-1 text-xs font-semibold text-[#8C6D3F]">
              First-Time Setup Required
            </span>
            <h1 className="mt-3 font-display text-2xl font-bold text-[#0B2252]">
              Complete Your Student Profile
            </h1>
            <p className="mt-1.5 text-sm text-slate-500">
              Saptha AI uses your branch, semester, section, and SRN to deliver accurate timetables and exam seating automatically.
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="mb-5 flex items-start gap-2.5 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
            >
              <AlertCircle className="h-4 w-4 mt-0.5 shrink-0 text-red-600" />
              <span>{error}</span>
            </div>
          )}

          {slowServer && (
            <div className="mb-4 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-900">
              Saving profile while server wakes up (~30–60s on free tier)...
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="fullName" className="block text-sm font-medium text-slate-700 mb-1.5">
                Full Name
              </label>
              <input
                id="fullName"
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="e.g. Aarav Sharma"
                className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-[#0B2252] focus:bg-white focus:ring-2 focus:ring-[#0B2252]/10"
              />
            </div>

            <div>
              <label htmlFor="branch" className="block text-sm font-medium text-slate-700 mb-1.5">
                Branch / Program
              </label>
              <select
                id="branch"
                required
                value={branch}
                onChange={(e) => handleBranchChange(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-[#0B2252] focus:bg-white focus:ring-2 focus:ring-[#0B2252]/10"
              >
                <option value="">Select your branch</option>
                {catalog.branches.map((b) => (
                  <option key={b.code} value={b.code}>
                    {b.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="semester" className="block text-sm font-medium text-slate-700 mb-1.5">
                  Semester
                </label>
                <select
                  id="semester"
                  required
                  value={semester}
                  onChange={(e) => setSemester(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-[#0B2252] focus:bg-white focus:ring-2 focus:ring-[#0B2252]/10"
                >
                  <option value="">Select</option>
                  {catalog.semesters.map((sem) => (
                    <option key={sem} value={sem}>
                      Semester {sem}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="section" className="block text-sm font-medium text-slate-700 mb-1.5">
                  Section
                </label>
                <select
                  id="section"
                  required
                  disabled={!branch}
                  value={section}
                  onChange={(e) => setSection(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-[#0B2252] focus:bg-white focus:ring-2 focus:ring-[#0B2252]/10 disabled:opacity-60 disabled:cursor-not-allowed"
                >
                  <option value="">{branch ? 'Select section' : 'Select branch first'}</option>
                  {branchSections.map((sec) => (
                    <option key={sec} value={sec}>
                      {sec}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label htmlFor="srn" className="block text-sm font-medium text-slate-700">
                  SRN (Student Registration Number)
                </label>
                {normalizedSrn.length > 0 && (
                  <span
                    className={`inline-flex items-center gap-1 text-xs font-medium ${
                      srnValid ? 'text-emerald-700' : 'text-amber-700'
                    }`}
                  >
                    {srnValid ? (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5" /> Valid SRN
                      </>
                    ) : (
                      `e.g. ${catalog.srn_example}`
                    )}
                  </span>
                )}
              </div>
              <input
                id="srn"
                type="text"
                required
                value={srn}
                onChange={(e) => setSrn(e.target.value.toUpperCase())}
                placeholder={`e.g. ${catalog.srn_example}`}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3.5 py-2.5 text-sm font-mono uppercase tracking-wide text-slate-900 outline-none transition focus:border-[#0B2252] focus:bg-white focus:ring-2 focus:ring-[#0B2252]/10"
              />
              <p className="mt-1.5 text-xs text-slate-400">
                Enter your official SNPSU SRN carefully. Used directly to look up your exam seating.
              </p>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="mt-2 w-full inline-flex items-center justify-center gap-2 rounded-2xl bg-[#0B2252] px-5 py-3.5 text-sm font-semibold text-white shadow-sm transition hover:bg-[#13316E] disabled:opacity-60 cursor-pointer"
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              <span>{submitting ? 'Saving Profile...' : 'Continue to Saptha AI'}</span>
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
