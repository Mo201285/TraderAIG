import { lazy, Suspense, useEffect, useState } from "react";
import AppShell from "./components/AppShell";
import LandingPage from "./components/pages/LandingPage";
import { getApiBaseUrl, getSession, probeBackend, restoreSession, setSession } from "./lib/api";
import { LoadingState } from "./design";
import type { Language, User, UserMode } from "./types";

const LoginPage = lazy(() => import("./components/LoginPage"));
const OnboardingPage = lazy(() => import("./components/pages/OnboardingPage"));

type Screen = "landing" | "login" | "onboarding" | "shell";

const API_BASE = getApiBaseUrl();

/** The dashboard's view of a server-issued session. */
function userFromSession(email: string, plan: string, userId: string): User {
  return {
    id: userId,
    name: email,
    nameAr: email,
    email,
    plan:
      plan === "institutional" || plan === "pro" || plan === "free"
        ? plan
        : "free",
    mode: "paper",
  };
}

export default function App() {
  const [screen, setScreen] = useState<Screen>("landing");
  const [lang, setLang] = useState<Language>("ar");
  const [user, setUser] = useState<User | null>(null);
  const [probed, setProbed] = useState(false);
  const [restoring, setRestoring] = useState(true);

  useEffect(() => {
    let mounted = true;
    probeBackend().then((ok) => {
      if (!mounted) return;
      setProbed(true);
      if (ok) console.info("Live backend detected — data loads from operations.api.");
    });
    return () => {
      mounted = false;
    };
  }, []);

  /**
   * A reload must not throw away a session the server still honours, and must
   * not believe one it does not. `restoreSession` asks `/auth/session` with the
   * stored token: a verified answer restores straight to the shell (onboarding
   * already happened), a refusal drops the token, and an unreachable API shows
   * the front door without pretending anyone is signed in.
   */
  useEffect(() => {
    let mounted = true;
    restoreSession()
      .then((session) => {
        if (!mounted) return;
        if (session) {
          setUser(
            userFromSession(session.email, session.plan, session.user_id),
          );
          setScreen("shell");
        }
      })
      .finally(() => {
        if (mounted) setRestoring(false);
      });
    return () => {
      mounted = false;
    };
  }, []);

  const toggleLang = () => setLang((l) => (l === "en" ? "ar" : "en"));

  if (restoring) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "var(--background)",
          fontFamily: "var(--font-mono)",
          fontSize: "0.8rem",
          color: "var(--muted-foreground)",
        }}
      >
        {lang === "ar" ? "جارٍ استعادة الجلسة…" : "Restoring session…"}
      </div>
    );
  }

  const handleLogin = (u: User) => {
    setUser(u);
    setScreen("onboarding");
  };

  const handleLaunch = (mode: UserMode) => {
    if (user) setUser({ ...user, mode });
    setScreen("shell");
  };

  switch (screen) {
    case "landing":
      return (
        <LandingPage
          lang={lang}
          onOpenApp={() => setScreen("login")}
          onRequestAccess={() => setScreen("login")}
          onLangToggle={toggleLang}
        />
      );
    case "login":
      return (
        <Suspense
          fallback={<LoadingState
            label={lang === "ar" ? "جارٍ تحميل تسجيل الدخول…" : "Loading sign in…"}
            lang={lang}
          />}
        >
          <LoginPage lang={lang} onLangToggle={toggleLang} onLogin={handleLogin} />
        </Suspense>
      );
    case "onboarding":
      return (
        <Suspense
          fallback={<LoadingState
            label={lang === "ar" ? "جارٍ تحميل التهيئة…" : "Loading onboarding…"}
            lang={lang}
          />}
        >
          <OnboardingPage
            lang={lang}
            user={user}
            onLaunch={handleLaunch}
            onBack={() => setScreen("login")}
          />
        </Suspense>
      );
    default:
      if (!probed) {
        return (
          <div
            style={{
              minHeight: "100vh",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              background: "var(--background)",
              fontFamily: "var(--font-mono)",
              fontSize: "0.8rem",
              color: "var(--muted-foreground)",
            }}
          >
            {lang === "ar" ? "جارٍ الاتصال بالخادم…" : "Connecting…"}
          </div>
        );
      }
      return (
        <AppShell
          user={user!}
          lang={lang}
          onLangToggle={toggleLang}
        onLogout={() => {
          // Revoke server-side first, then drop the local copy. Both: leaving
          // the token valid on the server would mean "logged out" only in the
          // browser, and dropping only the server's copy would leave a bearer
          // credential sitting in storage. Best-effort on the network call —
          // a failed revoke is still bounded by the session's expiry, and the
          // local copy goes regardless.
          const held = getSession();
          if (held?.token) {
            void fetch(`${API_BASE}/auth/logout`, {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                Authorization: `Bearer ${held.token}`,
              },
              signal: AbortSignal.timeout(10000),
            }).catch(() => undefined);
          }
          setSession(null);
          setUser(null);
          // Firebase keeps its own persistent auth. Sign out of it as well so the
          // next sign-in cannot silently reuse the account that just left.
          void import("./lib/firebase").then(({ signOutFirebase }) =>
            signOutFirebase(),
          );
          setScreen("landing");
        }}
        />
      );
  }
}
