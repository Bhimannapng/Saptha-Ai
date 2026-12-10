import React from 'react';
import { ShieldCheck, Sparkles, AlertCircle, Loader2 } from 'lucide-react';

interface LoginScreenProps {
  loadingMode: 'student' | 'admin' | null;
  slowServer: boolean;
  errorMessage: string | null;
  onLogin: (mode: 'student' | 'admin') => void;
}

function GoogleIcon() {
  return (
    <svg className="h-5 w-5 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
      />
      <path
        fill="#FBBC05"
        d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
      />
    </svg>
  );
}

export const LoginScreen: React.FC<LoginScreenProps> = ({
  loadingMode,
  slowServer,
  errorMessage,
  onLogin,
}) => {
  const isBusy = loadingMode !== null;

  return (
    <div className="min-h-screen flex flex-col justify-between bg-[#F8F9FC] px-4 py-8 sm:px-6">
      <div className="mx-auto w-full max-w-md flex-1 flex flex-col justify-center animate-fade-up">
        <div className="bg-white border border-slate-200/80 rounded-3xl shadow-[0_12px_40px_-12px_rgba(11,34,82,0.10)] p-7 sm:p-10 text-center">
          <div className="mx-auto mb-5 flex flex-col items-center">
            <img
              src="/snpsu-crest.png"
              alt="Sapthagiri NPS University Crest"
              className="h-24 w-24 object-contain mb-3"
            />
            <div className="inline-flex items-center gap-1.5 rounded-full bg-[#0B2252]/[0.06] px-3 py-1 text-xs font-medium text-[#0B2252]">
              <Sparkles className="h-3.5 w-3.5 text-[#B6915B]" />
              Sapthagiri NPS University · Bengaluru
            </div>
          </div>

          <h1 className="font-display text-3xl sm:text-4xl font-bold tracking-tight text-[#0B2252]">
            Saptha AI
          </h1>
          <p className="mt-2 text-sm sm:text-base font-medium text-[#8C6D3F]">
            One University. One Intelligence.
          </p>
          <p className="mt-3 text-sm text-slate-500 leading-relaxed">
            Your personal university assistant for class schedules, classrooms, and exam seating.
          </p>

          {errorMessage && (
            <div
              role="alert"
              className="mt-5 flex items-start gap-2.5 rounded-2xl border border-red-200 bg-red-50/80 px-4 py-3 text-left text-sm text-red-800"
            >
              <AlertCircle className="h-4 w-4 mt-0.5 shrink-0 text-red-600" />
              <span>{errorMessage}</span>
            </div>
          )}

          {slowServer && (
            <div className="mt-4 rounded-2xl border border-amber-200 bg-amber-50/90 px-4 py-2.5 text-xs text-amber-900">
              Waking up the Saptha AI server (free-tier startup takes ~30–60s). Please stay on this page...
            </div>
          )}

          <div className="mt-7 space-y-3">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => onLogin('student')}
              className="w-full inline-flex items-center justify-center gap-3 rounded-2xl bg-[#0B2252] px-5 py-3.5 text-sm font-semibold text-white shadow-sm transition hover:bg-[#13316E] active:scale-[0.99] disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer"
            >
              {loadingMode === 'student' ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <span className="rounded-full bg-white p-1">
                  <GoogleIcon />
                </span>
              )}
              <span>{loadingMode === 'student' ? 'Signing in...' : 'Student Login with Google'}</span>
            </button>

            <button
              type="button"
              disabled={isBusy}
              onClick={() => onLogin('admin')}
              className="w-full inline-flex items-center justify-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-5 py-3 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 hover:border-slate-300 active:scale-[0.99] disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer"
            >
              {loadingMode === 'admin' ? (
                <Loader2 className="h-4 w-4 animate-spin text-[#0B2252]" />
              ) : (
                <ShieldCheck className="h-4 w-4 text-[#B6915B]" />
              )}
              <span>{loadingMode === 'admin' ? 'Verifying admin...' : 'Admin Login'}</span>
            </button>
          </div>

          <p className="mt-6 text-xs text-slate-400">
            Authenticated securely with Google via Firebase. Admin access is restricted on the server.
          </p>
        </div>
      </div>

      <footer className="text-center text-xs text-slate-400 mt-6">
        Saptha AI · V1 · Sapthagiri NPS University, Chikkasandra, Bengaluru
      </footer>
    </div>
  );
};
