// Firebase Authentication, wired so the browser never gets to assert identity.
//
// The SDK signs a person in and hands back an ID token. That token is then
// exchanged at `POST /auth/firebase`, where the API verifies Google's signature
// and issues the deployment's own session. Nothing here creates a local user,
// grants a plan, or decides an entitlement: this file only talks to Firebase.
//
// Configuration is build-time (`VITE_FIREBASE_*`, see `.env.example`). These are
// public identifiers, not secrets -- they ship in the bundle by design. What
// protects the project is Firebase's authorized-domains list plus server-side
// verification. When the required values are absent the UI says so and the local
// password login keeps working; a sign-in form that cannot work would be a lie.
import { getApp, getApps, initializeApp, type FirebaseApp, type FirebaseOptions } from "firebase/app";
import {
  createUserWithEmailAndPassword,
  getAuth,
  getRedirectResult,
  GoogleAuthProvider,
  OAuthProvider,
  sendEmailVerification,
  signInWithEmailAndPassword,
  signInWithPopup,
  signInWithRedirect,
  signOut,
  sendPasswordResetEmail,
  updateProfile,
  type Auth,
  type User as FirebaseUser,
} from "firebase/auth";

const env = import.meta.env;

export const DEFAULT_FIREBASE_APP_ID =
  "1:875593098770:web:9a077b26cc1765e6e9dacb";

export const firebaseConfig = {
  apiKey: (env.VITE_FIREBASE_API_KEY as string | undefined) ?? "",
  authDomain: (env.VITE_FIREBASE_AUTH_DOMAIN as string | undefined) ?? "",
  projectId: (env.VITE_FIREBASE_PROJECT_ID as string | undefined) ?? "",
  storageBucket: (env.VITE_FIREBASE_STORAGE_BUCKET as string | undefined) ?? "",
  messagingSenderId:
    (env.VITE_FIREBASE_MESSAGING_SENDER_ID as string | undefined) ?? "",
  appId:
    (env.VITE_FIREBASE_APP_ID as string | undefined) || DEFAULT_FIREBASE_APP_ID,
};

/** The values Firebase Auth genuinely requires. App ID alone is not enough. */
const REQUIRED_KEYS: Array<keyof typeof firebaseConfig> = [
  "apiKey",
  "authDomain",
  "projectId",
];

export const missingFirebaseConfig = REQUIRED_KEYS.filter(
  (key) => !firebaseConfig[key],
).map((key) => `VITE_FIREBASE_${key.replace(/[A-Z]/g, (c) => `_${c}`).toUpperCase()}`);

export const firebaseConfigured = missingFirebaseConfig.length === 0;

let cachedApp: FirebaseApp | null = null;
let cachedAuth: Auth | null = null;

/** Lazily initialise the SDK. Returns null when this build has no config. */
export function getFirebaseAuth(): Auth | null {
  if (!firebaseConfigured) return null;
  if (cachedAuth) return cachedAuth;
  cachedApp =
    getApps().length > 0
      ? getApp()
      : initializeApp(firebaseConfig as FirebaseOptions);
  cachedAuth = getAuth(cachedApp);
  return cachedAuth;
}

function requireAuth(): Auth {
  const auth = getFirebaseAuth();
  if (!auth) {
    throw new Error("firebase-not-configured");
  }
  return auth;
}

export async function signInWithEmail(email: string, password: string) {
  return signInWithEmailAndPassword(requireAuth(), email.trim(), password);
}

export async function registerWithEmail(
  email: string,
  password: string,
  displayName?: string,
) {
  const credential = await createUserWithEmailAndPassword(
    requireAuth(),
    email.trim(),
    password,
  );
  const name = (displayName ?? "").trim();
  if (name) {
    try {
      await updateProfile(credential.user, { displayName: name });
    } catch {
      // The profile name is a display detail; sign-up itself succeeded.
    }
  }
  return credential;
}

export async function signInWithGoogle() {
  const provider = new GoogleAuthProvider();
  // Always show the chooser: silently reusing a browser session is how the wrong
  // Google account gets linked to a trading identity.
  provider.setCustomParameters({ prompt: "select_account" });
  await signInWithRedirect(requireAuth(), provider);
}

export async function popUpSignInWithGoogle(): Promise<FirebaseUser> {
  const provider = new GoogleAuthProvider();
  provider.setCustomParameters({ prompt: "select_account" });
  const credential = await signInWithPopup(requireAuth(), provider);
  return credential.user;
}

export async function redirectSignInWithGoogle(): Promise<void> {
  const provider = new GoogleAuthProvider();
  provider.setCustomParameters({ prompt: "select_account" });
  return signInWithRedirect(requireAuth(), provider);
}

export async function consumeGoogleRedirect(): Promise<FirebaseUser | null> {
  let timeoutId: number | undefined;
  const result = await Promise.race([
    getRedirectResult(requireAuth()),
    new Promise<never>((_, reject) => {
      timeoutId = window.setTimeout(
        () => reject(new Error("firebase-redirect-check-timed-out")),
        45000,
      );
    }),
  ]);
  if (timeoutId !== undefined) window.clearTimeout(timeoutId);
  return result?.user ?? null;
}

