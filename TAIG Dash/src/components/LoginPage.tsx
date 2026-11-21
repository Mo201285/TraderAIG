import { useState, useEffect } from "react";
import type { User as FirebaseUser } from "firebase/auth";
import { translations, type T } from "../i18n/translations";
import { getApiBaseUrl, setSession, getSession } from "../lib/api";
import {
  currentIdToken,
  firebaseConfigured,
  firebaseErrorMessage,
  missingFirebaseConfig,
  registerWithEmail,
  reloadUser,
  requestPasswordReset,
  sendVerification,
  signInWithEmail,
  popUpSignInWithGoogle,
  redirectSignInWithGoogle,
  consumeGoogleRedirect,
} from "../lib/firebase";
import type { Language, User } from "../types";

interface Props {
  onLogin: (user: User) => void;
  lang: Language;
  onLangToggle: () => void;
}

const API_BASE = getApiBaseUrl();

/** What the backend says about itself. Absent fields are never guessed. */
interface DeploymentIdentity {
  reachable: boolean;
  tenancyModel: string;
  authenticated: boolean | null;
  principalId: string | null;
  principalEmail: string | null;
  principalSource: string;
  plan: string | null;
  enforcementActive: boolean | null;
  entitlements: string[];
}

const UNREACHABLE: DeploymentIdentity = {
  reachable: false,
  tenancyModel: "unknown",
  authenticated: null,
  principalId: null,
  principalEmail: null,
  principalSource: "unknown",
  plan: null,
  enforcementActive: null,
  entitlements: [],
};

/** The open, non-secret policy `/auth/firebase/policy` reports. */
interface FirebasePolicy {
  configured: boolean;
  project_id: string | null;
  email_must_be_verified: boolean;
  link_by_email: boolean;
  verifier_available: boolean;
}

interface AuthResponse {
  token: string;
  user_id: string;
  email: string;
  plan: string;
  session: { user_id: string; expires_at: number };
  firebase?: { created?: boolean; linked_by_email?: boolean };
}

function isAuthResponse(value: unknown): value is AuthResponse {
  if (typeof value !== "object" || value === null) return false;
  const response = value as Record<string, unknown>;
  if (typeof response.session !== "object" || response.session === null) {
    return false;
  }
  const session = response.session as Record<string, unknown>;
  return (
    typeof response.token === "string" &&
    Boolean(response.token.trim()) &&
    typeof response.user_id === "string" &&
    Boolean(response.user_id.trim()) &&
    typeof response.email === "string" &&
    Boolean(response.email.trim()) &&
    typeof response.plan === "string" &&
    session.user_id === response.user_id &&
    typeof session.expires_at === "number" &&
    Number.isFinite(session.expires_at) &&
    session.expires_at > Date.now() / 1000
  );
}

async function readAuthResponse(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new Error("invalid-auth-response");
  }
}

type AuthMode = "signin" | "signup";
type Method = "firebase" | "local";

/**
 * The front door: a Firebase sign-in/registration form and the deployment's own
 * password login, both exchanging for a session the SERVER issued.
 *
 * The credential box used to be absent on purpose, when no session layer existed
 * and a form would have authenticated nothing. That premise is gone. What is
 * still true -- and is the reason this screen shows the API's own policy -- is
 * that the browser never decides identity: Firebase signs a person in, the API
 * verifies the ID token and issues the session, and every identity, plan and
 * entitlement displayed after signing in is read back from the API.
 */
