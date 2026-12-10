import React, { useEffect, useRef, useState } from 'react';
import { ArrowUp, Download, FileText, Loader2, LogOut, RotateCcw, Sparkles } from 'lucide-react';
import type { AskResponse, StudentProfile } from '../types';
import { api } from '../lib/api';

interface ChatMessage {
  id: string;
  sender: 'student' | 'assistant';
  text: string;
  meta?: Omit<AskResponse, 'answer'>;
  isError?: boolean;
  retryQuestion?: string;
}

interface StudentHomeProps {
  profile: StudentProfile;
  onSignOut: () => void;
}

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

function getIstGreeting(firstName: string): string {
  const hourStr = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: 'numeric',
    hour12: false,
  }).format(new Date());
  const hour = Number(hourStr);
  if (hour < 12) return `Good morning, ${firstName}`;
  if (hour < 17) return `Good afternoon, ${firstName}`;
  return `Good evening, ${firstName}`;
}

function renderFormattedText(text: string) {
  return text.split('\n').map((line, i) => {
    const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    const rendered = parts.map((part, idx) => {
      if (part.startsWith('**') && part.endsWith('**')) {
        return (
          <strong key={idx} className="font-semibold text-slate-900">
            {part.slice(2, -2)}
          </strong>
        );
      }
      if (part.startsWith('`') && part.endsWith('`')) {
        return (
          <code key={idx} className="rounded bg-slate-100 px-1.5 py-0.5 text-xs font-mono text-[#0B2252]">
            {part.slice(1, -1)}
          </code>
        );
      }
      return <React.Fragment key={idx}>{part}</React.Fragment>;
    });

    if (!line.trim()) {
      return <div key={i} className="h-2" />;
    }
    return (
      <p key={i} className="leading-relaxed">
        {rendered}
      </p>
    );
  });
}

const STARTER_PROMPTS = [
  'What is my next class?',
  'Which classroom do I have tomorrow?',
  'Where is my exam seating arrangement?',
  'What is my timetable?',
];

