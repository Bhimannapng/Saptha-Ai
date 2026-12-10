import { useCallback, useEffect, useRef, useState } from 'react';
import { onAuthStateChanged, type User } from 'firebase/auth';
import { Loader2 } from 'lucide-react';
import { AdminDashboard } from './components/AdminDashboard';
import { LoginScreen } from './components/LoginScreen';
import { ProfileSetupScreen } from './components/ProfileSetupScreen';
import { StudentHome } from './components/StudentHome';
import { ApiError, api } from './lib/api';
import {
  auth,
  checkRedirectSignIn,
  signInWithGoogle,
  signOutFirebase,
} from './lib/firebase';
import type { AuthMeResponse, StudentProfile } from './types';

export function App() {
  const [firebaseUser, setFirebaseUser] = useState<User | null>(null);
  const [initializing, setInitializing] = useState(true);
  const [authMe, setAuthMe] = useState<AuthMeResponse | null>(null);
  const [loadingMode, setLoadingMode] = useState<'student' | 'admin' | null>(null);
  const [slowServer, setSlowServer] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const manualLoginActiveRef = useRef(false);

  const syncSessionWithBackend = useCallback(async (mode?: 'student' | 'admin') => {
    const me = await api.getMe(mode, setSlowServer);
    setAuthMe(me);
    return me;
  }, []);

  useEffect(() => {
    let active = true;
    checkRedirectSignIn();

    const unsub = onAuthStateChanged(auth, async (user) => {
      if (!active) return;
      setFirebaseUser(user);
      if (!user) {
        setAuthMe(null);
        setInitializing(false);
        return;
      }

      // Avoid duplicate /api/auth/me request while handleLogin is explicitly syncing the same session.
      if (manualLoginActiveRef.current) {
        return;
      }

      const pendingMode = sessionStorage.getItem('saptha_login_mode') as 'student' | 'admin' | null;
      try {
        await syncSessionWithBackend(pendingMode || undefined);
        sessionStorage.removeItem('saptha_login_mode');
      } catch (err: unknown) {
        sessionStorage.removeItem('saptha_login_mode');
        const message = (err as Error)?.message || 'Authentication check failed.';
        setErrorMsg(message);
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
          await signOutFirebase();
          setAuthMe(null);
        }
      } finally {
        if (active) setInitializing(false);
      }
    });

    return () => {
      active = false;
      unsub();
    };
  }, [syncSessionWithBackend]);

  const handleLogin = async (mode: 'student' | 'admin') => {
    setErrorMsg(null);
    setLoadingMode(mode);
    manualLoginActiveRef.current = true;
    sessionStorage.setItem('saptha_login_mode', mode);
    try {
      await signInWithGoogle();
      await syncSessionWithBackend(mode);
      sessionStorage.removeItem('saptha_login_mode');
    } catch (err: unknown) {
      const msg = (err as Error)?.message || '';
      if (msg === 'REDIRECT_STARTED') {
        return;
      }
      sessionStorage.removeItem('saptha_login_mode');
      if (err instanceof ApiError && err.status === 403) {
        await signOutFirebase();
        setAuthMe(null);
      }
      setErrorMsg(msg || 'Google sign-in failed. Please try again.');
    } finally {
      manualLoginActiveRef.current = false;
      setLoadingMode(null);
      setSlowServer(false);
    }
  };

  const handleProfileSave = async (payload: {
    full_name: string;
    branch: string;
    semester: number;
    section: string;
    srn: string;
  }): Promise<StudentProfile> => {
    const saved = await api.saveProfile(payload, setSlowServer);
    setAuthMe((prev) =>
      prev
        ? {
            ...prev,
            user: { ...prev.user, profile_completed: true },
            profile: saved,
          }
        : prev
    );
    return saved;
  };

  const handleSignOut = async () => {
    setErrorMsg(null);
    sessionStorage.removeItem('saptha_login_mode');
    await signOutFirebase();
    setAuthMe(null);
  };

  if (initializing) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-[#F8F9FC] gap-3">
        <Loader2 className="h-7 w-7 animate-spin text-[#0B2252]" />
        <p className="text-sm text-slate-500">
          {slowServer ? 'Waking up Saptha AI server (~30–60s)...' : 'Loading Saptha AI...'}
        </p>
      </div>
    );
  }

  if (!firebaseUser || !authMe) {
    return (
      <LoginScreen
        loadingMode={loadingMode}
        slowServer={slowServer}
        errorMessage={errorMsg}
        onLogin={handleLogin}
      />
    );
  }

  if (authMe.user.role === 'admin') {
    return (
      <AdminDashboard
        adminEmail={authMe.user.email}
        catalog={authMe.catalog}
        onSignOut={handleSignOut}
      />
    );
  }

  if (!authMe.user.profile_completed || !authMe.profile) {
    return (
      <ProfileSetupScreen
        email={authMe.user.email}
        initialDisplayName={firebaseUser.displayName || ''}
        catalog={authMe.catalog}
        slowServer={slowServer}
        onSave={handleProfileSave}
        onSignOut={handleSignOut}
      />
    );
  }

  return <StudentHome profile={authMe.profile} onSignOut={handleSignOut} />;
}

export default App;
