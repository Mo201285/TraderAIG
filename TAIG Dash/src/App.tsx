import { lazy, Suspense, useEffect, useState } from "react";
import AppShell from "./components/AppShell";
import LandingPage from "./components/pages/LandingPage";
import { exchangeCognitoIdToken, getApiBaseUrl, getSession, probeBackend, restoreSession, setSession } from "./lib/api";
import { LoadingState } from "./design";
import type { Language, User, UserMode } from "./types";

const LoginPage = lazy(() => import("./components/LoginPage"));
const OnboardingPage = lazy(() => import("./components/pages/OnboardingPage"));
const OperatorPanelsPage = lazy(
  () => import("./components/pages/OperatorPanelsPage"),
);
const MyAccountsMonitoringPage = lazy(
  () => import("./components/pages/MyAccountsMonitoringPage"),
);
const ReportsPage = lazy(() =>
  import("./components/pages/SitePhases345Pages").then((m) => ({
    default: m.ReportsPage,
  })),
);
const ChartHonestyPage = lazy(() =>
  import("./components/pages/SitePhases345Pages").then((m) => ({
    default: m.ChartHonestyPage,
  })),
);
const LaunchStatusPage = lazy(() =>
  import("./components/pages/SitePhases345Pages").then((m) => ({
    default: m.LaunchStatusPage,
  })),
);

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
  const [loginInitialMode, setLoginInitialMode] = useState<"signin" | "signup">("signin");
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

  /**
   * If Cognito already holds a signed-in user when the app starts (a previous
   * sign-in persisted across a reload) and there is no TraderAIG session yet,
   * exchange their ID token for one here, on any screen. Google sign-in itself
   * uses a redirect, so no redirect result needs picking up: the returning
   * redirect lands on the landing page, and `waitForCognitoUser` resolves the
   * persisted session there. A failure leaves the user on the front door; the
   * login page will surface the error if they sign in again there.
   */
  useEffect(() => {
    let mounted = true;
    (async () => {
      if (getSession()) return;
      const { waitForCognitoUser, currentIdToken } =
        await import("./lib/cognito");
      let cognitoUser: Awaited<ReturnType<typeof waitForCognitoUser>> = null;
      try {
        cognitoUser = await waitForCognitoUser();
      } catch {
        return;
      }
      if (!cognitoUser || !mounted || getSession()) return;
      try {
        const idToken = await currentIdToken();
        const session = await exchangeCognitoIdToken(idToken);
        if (!mounted) return;
        setUser(userFromSession(session.email, session.plan, session.user_id));
        setScreen("onboarding");
      } catch {
        // Silent: the front door stays open and the login page reports the
        // problem if the user signs in again there.
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  const toggleLang = () => setLang((l) => (l === "en" ? "ar" : "en"));

  // Phase-1 operator panels: unlisted path, not in public navigation. The
  // page itself grants nothing -- the API verifies the Cognito operator
  // claim server-side per request and 404s everyone else, and the page
  // renders that 404 as plain not-found.
  // Site phase 2 «حساباتي والمراقبة»: owner-only monitoring accounts.
  // The page grants nothing -- the API verifies the Cognito token and
  // owner scope server-side per request and 404s everyone else.
  if (window.location.pathname.replace(/\/$/, "") === "/my-accounts") {
    return (
      <Suspense
        fallback={<LoadingState label={lang === "ar" ? "جارٍ التحميل…" : "Loading…"} lang={lang} />}
      >
        <MyAccountsMonitoringPage />
      </Suspense>
    );
  }

  // Site phases 3-5: reports / chart honesty / launch status. Pages
  // grant nothing -- audience and payloads are resolved server-side,
  // and there are no prices, activation, clearance or consent here.
  const phasePath = window.location.pathname.replace(/\/$/, "");
  if (phasePath === "/reports" || phasePath === "/chart-honesty"
      || phasePath === "/launch-status") {
    const Page = phasePath === "/reports" ? ReportsPage
      : phasePath === "/chart-honesty" ? ChartHonestyPage
      : LaunchStatusPage;
    return (
      <Suspense
        fallback={<LoadingState label={lang === "ar" ? "جارٍ التحميل…" : "Loading…"} lang={lang} />}
      >
        <Page />
      </Suspense>
    );
  }

  if (window.location.pathname.replace(/\/$/, "") === "/operator") {
    return (
      <Suspense
        fallback={<LoadingState label={lang === "ar" ? "جارٍ التحميل…" : "Loading…"} lang={lang} />}
      >
        <OperatorPanelsPage lang={lang} />
      </Suspense>
    );
  }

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
          onOpenApp={() => { setLoginInitialMode("signin"); setScreen("login"); }}
          onRequestAccess={() => { setLoginInitialMode("signup"); setScreen("login"); }}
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
          <LoginPage lang={lang} onLangToggle={toggleLang} onLogin={handleLogin} initialMode={loginInitialMode} />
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
          // Cognito keeps its own persistent auth. Sign out of it as well so the
          // next sign-in cannot silently reuse the account that just left.
          void import("./lib/cognito").then(({ signOutCognito }) =>
            signOutCognito(),
          );
          setScreen("landing");
        }}
        />
      );
  }
}