export async function signInWithApple() {
  const provider = new OAuthProvider("apple.com");
  provider.addScope("email");
  provider.addScope("name");
  return signInWithPopup(requireAuth(), provider);
}

export async function sendVerification(user: FirebaseUser): Promise<void> {
  await sendEmailVerification(user);
}

export async function requestPasswordReset(email: string): Promise<void> {
  const continueUrl = new URL(window.location.origin);
  if (continueUrl.hostname === "127.0.0.1") {
    continueUrl.hostname = "localhost";
  }
  await sendPasswordResetEmail(requireAuth(), email.trim(), {
    url: continueUrl.origin,
    handleCodeInApp: false,
  });
}

export async function reloadUser(user: FirebaseUser): Promise<FirebaseUser> {
  await user.reload();
  return user;
}

export async function currentIdToken(
  user: FirebaseUser,
  forceRefresh = true,
): Promise<string> {
  return user.getIdToken(forceRefresh);
}

export async function signOutFirebase(): Promise<void> {
  const auth = getFirebaseAuth();
  if (!auth) return;
  try {
    await signOut(auth);
  } catch {
    // Signing out of the local session already happened; a failed Firebase
    // sign-out must not keep the operator in the dashboard.
  }
}

/**
 * Translate a Firebase error code into something an operator can act on.
 *
 * Unknown codes fall through to Firebase's own message with the noisy prefix
 * removed -- inventing a friendlier explanation for an error we do not
 * understand would hide the fact that it is one.
 */
export function firebaseErrorMessage(error: unknown, isRtl: boolean): string {
  const code =
    typeof error === "object" && error && "code" in error
      ? String((error as { code?: unknown }).code ?? "")
      : "";
  const fallback =
    typeof error === "object" && error && "message" in error
      ? String((error as { message?: unknown }).message ?? "")
      : String(error ?? "");

  const messages: Record<string, string> = {
    "auth/invalid-credential": isRtl
      ? "بيانات الدخول غير صحيحة."
      : "Those credentials were not accepted.",
    "auth/wrong-password": isRtl
      ? "بيانات الدخول غير صحيحة."
      : "Those credentials were not accepted.",
    "auth/user-not-found": isRtl
      ? "بيانات الدخول غير صحيحة."
      : "Those credentials were not accepted.",
    "auth/invalid-email": isRtl
      ? "صيغة البريد غير صحيحة."
      : "That email address is not valid.",
    "auth/email-already-in-use": isRtl
      ? "هذا البريد مسجّل بالفعل. سجّل الدخول بدلًا من إنشاء حساب."
      : "That email is already registered. Sign in instead.",
    "auth/weak-password": isRtl
      ? "كلمة المرور قصيرة جدًا (6 أحرف على الأقل)."
      : "That password is too short (at least 6 characters).",
    "auth/too-many-requests": isRtl
      ? "محاولات كثيرة. انتظر قليلًا ثم أعد المحاولة."
      : "Too many attempts. Wait a moment and try again.",
    "auth/popup-closed-by-user": isRtl
      ? "أُغلقت نافذة تسجيل الدخول قبل اكتماله."
      : "The sign-in window closed before authentication completed.",
    "auth/popup-blocked": isRtl
      ? "المتصفّح منع النافذة المنبثقة. اسمح بها ثم أعد المحاولة."
      : "The browser blocked the popup. Allow it and try again.",
    "auth/operation-not-allowed": isRtl
      ? "هذا المزوّد غير مُفعّل في مشروع Firebase."
      : "That sign-in provider is not enabled for this Firebase project.",
    "auth/network-request-failed": isRtl
      ? "تعذّر الوصول إلى Firebase — تحقّق من الاتصال."
      : "Firebase could not be reached — check the connection.",
    "firebase-redirect-check-timed-out": isRtl
      ? "استغرق التحقق من إعادة توجيه Firebase وقتًا أطول من المتوقع. أعد المحاولة."
      : "Firebase redirect verification timed out. Please try again.",
    "invalid-auth-response": isRtl
      ? "أعاد الخادم استجابة دخول غير مكتملة أو غير صالحة؛ لم تُنشأ جلسة."
      : "The server returned an incomplete or invalid sign-in response; no session was created.",
    "auth/unauthorized-domain": isRtl
      ? "هذا النطاق غير مسجّل في قائمة النطاقات المصرّح بها في Firebase."
      : "This domain is not in the Firebase authorized-domains list.",
    "auth/unauthorized-continue-uri": isRtl
      ? "نطاق رابط المتابعة غير مسموح في Firebase. افتح اللوحة عبر localhost أو أضف النطاق إلى النطاقات المصرّح بها."
      : "Firebase does not allow this continue URL. Open the dashboard through localhost or allowlist the domain.",
    "firebase-not-configured": isRtl
      ? "لم يُضبط Firebase في هذه النسخة."
      : "Firebase is not configured in this build.",
  };
  if (code && messages[code]) return messages[code];
  if (fallback && messages[fallback]) return messages[fallback];
  return fallback.replace(/^Firebase:\s*/i, "") || code || "unknown error";
}