export default function LoginPage({ onLogin, lang, onLangToggle }: Props) {
  const t: T = translations[lang];
  const isRtl = lang === "ar";

  const [ident, setIdent] = useState<DeploymentIdentity | null>(null);
  const [loading, setLoading] = useState(true);
  const [apiConnectionIssue, setApiConnectionIssue] = useState<string | null>(null);
  const [method, setMethod] = useState<Method>(
    firebaseConfigured ? "firebase" : "local",
  );
  const [mode, setMode] = useState<AuthMode>("signin");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const [fbEmail, setFbEmail] = useState("");
  const [fbPassword, setFbPassword] = useState("");
  const [fbName, setFbName] = useState("");
  const [fbBusy, setFbBusy] = useState(false);
  const [fbError, setFbError] = useState<string | null>(null);
  const [fbNotice, setFbNotice] = useState<string | null>(null);
  const [recoverDeploymentPassword, setRecoverDeploymentPassword] = useState(false);
  const [newDeploymentPassword, setNewDeploymentPassword] = useState("");
  const [confirmDeploymentPassword, setConfirmDeploymentPassword] = useState("");
  const [verificationSent, setVerificationSent] = useState(false);
  const [pendingUser, setPendingUser] = useState<FirebaseUser | null>(null);
  const [policy, setPolicy] = useState<FirebasePolicy | null>(null);

  const handlePasswordReset = async () => {
    const email = fbEmail.trim();
    if (!email) {
      setFbError(isRtl ? "أدخل بريدك أولًا." : "Enter your email address first.");
      return;
    }
    setFbBusy(true);
    setFbError(null);
    try {
      await requestPasswordReset(email);
      setFbNotice(
        isRtl
          ? "إذا كان البريد مسجلًا، أُرسل رابط إعادة تعيين كلمة المرور. راجع صندوق الوارد والرسائل المزعجة."
          : "If the account exists, a password-reset link has been sent. Check your inbox and spam folder.",
      );
    } catch (err) {
      setFbError(firebaseErrorMessage(err, isRtl));
    } finally {
      setFbBusy(false);
    }
  };

  const recoverDeploymentPasswordWithToken = async (
    idToken: string,
  ): Promise<void> => {
    const res = await fetch(`${API_BASE}/auth/password/recover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id_token: idToken,
        password: newDeploymentPassword,
      }),
      signal: AbortSignal.timeout(20000),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({} as Record<string, unknown>));
      const detail = String(body?.detail ?? `HTTP ${res.status}`);
      if (detail === "owner_email_mismatch") {
        throw new Error("deployment-recovery-not-owner");
      }
      if (detail === "fresh_verified_firebase_auth_required") {
        throw new Error("deployment-recovery-reauthenticate");
      }
      if (detail === "email_not_verified") {
        throw new Error("email-not-verified");
      }
      throw new Error(detail);
    }
    setNewDeploymentPassword("");
    setConfirmDeploymentPassword("");
    setRecoverDeploymentPassword(false);
    setFbNotice(
      isRtl
        ? "تم ضبط كلمة مرور النشر. اختر تبويب كلمة مرور النشر وسجّل الدخول بها."
        : "Deployment password updated. Select Deployment password and sign in with it.",
    );
  };

  const validateDeploymentPasswordRecovery = (): void => {
    if (newDeploymentPassword.length < 12) {
      throw new Error("deployment-password-too-short");
    }
    if (newDeploymentPassword !== confirmDeploymentPassword) {
      throw new Error("deployment-password-mismatch");
    }
  };

  const firebaseFormError = (error: unknown): string => {
    const code = error instanceof Error ? error.message : "";
    if (code === "email-not-verified") {
      return isRtl
        ? "تحقّق من بريد Firebase أولًا ثم أعد المحاولة."
        : "Verify your Firebase email first, then retry.";
    }
    if (code === "deployment-password-too-short") {
      return isRtl
        ? "اجعل كلمة مرور النشر 12 حرفًا على الأقل."
        : "Deployment passwords must be at least 12 characters.";
    }
    if (code === "deployment-password-mismatch") {
      return isRtl
        ? "كلمتا مرور النشر غير متطابقتين."
        : "The deployment passwords do not match.";
    }
    if (code === "deployment-recovery-not-owner") {
      return isRtl
        ? "هذا حساب Firebase لا يطابق بريد المالك المهيّأ."
        : "This Firebase account does not match the configured owner email.";
    }
    if (code === "deployment-recovery-reauthenticate") {
      return isRtl
        ? "سجّل الدخول إلى Firebase من جديد ثم أعد المحاولة."
        : "Sign in to Firebase again, then retry the recovery.";
    }
    return firebaseErrorMessage(error, isRtl);
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        // `/system/health` only: it is an open path, so it can be read before
        // anyone has a session. Entitlements and plan are read AFTER signing
        // in, with the token, instead of from an endpoint that is gated now.
        const healthRes = await fetch(`${API_BASE}/system/health`, {
          signal: AbortSignal.timeout(45000),
        });
        if (cancelled) return;
        if (!healthRes.ok) {
          setApiConnectionIssue(`HTTP ${healthRes.status}`);
          setIdent((prev) => (prev?.reachable ? prev : UNREACHABLE));
          return;
        }
        setApiConnectionIssue(null);
        const health = await healthRes.json();
        const tenancy = health.tenancy ?? {};
        const authPolicy = health.auth ?? {};
        setIdent({
          reachable: true,
          tenancyModel: tenancy.model ?? "unknown",
          authenticated:
            typeof tenancy.authenticated === "boolean"
              ? tenancy.authenticated
              : null,
          principalId: tenancy.acting_principal ?? null,
          principalEmail: tenancy.acting_principal_email ?? null,
          principalSource: tenancy.principal_source ?? "unknown",
          plan: null,
          enforcementActive:
            typeof authPolicy.enforcement_enabled === "boolean"
              ? authPolicy.enforcement_enabled
              : null,
          entitlements: [],
        });
      } catch {
        // `/auth/firebase/policy` may already have proved the API reachable;
        // `/system/health` is slow on this host and a timeout here must not
        // disable a form whose endpoint is answering.
        if (!cancelled) {
          setApiConnectionIssue("network or CORS error");
          setIdent((prev) => (prev?.reachable ? prev : UNREACHABLE));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/auth/firebase/policy`, {
          signal: AbortSignal.timeout(20000),
        });
        if (!res.ok || cancelled) return;
        const body = await res.json();
        if (!cancelled) {
          setPolicy(body as FirebasePolicy);
          // The policy route is open and fast; its answer also proves the API is
          // reachable even when the much heavier `/system/health` is still busy.
          setIdent((prev) => ({ ...(prev ?? UNREACHABLE), reachable: true }));
          setLoading(false);
        }
      } catch {
        // The policy is advisory; the exchange itself remains fail-closed.
        if (!cancelled) {
          setIdent((prev) => (prev?.reachable ? prev : UNREACHABLE));
          setLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    if (!firebaseConfigured) return;
    (async () => {
      try {
        const user = await consumeGoogleRedirect();
        if (!user || cancelled) return;
        setPendingUser(user);
        await exchangeIdToken(await currentIdToken(user));
      } catch (err) {
        if (!cancelled) setFbError(firebaseErrorMessage(err, isRtl));
      } finally {
        if (!cancelled) setFbBusy(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  /**
   * Store the server's session and read the account back with it.
   *
   * The identity handed to the app comes from the server's response, never from
   * an email that was typed here or decoded in the browser.
   */
  const finishLogin = async (
    response: unknown,
  ): Promise<void> => {
    if (!isAuthResponse(response)) {
      throw new Error("invalid-auth-response");
    }

    const data = response;
    const signedInEmail = data.email;
    setSession({
      token: data.token,
      expires_at: data.session.expires_at,
      user_id: data.user_id,
      email: signedInEmail,
      plan: data.plan,
    });

    let plan: string | null = data.plan;
    let entitlements: string[] = [];
    try {
      const entRes = await fetch(`${API_BASE}/entitlements/status`, {
        headers: { Authorization: `Bearer ${data.token}` },
        signal: AbortSignal.timeout(20000),
      });
      if (entRes.ok) {
        const ent = await entRes.json();
        plan = ent.plan ?? plan;
        entitlements = Object.entries(ent.entitlements ?? {})
          .filter(([, ok]) => ok === true)
          .map(([name]) => name);
      }
    } catch {
      // Entitlements are a display detail; the login itself already succeeded.
    }

    setIdent((prev) => ({
      ...(prev ?? UNREACHABLE),
      authenticated: true,
      principalId: data.user_id,
      principalEmail: signedInEmail,
      plan,
      entitlements,
    }));

    onLogin({
      id: data.user_id,
      name: signedInEmail,
      nameAr: signedInEmail,
      email: signedInEmail,
      plan:
        plan === "institutional" || plan === "pro" || plan === "free"
          ? plan
          : "free",
      mode: "paper",
    });
  };

  /** Exchange a Firebase ID token at the API. Verification happens there. */
  const exchangeIdToken = async (
    idToken: string,
  ): Promise<void> => {
    const res = await fetch(`${API_BASE}/auth/firebase`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id_token: idToken }),
      signal: AbortSignal.timeout(20000),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({} as Record<string, unknown>));
      const detail = String(body?.detail ?? `HTTP ${res.status}`);
      if (detail === "email_not_verified") {
        throw new Error("email-not-verified");
      }
      if (detail === "firebase_not_configured") {
        throw new Error(
          isRtl
            ? "الخادم لم يُضبط بعد لمشروع Firebase (FIREBASE_PROJECT_ID)."
            : "The API is not configured for a Firebase project yet (FIREBASE_PROJECT_ID).",
        );
      }
      throw new Error(detail);
    }
    await finishLogin(await readAuthResponse(res));
  };

  const handleFirebaseSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (fbBusy || !ident?.reachable) return;
    setFbBusy(true);
    setFbError(null);
    setFbNotice(null);
    setVerificationSent(false);
    try {
      if (!firebaseConfigured) {
        throw new Error("firebase-not-configured");
      }
      if (mode === "signup") {
        const credential = await registerWithEmail(
          fbEmail,
          fbPassword,
          fbName,
        );
        setPendingUser(credential.user);
        const mustVerify = policy?.email_must_be_verified !== false;
        if (mustVerify && !credential.user.emailVerified) {
          // Registered, not signed in. Sending the verification mail is the
          // honest next step; exchanging an unverified identity would make the
          // API's verification requirement a decoration.
          try {
            await sendVerification(credential.user);
            setVerificationSent(true);
            setFbNotice(
              isRtl
                ? "أُنشئ الحساب. أرسلنا رابط التحقّق إلى بريدك — افتحه ثم تابع."
                : "Account created. We sent a verification link to your email — open it, then continue.",
            );
          } catch (err) {
            setFbError(firebaseErrorMessage(err, isRtl));
          }
          return;
        }
        await exchangeIdToken(await currentIdToken(credential.user));
        return;
      }

      if (recoverDeploymentPassword) {
        validateDeploymentPasswordRecovery();
      }
      const credential = await signInWithEmail(fbEmail, fbPassword);
      setPendingUser(credential.user);
      if (recoverDeploymentPassword) {
        await recoverDeploymentPasswordWithToken(
          await currentIdToken(credential.user),
        );
        return;
      }
      await exchangeIdToken(await currentIdToken(credential.user));
    } catch (err) {
      if (err instanceof Error && err.message === "email-not-verified") {
        setVerificationSent(true);
        setFbError(
          isRtl
            ? "بريدك لم يُتحقّق منه بعد. افتح رابط Firebase ثم اضغط «تابعتُ التحقّق»."
            : "Your email is not verified yet. Open the Firebase link, then press “I have verified”.",
        );
      } else {
        setFbError(firebaseFormError(err));
      }
    } finally {
      setFbBusy(false);
    }
  };

  const handleGoogle = async () => {
    if (fbBusy || !ident?.reachable) return;
    setFbBusy(true);
    setFbError(null);
    setFbNotice(null);
    try {
      if (!firebaseConfigured) throw new Error("firebase-not-configured");
      if (recoverDeploymentPassword) {
        validateDeploymentPasswordRecovery();
        const user = await popUpSignInWithGoogle();
        await recoverDeploymentPasswordWithToken(await currentIdToken(user));
      } else {
        await redirectSignInWithGoogle();
      }
    } catch (err) {
      setFbError(firebaseFormError(err));
    } finally {
      setFbBusy(false);
    }
  };

  const handleContinueAfterVerification = async () => {
    if (!pendingUser || fbBusy) return;
    setFbBusy(true);
    setFbError(null);
    try {
      const refreshed = await reloadUser(pendingUser);
      if (!refreshed.emailVerified && policy?.email_must_be_verified !== false) {
        setFbError(
          isRtl
            ? "لم يتم التحقّق من البريد بعد. افتح الرابط الذي أرسله Firebase ثم أعد المحاولة."
            : "That email is still unverified. Open the link Firebase sent, then try again.",
        );
        return;
      }
      await exchangeIdToken(await currentIdToken(refreshed));
    } catch (err) {
      if (err instanceof Error && err.message === "email-not-verified") {
        setFbError(
          isRtl
            ? "لم يتم التحقّق من البريد بعد."
            : "That email is still unverified.",
        );
      } else {
        setFbError(firebaseErrorMessage(err, isRtl));
      }
    } finally {
      setFbBusy(false);
    }
  };

  const handleResendVerification = async () => {
    if (!pendingUser || fbBusy) return;
    setFbBusy(true);
    setFbError(null);
    try {
      await sendVerification(pendingUser);
      setVerificationSent(true);
      setFbNotice(
        isRtl
          ? "أُعيد إرسال رابط التحقّق. تحقّق من بريدك (ومجلّد الرسائل غير المرغوبة)."
          : "Verification email resent. Check your inbox (and spam folder).",
      );
    } catch (err) {
      setFbError(firebaseErrorMessage(err, isRtl));
    } finally {
      setFbBusy(false);
    }
  };

  /**
   * Exchange deployment credentials for the server's session. Kept as a
   * separate path because the operator's pre-Firebase account must still be
   * able to sign in; it is not a fallback for a Firebase failure.
   */
  const handleSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    if (signingIn || !ident?.reachable) return;
    setSigningIn(true);
    setAuthError(null);
    try {
      const res = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
        signal: AbortSignal.timeout(20000),
      });
      if (!res.ok) {
        // The server refuses an unknown email and a wrong password identically,
        // and so does this message: saying which one was wrong would turn this
        // box into the enumeration oracle the API was written to avoid.
        const body = await res.json().catch(() => ({}));
        setAuthError(
          res.status === 401
            ? isRtl
              ? "بيانات الدخول غير صحيحة."
              : "Those credentials were not accepted."
            : String(body?.detail ?? `HTTP ${res.status}`),
        );
        return;
      }
      await finishLogin(await readAuthResponse(res));
    } catch (err) {
      const invalidResponse =
        err instanceof Error && err.message === "invalid-auth-response";
      setAuthError(
        invalidResponse
          ? isRtl
            ? "أعاد الخادم استجابة دخول غير مكتملة أو غير صالحة؛ لم تُنشأ جلسة."
            : "The server returned an incomplete or invalid sign-in response; no session was created."
          : isRtl
            ? `تعذّر الاتصال بـAPI على ${API_BASE}. تحقّق من عنوان VITE_API_URL وCORS واتصال الشبكة وحالة الخدمة.`
            : `Cannot contact the API at ${API_BASE}. Check VITE_API_URL, CORS, network connectivity, and service status.`,
      );
    } finally {
      setSigningIn(false);
    }
  };

  const Row = ({ label, value }: { label: string; value: string }) => (
    <div
      style={{
        display: "flex",
        justifyContent: "space-between",
        gap: "1rem",
        padding: "7px 0",
        borderBottom: "1px solid var(--border)",
        fontSize: "0.8rem",
      }}
    >
      <span
        style={{
          color: "var(--muted-foreground)",
          fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
          flexShrink: 0,
        }}
      >
        {label}
      </span>
      <span
        style={{
          color: "var(--foreground)",
          fontFamily: "var(--font-mono)",
          textAlign: "right",
          wordBreak: "break-all",
        }}
      >
        {value}
      </span>
    </div>
  );

  const labelStyle = {
    display: "block",
    fontSize: "0.72rem",
    color: "var(--muted-foreground)",
    fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-mono)",
    letterSpacing: "0.05em",
    textTransform: "uppercase" as const,
    marginBottom: 6,
  };

  const inputStyle = (invalid: boolean) => ({
    width: "100%",
    padding: "10px 12px",
    marginBottom: "1rem",
    background: "var(--background)",
    border: `1px solid ${invalid ? "rgba(239,68,68,0.45)" : "var(--border)"}`,
    borderRadius: 6,
    color: "var(--foreground)",
    fontFamily: "var(--font-mono)",
    fontSize: "0.85rem",
    boxSizing: "border-box" as const,
  });

  const tabStyle = (active: boolean) => ({
    flex: 1,
    padding: "8px 6px",
    borderRadius: 6,
    border: `1px solid ${active ? "var(--primary)" : "var(--border)"}`,
    background: active ? "rgba(245,158,11,0.12)" : "transparent",
    color: active ? "var(--primary)" : "var(--muted-foreground)",
    fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
    fontSize: "0.8rem",
    fontWeight: active ? 600 : 400,
    cursor: "pointer",
    transition: "all 0.15s",
  });

  const primaryButton = (busy: boolean) => ({
    width: "100%",
    padding: "11px 0",
    marginTop: "0.25rem",
    background:
      loading || busy || !ident?.reachable
        ? "rgba(245,158,11,0.4)"
        : "var(--primary)",
    color: "var(--primary-foreground)",
    border: "none",
    borderRadius: 6,
    fontSize: "0.9rem",
    fontWeight: 600,
    fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-display)",
    cursor:
      loading || busy || !ident?.reachable ? "not-allowed" : "pointer",
    transition: "all 0.15s",
  });

  const noticeBox = (kind: "error" | "info", text: string) => (
    <div
      style={{
        padding: "8px 12px",
        marginBottom: "1rem",
        borderRadius: 6,
        background:
          kind === "error" ? "rgba(239,68,68,0.08)" : "rgba(34,197,94,0.07)",
        border: `1px solid ${
          kind === "error" ? "rgba(239,68,68,0.25)" : "rgba(34,197,94,0.22)"
        }`,
        color: kind === "error" ? "#f87171" : "#4ade80",
        fontSize: "0.78rem",
        lineHeight: 1.5,
        fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
      }}
    >
      {text}
    </div>
  );

  const unauthenticated = Boolean(ident && !ident.authenticated);
  const firebaseBlockedByBackend = Boolean(policy && !policy.configured);

  return (
    <div
      className="login-page"
      dir={t.dir}
      lang={lang}
      style={{
        minHeight: "100%",
        display: "flex",
        backgroundColor: "var(--background)",
        position: "relative",
        overflowY: "auto",
      }}
    >
      <div
        style={{
          position: "absolute",
          top: "-20%",
          left: isRtl ? "auto" : "-10%",
          right: isRtl ? "-10%" : "auto",
          width: "60vw",
          height: "60vw",
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(245,158,11,0.04) 0%, transparent 70%)",
          pointerEvents: "none",
        }}
      />

      <div
        style={{
          position: "relative",
          flex: 1,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          padding: "2rem",
        }}
      >
        <div
          style={{
            position: "absolute",
            top: "1.5rem",
            right: isRtl ? "auto" : "1.5rem",
            left: isRtl ? "1.5rem" : "auto",
          }}
        >
          <button
            onClick={onLangToggle}
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              padding: "6px 14px",
              border: "1px solid var(--border)",
              borderRadius: 20,
              background: "var(--card)",
              color: "var(--muted-foreground)",
              fontSize: "0.8rem",
              cursor: "pointer",
              fontFamily: "var(--font-mono)",
              letterSpacing: "0.04em",
            }}
          >
            <span style={{ fontSize: "0.9rem" }}>🌐</span>
            {lang === "en" ? "العربية" : "English"}
          </button>
        </div>

        <div
          style={{
            width: "100%",
            maxWidth: 560,
            background: "var(--card)",
            border: "1px solid var(--border)",
            borderRadius: 12,
            padding: "2.25rem",
          }}
        >
          <div className="flex items-center gap-3 mb-8">
            <div
              style={{
                width: 34,
                height: 34,
                background: "var(--primary)",
                borderRadius: 6,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <svg width="18" height="18" viewBox="0 0 20 20" fill="none">
                <path
                  d="M3 14L7 8L11 11L15 5L17 7"
                  stroke="#0a0d14"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <circle cx="17" cy="7" r="1.5" fill="#0a0d14" />
              </svg>
            </div>
            <div>
              <div
                style={{
                  fontFamily: "var(--font-display)",
                  fontWeight: 700,
                  fontSize: "1.05rem",
                  color: "var(--foreground)",
                }}
              >
                {t.brand}
              </div>
              <div
                style={{
                  fontSize: "0.62rem",
                  color: "var(--muted-foreground)",
                  fontFamily: "var(--font-mono)",
                  letterSpacing: "0.08em",
                  textTransform: "uppercase",
                }}
              >
                {t.tagline}
              </div>
            </div>
          </div>

          <h1
            style={{
              fontFamily: isRtl
                ? "var(--font-arabic)"
                : "var(--font-display)",
              fontSize: "1.3rem",
              fontWeight: 600,
              color: "var(--foreground)",
              marginBottom: "0.5rem",
            }}
          >
            {method === "firebase"
              ? recoverDeploymentPassword
                ? isRtl
                  ? "استعادة كلمة مرور النشر"
                  : "Recover deployment password"
                : mode === "signup"
                ? isRtl
                  ? "أنشئ حسابك"
                  : "Create your account"
                : isRtl
                  ? "تسجيل الدخول"
                  : "Sign in"
              : isRtl
                ? "هوية النشر"
                : "Deployment identity"}
          </h1>
          <p
            style={{
              fontSize: "0.85rem",
              lineHeight: 1.6,
              color: "var(--muted-foreground)",
              marginBottom: "1.5rem",
              fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
            }}
          >
            {method === "firebase"
              ? recoverDeploymentPassword
                ? isRtl
                  ? "تحقّق من حساب المالك عبر Firebase واضبط كلمة مرور نشر جديدة. يلزم بريد موثّق وتسجيل دخول حديث."
                  : "Verify the owner account with Firebase and set a new deployment password. A verified email and recent sign-in are required."
                : isRtl
                ? "Firebase يتحقّق من هويتك، والخادم يتحقّق من الرمز ويُصدر جلسة. التسجيل لا يمنح أي صلاحية تداول — الحساب يبدأ مجانًا وغير مُفعّل."
                : "Firebase authenticates you; the API verifies the token and issues the session. Registration grants no trading authority — the account starts free and pending."
              : isRtl
                ? "القراءة والكتابة مُحكمة: من يصل إلى المنفذ بدون جلسة يُرفض، بما في ذلك لوحة التحكّم هذه. سجّل الدخول للحصول على جلسة يصدرها الخادم. ما يلي مُقروء من الـAPI مباشرة، ولا يُختلق أي رقم."
                : "Reads and writes are gated: anyone reaching the port without a session is refused — including this dashboard. Sign in for a session the server issues. Everything below is read live from the API, and no figure on it is invented."}
          </p>

          {/* The gate, stated rather than implied away. */}
          <div
            style={{
              padding: "10px 14px",
              borderRadius: 6,
              background: unauthenticated
                ? "rgba(239,68,68,0.08)"
                : "rgba(34,197,94,0.07)",
              border: `1px solid ${
                unauthenticated
                  ? "rgba(239,68,68,0.25)"
                  : "rgba(34,197,94,0.22)"
              }`,
              marginBottom: "1.25rem",
              fontSize: "0.8rem",
              lineHeight: 1.55,
              color: unauthenticated ? "#f87171" : "#4ade80",
              fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
            }}
          >
            {loading
              ? isRtl
                ? "جارٍ القراءة من الـAPI…"
                : "Reading the API…"
              : !ident?.reachable
                ? isRtl
                  ? `تعذّر الاتصال بـAPI على ${API_BASE} (${apiConnectionIssue ?? "خطأ شبكة أو CORS"}). تحقّق من VITE_API_URL وCORS وحالة الخدمة. لن يُختلق أي معرّف.`
                  : `Cannot contact the API at ${API_BASE} (${apiConnectionIssue ?? "network or CORS error"}). Check VITE_API_URL, CORS, and service status. No identity is invented.`
                : ident.enforcementActive === null
                  ? ident.authenticated
                    ? isRtl
                      ? "مُصادَق: قُبلت الجلسة، لكن تعذّر التحقق من سياسة فرض المصادقة."
                      : "AUTHENTICATED — the session was accepted, but enforcement status is unknown."
                    : isRtl
                      ? "الـAPI يستجيب، لكن تقرير صحة النشر لم يؤكد حالة المصادقة أو فرض الجلسات."
                      : "The API responds, but deployment health has not confirmed caller authentication or session enforcement."
                  : ident.enforcementActive
                  ? ident.authenticated
                    ? isRtl
                      ? "مُصادَق: البوابة مُحكمة وكل قراءة وكل كتابة تحتاج جلسة."
                      : "AUTHENTICATED — the gate is enforced and every read and write needs a session."
                    : isRtl
                      ? "غير مُصادَق: البوابة مُحكمة وكل قراءة وكل كتابة تحتاج جلسة. سجّل الدخول للمتابعة."
                      : "NOT AUTHENTICATED — the gate is enforced and every read and write needs a session. Sign in to continue."
                  : ident.authenticated
                    ? isRtl
                      ? "مُصادَق: قُبل تسجيل الدخول، لكن النشر لا يفرض الجلسات على القراءات والكتابات."
                      : "AUTHENTICATED — signed in, but this deployment does not enforce sessions for reads and writes."
                    : isRtl
                      ? "غير مُصادَق: البوابة غير مُحكمة (TRADERAIG_AUTH=0)، ومن يصل إلى المنفذ يتصرّف بهذه الهوية. الدخول يُصدَّق ولا يُطلب."
                      : "NOT AUTHENTICATED — the gate is NOT enforced (TRADERAIG_AUTH=0), so whoever reaches the port acts as this identity. Signing in is honoured but not required."}
          </div>

          {ident?.reachable && (
            <div style={{ marginBottom: "1.5rem" }}>
              <Row
                label={isRtl ? "نموذج العزل" : "Tenancy model"}
                value={ident.tenancyModel}
              />
              <Row
                label={isRtl ? "البريد" : "Email"}
                value={ident.principalEmail ?? "—"}
              />
              <Row
                label={isRtl ? "معرّف الفاعل" : "Acting principal"}
                value={ident.principalId ?? "—"}
              />
              <Row
                label={isRtl ? "مصدر الفاعل" : "Principal source"}
                value={ident.principalSource}
              />
              <Row
                label={isRtl ? "الخطة" : "Plan"}
                value={ident.plan ?? "—"}
              />
              <Row
                label={isRtl ? "بوابة التفرّد" : "Entitlement gate"}
                value={
                  ident.enforcementActive === null
                    ? isRtl
                      ? "غير معروف"
                      : "unknown"
                    : ident.enforcementActive
                      ? isRtl
                        ? "مُفعّلة"
                        : "enforced"
                      : isRtl
                        ? "غير مُفعّلة"
                        : "not enforced"
                }
              />
              <Row
                label={isRtl ? "الصلاحيات" : "Entitlements"}
                value={
                  ident.entitlements.length ? ident.entitlements.join(", ") : "—"
                }
              />
            </div>
          )}

          {/* Method switch: Firebase is the product path; the deployment
              password remains because the operator's pre-Firebase account must
              not be locked out by an auth migration. */}
          <div style={{ display: "flex", gap: 8, marginBottom: "1.25rem" }}>
            <button
              type="button"
              onClick={() => {
                setRecoverDeploymentPassword(false);
                setMethod("firebase");
                setAuthError(null);
              }}
              style={tabStyle(method === "firebase")}
            >
              {isRtl ? "حساب Firebase" : "Firebase account"}
            </button>
            <button
              type="button"
              onClick={() => {
                setRecoverDeploymentPassword(false);
                setMethod("local");
                setFbError(null);
              }}
              style={tabStyle(method === "local")}
            >
              {isRtl ? "كلمة مرور النشر" : "Deployment password"}
            </button>
          </div>

          {method === "firebase" && (
            <>
              {recoverDeploymentPassword &&
                noticeBox(
                  "info",
                  isRtl
                    ? "إذا لم تكن تعرف كلمة مرور Firebase، استخدم «نسيت كلمة المرور؟» أولًا، ثم ارجع إلى هنا وسجّل الدخول."
                    : "If you do not know your Firebase password, use “Forgot password?” first, then return here and sign in.",
                )}
              {!firebaseConfigured &&
                noticeBox(
                  "error",
                  isRtl
                    ? `لم تُضبط مفاتيح Firebase في هذه النسخة: ${missingFirebaseConfig.join(", ")}. سجّل الدخول بكلمة مرور النشر، أو أضف القيم وأعد البناء.`
                    : `Firebase is not configured in this build: ${missingFirebaseConfig.join(", ")}. Use the deployment password, or add the values and rebuild.`,
                )}

              {firebaseBlockedByBackend &&
                noticeBox(
                  "error",
                  isRtl
                    ? "الخادم لم يُضبط لمشروع Firebase بعد (FIREBASE_PROJECT_ID)، لذا لن يُقبل أي رمز Firebase. كلمة مرور النشر تعمل."
                    : "The API has no Firebase project configured yet (FIREBASE_PROJECT_ID), so no Firebase token will be accepted. The deployment password still works.",
                )}

              {!recoverDeploymentPassword && (
                <div
                  style={{
                    display: "flex",
                    gap: 8,
                    marginBottom: "1.25rem",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setMode("signin");
                      setFbError(null);
                      setFbNotice(null);
                      setVerificationSent(false);
                    }}
                    style={tabStyle(mode === "signin")}
                  >
                    {isRtl ? "دخول" : "Sign in"}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMode("signup");
                      setFbError(null);
                      setFbNotice(null);
                      setVerificationSent(false);
                    }}
                    style={tabStyle(mode === "signup")}
                  >
                    {isRtl ? "حساب جديد" : "Create account"}
                  </button>
                </div>
              )}

              <form onSubmit={handleFirebaseSubmit} noValidate>
                {mode === "signup" && (
                  <>
                    <label htmlFor="traderaig-name" style={labelStyle}>
                      {isRtl ? "الاسم (اختياري)" : "Name (optional)"}
                    </label>
                    <input
                      id="traderaig-name"
                      type="text"
                      autoComplete="name"
                      dir="ltr"
                      value={fbName}
                      onChange={(e) => setFbName(e.target.value)}
                      placeholder="Mohamed"
                      style={inputStyle(false)}
                    />
                  </>
                )}

                <label htmlFor="traderaig-fb-email" style={labelStyle}>
                  {isRtl ? "البريد" : "Email"}
                </label>
                <input
                  id="traderaig-fb-email"
                  type="email"
                  autoComplete="email"
                  dir="ltr"
                  value={fbEmail}
                  onChange={(e) => setFbEmail(e.target.value)}
                  placeholder="you@example.com"
                  style={inputStyle(false)}
                />

                <label htmlFor="traderaig-fb-password" style={labelStyle}>
                  {isRtl ? "كلمة المرور" : "Password"}
                </label>
                <input
                  id="traderaig-fb-password"
                  type="password"
                  autoComplete={
                    mode === "signup" ? "new-password" : "current-password"
                  }
                  dir="ltr"
                  value={fbPassword}
                  onChange={(e) => setFbPassword(e.target.value)}
                  style={inputStyle(Boolean(fbError))}
                />

                {recoverDeploymentPassword && (
                  <>
                    <label
                      htmlFor="traderaig-new-deployment-password"
                      style={labelStyle}
                    >
                      {isRtl
                        ? "كلمة مرور النشر الجديدة (12 حرفًا على الأقل)"
                        : "New deployment password (12+ characters)"}
                    </label>
                    <input
                      id="traderaig-new-deployment-password"
                      type="password"
                      autoComplete="new-password"
                      minLength={12}
                      dir="ltr"
                      value={newDeploymentPassword}
                      onChange={(e) => setNewDeploymentPassword(e.target.value)}
                      style={inputStyle(Boolean(fbError))}
                    />
                    <label
                      htmlFor="traderaig-confirm-deployment-password"
                      style={labelStyle}
                    >
                      {isRtl ? "أعد كتابة كلمة مرور النشر الجديدة" : "Confirm new deployment password"}
                    </label>
                    <input
                      id="traderaig-confirm-deployment-password"
                      type="password"
                      autoComplete="new-password"
                      minLength={12}
                      dir="ltr"
                      value={confirmDeploymentPassword}
                      onChange={(e) =>
                        setConfirmDeploymentPassword(e.target.value)
                      }
                      style={inputStyle(Boolean(fbError))}
                    />
                  </>
                )}

                {fbError && noticeBox("error", fbError)}
                {fbNotice && noticeBox("info", fbNotice)}

                {verificationSent && (
                  <div
                    style={{
                      display: "flex",
                      gap: 8,
                      marginBottom: "1rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <button
                      type="button"
                      onClick={handleContinueAfterVerification}
                      disabled={fbBusy || !pendingUser}
                      style={{
                        flex: 1,
                        padding: "8px 10px",
                        borderRadius: 6,
                        border: "1px solid var(--border)",
                        background: "transparent",
                        color: "var(--foreground)",
                        fontSize: "0.78rem",
                        cursor: fbBusy ? "wait" : "pointer",
                        fontFamily: isRtl
                          ? "var(--font-arabic)"
                          : "var(--font-body)",
                      }}
                    >
                      {isRtl
                        ? "تابعتُ التحقّق — تابع"
                        : "I have verified — continue"}
                    </button>
                    <button
                      type="button"
                      onClick={handleResendVerification}
                      disabled={fbBusy || !pendingUser}
                      style={{
                        flex: 1,
                        padding: "8px 10px",
                        borderRadius: 6,
                        border: "1px solid var(--border)",
                        background: "transparent",
                        color: "var(--muted-foreground)",
                        fontSize: "0.78rem",
                        cursor: fbBusy ? "wait" : "pointer",
                        fontFamily: isRtl
                          ? "var(--font-arabic)"
                          : "var(--font-body)",
                      }}
                    >
                      {isRtl ? "أعد إرسال الرابط" : "Resend the link"}
                    </button>
                  </div>
                )}

                <button
                  type="submit"
                  disabled={
                    loading ||
                    fbBusy ||
                    !ident?.reachable ||
                    !firebaseConfigured
                  }
                  style={primaryButton(fbBusy)}
                >
                  {fbBusy
                    ? isRtl
                      ? "جارٍ التحقّق…"
                      : "Verifying…"
                    : recoverDeploymentPassword
                      ? isRtl
                        ? "استعادة كلمة مرور النشر"
                        : "Recover deployment password"
                      : mode === "signup"
                      ? isRtl
                        ? "إنشاء الحساب"
                        : "Create account"
                      : isRtl
                        ? "تسجيل الدخول"
                        : "Sign in"}
                </button>

                {mode === "signin" && (
                  <button
                    type="button"
                    onClick={handlePasswordReset}
                    disabled={fbBusy || !firebaseConfigured}
                    style={{
                      width: "100%",
                      marginTop: "0.75rem",
                      border: "none",
                      background: "transparent",
                      color: "var(--muted-foreground)",
                      cursor: fbBusy ? "wait" : "pointer",
                      fontSize: "0.78rem",
                      fontFamily: isRtl
                        ? "var(--font-arabic)"
                        : "var(--font-body)",
                    }}
                  >
                    {isRtl ? "نسيت كلمة المرور؟" : "Forgot password?"}
                  </button>
                )}
              </form>

              <button
                type="button"
                onClick={handleGoogle}
                disabled={
                  loading || fbBusy || !ident?.reachable || !firebaseConfigured
                }
                style={{
                  width: "100%",
                  marginTop: "0.75rem",
                  padding: "10px 0",
                  borderRadius: 6,
                  border: "1px solid var(--border)",
                  background: "transparent",
                  color: "var(--foreground)",
                  fontSize: "0.85rem",
                  fontWeight: 500,
                  cursor: fbBusy ? "wait" : "pointer",
                  fontFamily: isRtl
                    ? "var(--font-arabic)"
                    : "var(--font-body)",
                }}
              >
                {recoverDeploymentPassword
                  ? isRtl
                    ? "تحقّق عبر Google واستعد كلمة مرور النشر"
                    : "Use Google to recover deployment password"
                  : isRtl
                    ? "المتابعة بحساب Google"
                    : "Continue with Google"}
              </button>
            </>
          )}

          {method === "local" && (
            <>
              <form onSubmit={handleSignIn} noValidate>
                <label htmlFor="traderaig-email" style={labelStyle}>
                  {isRtl ? "البريد" : "Email"}
                </label>
                <input
                  id="traderaig-email"
                  type="email"
                  autoComplete="username"
                  dir="ltr"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  style={inputStyle(false)}
                />

                <label htmlFor="traderaig-password" style={labelStyle}>
                  {isRtl ? "كلمة المرور" : "Password"}
                </label>
                <input
                  id="traderaig-password"
                  type="password"
                  autoComplete="current-password"
                  dir="ltr"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  style={inputStyle(Boolean(authError))}
                />

                {/* The server's refusal, shown rather than swallowed. Silently
                  failing here would leave the operator reading an empty
                  dashboard as "no data" instead of "not signed in". */}
                {authError && noticeBox("error", authError)}

                <button
                  type="submit"
                  disabled={loading || signingIn || !ident?.reachable}
                  style={primaryButton(signingIn)}
                >
                  {signingIn
                    ? isRtl
                      ? "جارٍ التحقّق…"
                      : "Verifying…"
                    : isRtl
                      ? "تسجيل الدخول"
                      : "Sign in"}
                </button>
              </form>
              <button
                type="button"
                onClick={() => {
                  setMethod("firebase");
                  setRecoverDeploymentPassword(true);
                  setMode("signin");
                  setFbError(null);
                  setFbNotice(null);
                  setAuthError(null);
                }}
                disabled={loading || signingIn || !firebaseConfigured}
                style={{
                  width: "100%",
                  marginTop: "0.75rem",
                  border: "none",
                  background: "transparent",
                  color: "var(--muted-foreground)",
                  cursor: "pointer",
                  fontSize: "0.78rem",
                  fontFamily: isRtl
                    ? "var(--font-arabic)"
                    : "var(--font-body)",
                }}
              >
                {isRtl
                  ? "نسيت كلمة مرور النشر؟ استعدها عبر Firebase"
                  : "Forgot deployment password? Recover with Firebase"}
              </button>
            </>
          )}

          <p
            style={{
              marginTop: "1.25rem",
              textAlign: "center",
              fontSize: "0.72rem",
              color: "var(--muted-foreground)",
              fontFamily: "var(--font-mono)",
              direction: "ltr",
            }}
          >
            {API_BASE}
          </p>
        </div>

        <p
          style={{
            marginTop: "1.5rem",
            fontSize: "0.7rem",
            fontFamily: "var(--font-mono)",
            textAlign: "center",
            opacity: 0.6,
          }}
        >
          © 2026 TraderAIG · All rights reserved
        </p>
      </div>
    </div>
  );
}