export const StudentHome: React.FC<StudentHomeProps> = ({ profile, onSignOut }) => {
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sending, setSending] = useState(false);
  const [slowServer, setSlowServer] = useState(false);
  const [installEvent, setInstallEvent] = useState<BeforeInstallPromptEvent | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: Event) => {
      e.preventDefault();
      setInstallEvent(e as BeforeInstallPromptEvent);
    };
    window.addEventListener('beforeinstallprompt', handler);
    return () => window.removeEventListener('beforeinstallprompt', handler);
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, sending]);

  const firstName = profile.full_name.split(' ')[0] || profile.full_name;
  const hasConversation = messages.length > 0;

  const submitQuestion = async (rawText: string) => {
    const trimmed = rawText.trim();
    if (!trimmed || sending) return;

    const studentMsg: ChatMessage = {
      id: `${Date.now()}-u`,
      sender: 'student',
      text: trimmed,
    };
    setMessages((prev) => [...prev, studentMsg]);
    setQuestion('');
    setSending(true);

    try {
      const res = await api.askSapthaAI(trimmed, setSlowServer);
      setMessages((prev) => [
        ...prev,
        {
          id: `${Date.now()}-a`,
          sender: 'assistant',
          text: res.answer,
          meta: {
            source_type: res.source_type,
            used_ai: res.used_ai,
            model_used: res.model_used,
            references: res.references,
            ist_timestamp: res.ist_timestamp,
          },
        },
      ]);
    } catch (err: unknown) {
      setMessages((prev) => [
        ...prev,
        {
          id: `${Date.now()}-e`,
          sender: 'assistant',
          text: (err as Error)?.message || 'Unable to reach Saptha AI right now. Please try again.',
          isError: true,
          retryQuestion: trimmed,
        },
      ]);
    } finally {
      setSending(false);
      setSlowServer(false);
    }
  };

  const handleInstallClick = async () => {
    if (!installEvent) return;
    await installEvent.prompt();
    await installEvent.userChoice;
    setInstallEvent(null);
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#F8F9FC]">
      {/* Minimal Header */}
      <header className="sticky top-0 z-20 border-b border-slate-200/70 bg-white/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <img src="/snpsu-shield.jpg" alt="SNPSU" className="h-8 w-8 rounded-lg object-cover" />
            <div>
              <div className="flex items-center gap-1.5">
                <span className="font-display text-base font-bold text-[#0B2252]">Saptha AI</span>
                <span className="hidden sm:inline-block text-xs text-[#8C6D3F] font-medium">
                  · SNPSU
                </span>
              </div>
              <p className="text-[11px] text-slate-500 font-medium">
                {profile.branch} · Sem {profile.semester} · {profile.section} ·{' '}
                <span className="font-mono">{profile.srn}</span>
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {installEvent && (
              <button
                type="button"
                onClick={handleInstallClick}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0B2252]/[0.08] px-3 py-1.5 text-xs font-semibold text-[#0B2252] hover:bg-[#0B2252]/15 cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Install App</span>
              </button>
            )}
            <button
              type="button"
              onClick={onSignOut}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign out</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Assistant Canvas */}
      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 sm:px-6">
        {!hasConversation ? (
          <div className="flex flex-1 flex-col items-center justify-center py-10 text-center animate-fade-up">
            <div className="mb-4 inline-flex items-center gap-1.5 rounded-full border border-[#B6915B]/30 bg-[#F5EFE4]/70 px-3.5 py-1 text-xs font-semibold text-[#8C6D3F]">
              <Sparkles className="h-3.5 w-3.5" />
              One University. One Intelligence.
            </div>
            <h1 className="font-display text-3xl sm:text-4xl font-bold tracking-tight text-[#0B2252]">
              {getIstGreeting(firstName)}
            </h1>
            <p className="mt-2.5 max-w-md text-sm sm:text-base text-slate-500">
              Ask anything about your classes, classrooms, timetable, or exam seating.
            </p>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                submitQuestion(question);
              }}
              className="mt-8 w-full"
            >
              <div className="flex items-end gap-2 rounded-3xl border border-slate-200/90 bg-white p-2.5 shadow-[0_12px_36px_-12px_rgba(11,34,82,0.12)] focus-within:border-[#0B2252] focus-within:ring-4 focus-within:ring-[#0B2252]/[0.06] transition">
                <textarea
                  rows={2}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      submitQuestion(question);
                    }
                  }}
                  placeholder="Ask Saptha AI — e.g. What is my next class?"
                  className="flex-1 resize-none bg-transparent px-3 py-2 text-base text-slate-900 placeholder:text-slate-400 outline-none"
                />
                <button
                  type="submit"
                  disabled={!question.trim() || sending}
                  aria-label="Send question"
                  className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#0B2252] text-white transition hover:bg-[#13316E] disabled:opacity-40 cursor-pointer"
                >
                  <ArrowUp className="h-5 w-5" />
                </button>
              </div>
            </form>

            <div className="mt-5 flex flex-wrap items-center justify-center gap-2">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => submitQuestion(prompt)}
                  className="rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-600 transition hover:border-[#0B2252]/40 hover:text-[#0B2252] cursor-pointer"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 space-y-5 py-6">
              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`flex animate-fade-up ${
                    msg.sender === 'student' ? 'justify-end' : 'justify-start'
                  }`}
                >
                  {msg.sender === 'student' ? (
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-[#0B2252] px-4 py-3 text-sm text-white shadow-sm">
                      {msg.text}
                    </div>
                  ) : (
                    <div
                      className={`max-w-[92%] rounded-2xl rounded-tl-sm border px-5 py-4 text-sm shadow-sm ${
                        msg.isError
                          ? 'border-red-200 bg-red-50 text-red-800'
                          : 'border-slate-200/80 bg-white text-slate-700'
                      }`}
                    >
                      <div className="space-y-1.5">{renderFormattedText(msg.text)}</div>

                      {msg.isError && msg.retryQuestion && (
                        <div className="mt-3">
                          <button
                            type="button"
                            disabled={sending}
                            onClick={() => submitQuestion(msg.retryQuestion!)}
                            className="inline-flex items-center gap-1.5 rounded-xl border border-red-300 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-100/60 disabled:opacity-50 cursor-pointer"
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                            Retry Question
                          </button>
                        </div>
                      )}

                      {msg.meta && (
                        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2.5 text-[11px] text-slate-400">
                          <span className="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-600">
                            {msg.meta.source_type === 'university_records'
                              ? 'Verified University Record'
                              : msg.meta.source_type === 'hybrid'
                                ? 'University Records + AI'
                                : msg.meta.source_type === 'unavailable'
                                  ? 'Record Unavailable'
                                  : 'General Guidance'}
                          </span>
                          {msg.meta.references.map((ref, refIdx) => (
                            <span
                              key={`${ref.document_id}-${refIdx}`}
                              className="inline-flex items-center gap-1 rounded-full bg-[#0B2252]/[0.05] px-2 py-0.5 text-[#0B2252]"
                            >
                              <FileText className="h-3 w-3" />
                              {ref.title} (v{ref.version_number})
                              {ref.source_location ? ` · ${ref.source_location}` : ''}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ))}

              {sending && (
                <div className="flex justify-start animate-fade-up">
                  <div className="inline-flex items-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-500 shadow-sm">
                    <Loader2 className="h-4 w-4 animate-spin text-[#0B2252]" />
                    <span>
                      {slowServer
                        ? 'Waking Saptha AI server (~30–60s on free tier)...'
                        : 'Checking your university records...'}
                    </span>
                  </div>
                </div>
              )}
              <div ref={bottomRef} />
            </div>

            {/* Sticky Bottom Input */}
            <div className="sticky bottom-0 bg-gradient-to-t from-[#F8F9FC] via-[#F8F9FC] to-transparent pb-4 pt-3">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  submitQuestion(question);
                }}
                className="flex items-end gap-2 rounded-2xl border border-slate-200 bg-white p-2 shadow-sm focus-within:border-[#0B2252]"
              >
                <input
                  type="text"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="Ask a follow-up question..."
                  className="flex-1 bg-transparent px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 outline-none"
                />
                <button
                  type="submit"
                  disabled={!question.trim() || sending}
                  aria-label="Send question"
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#0B2252] text-white transition hover:bg-[#13316E] disabled:opacity-40 cursor-pointer"
                >
                  <ArrowUp className="h-4 w-4" />
                </button>
              </form>
            </div>
          </>
        )}
      </main>
    </div>
  );
};
