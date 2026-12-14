// Amazon Cognito Authentication (Amplify v6), wired so the browser never gets
// to assert identity.
//
// The SDK signs a person in and hands back an ID token. That token is then
// exchanged at `POST /auth/cognito`, where the API verifies the User Pool's
// signature and issues the deployment's own session. Nothing here creates a
// local user, grants a plan, or decides an entitlement: this file only talks
// to Cognito.
//
// Configuration is build-time (`VITE_COGNITO_*`, see `.env.example`). These are
// public identifiers, not secrets -- they ship in the bundle by design. What
// protects the project is the User Pool's own policy plus server-side
// verification. When the required values are absent the UI says so and the
// local password login keeps working; a sign-in form that cannot work would be
// a lie.
//
// This replaces the previous auth-provider wrapper (deleted). The
// shapes mirror it where possible so the callers change as little as they can.
// Differences that matter:
// - Cognito confirmation is CODE-based, not link-based: sign-up and password
//   reset both send a code to the email, and the user types it back here
//   (`confirmSignUpCode`, `confirmPasswordReset`). There is no verification
//   link to send and no user object to reload.
// - Google sign-in is redirect-based only (`signInWithRedirect`); Amplify v6
//   has no popup for federated providers. The Google identity provider is
//   configured in this pool (added 2026-11-26) and the app client lists it,
//   so the redirect works; the OAuth settings above (domain, redirect URLs)
//   are what Amplify needs to start it.
// - `currentIdToken` needs no user argument: the session lives in Amplify, not
//   on a user object. The old argument is accepted and ignored.
import { Amplify } from "aws-amplify";
import {
  confirmResetPassword,
  confirmSignUp,
  fetchAuthSession,
  getCurrentUser,
  resendSignUpCode as amplifyResendSignUpCode,
  resetPassword,
  signIn,
  signInWithRedirect,
  signOut,
  signUp,
  type AuthUser,
} from "aws-amplify/auth";

export const DEFAULT_COGNITO_USER_POOL_ID = "eu-north-1_wzbqOpJoI";
export const DEFAULT_COGNITO_CLIENT_ID = "63vn8n2mbjh4vkac0f3evcokd0";
export const DEFAULT_COGNITO_REGION = "eu-north-1";
export const DEFAULT_COGNITO_DOMAIN =
  "traderaig.auth.eu-north-1.amazoncognito.com";
export const DEFAULT_APP_URL = "https://d3hjgigs1uzgvq.cloudfront.net";

export const cognitoConfig = {
  // Read each variable by direct property access: holding `import.meta.env`
  // as a whole object makes Vite inline EVERY VITE_* variable from .env into
  // the bundle, including stale provider keys the app no longer references.
  userPoolId:
    (import.meta.env.VITE_COGNITO_USER_POOL_ID as string | undefined) ||
    DEFAULT_COGNITO_USER_POOL_ID,
  userPoolClientId:
    (import.meta.env.VITE_COGNITO_CLIENT_ID as string | undefined) ||
    DEFAULT_COGNITO_CLIENT_ID,
  region:
    (import.meta.env.VITE_COGNITO_REGION as string | undefined) ||
    DEFAULT_COGNITO_REGION,
  domain:
    (import.meta.env.VITE_COGNITO_DOMAIN as string | undefined) ||
    DEFAULT_COGNITO_DOMAIN,
  appUrl:
    (import.meta.env.VITE_APP_URL as string | undefined) || DEFAULT_APP_URL,
};

/** The values Cognito Auth genuinely requires. */
const REQUIRED_KEYS: Array<keyof typeof cognitoConfig> = [
  "userPoolId",
  "userPoolClientId",
];

export const missingCognitoConfig = REQUIRED_KEYS.filter(
  (key) => !cognitoConfig[key],
).map((key) =>
  key === "userPoolId"
    ? "VITE_COGNITO_USER_POOL_ID"
    : "VITE_COGNITO_CLIENT_ID",
);

export const cognitoConfigured = missingCognitoConfig.length === 0;

let amplifyConfigured = false;

/** Configure Amplify once, lazily. Returns false when this build has no config. */
function ensureAmplifyConfigured(): boolean {
  if (!cognitoConfigured) return false;
  if (amplifyConfigured) return true;
  Amplify.configure({
    Auth: {
      Cognito: {
        userPoolId: cognitoConfig.userPoolId,
        userPoolClientId: cognitoConfig.userPoolClientId,
        loginWith: {
          email: true,
          oauth: {
            domain: cognitoConfig.domain,
            scopes: ["email", "openid", "profile"],
            redirectSignIn: [cognitoConfig.appUrl],
            redirectSignOut: [cognitoConfig.appUrl],
            responseType: "code",
          },
        },
      },
    },
  });
  amplifyConfigured = true;
  return true;
}

function requireConfigured(): void {
  if (!ensureAmplifyConfigured()) {
    throw new Error("cognito-not-configured");
  }
}

/**
 * Sign in with email and password.
 *
 * Returns Amplify's output so the caller can inspect `nextStep`: a
 * `CONFIRM_SIGN_UP` step means the account exists but the email is not
 * confirmed yet, and the caller should ask for the confirmation code. An
 * unconfirmed user can also arrive as a thrown `UserNotConfirmedException`
 * instead of a step -- the caller handles both.
 */
export async function signInWithEmail(email: string, password: string) {
  requireConfigured();
  return signIn({ username: email.trim(), password });
}

/**
 * Register with email and password.
 *
 * The pool's sign-up attributes are email only, so `displayName` is accepted
 * for signature compatibility and not sent: there is no name attribute in this
 * pool to store it in, and the display name is not part of the Cognito
 * identity the API verifies.
 *
 * Returns Amplify's output: `nextStep.signUpStep` is `CONFIRM_SIGN_UP` while
 * the email is unconfirmed (the usual case -- Cognito emails a code) and
 * `DONE` when the account is usable at once.
 */
export async function registerWithEmail(
  email: string,
  password: string,
  displayName?: string,
) {
  requireConfigured();
  void displayName;
  return signUp({
    username: email.trim(),
    password,
    options: { userAttributes: { email: email.trim() } },
  });
}

/** Confirm a sign-up with the code Cognito emailed. */
export async function confirmSignUpCode(
  email: string,
  code: string,
): Promise<void> {
  requireConfigured();
  await confirmSignUp({ username: email.trim(), confirmationCode: code.trim() });
}

/** Ask Cognito to email a fresh sign-up confirmation code. */
export async function resendSignUpCode(email: string): Promise<void> {
  requireConfigured();
  await amplifyResendSignUpCode({ username: email.trim() });
}

export async function signInWithGoogle(): Promise<void> {
  requireConfigured();
  // Redirect, not popup: Amplify v6 has no popup for federated providers,
  // and a redirect sends the browser away and Cognito sends it back to
  // whatever screen the app opens on -- the landing page, where the startup
  // check (`waitForCognitoUser`) picks the session up.
  // The Google identity provider is configured in this pool (added
  // 2026-11-26), so this works once the app client lists Google too.
  await signInWithRedirect({ provider: "Google" });
}

/**
 * Resolve with the Cognito user once Amplify has settled its initial auth
 * state (null when nobody is signed in).
 *
 * This is the piece a redirect sign-in needs. `signInWithRedirect` sends the
 * browser away and Cognito sends it back to whatever screen the app opens on
 * -- the landing page, not the login page -- so a check that only runs when
 * the login page mounts never sees the result, and the sign-in is lost even
 * though Google completed it. Amplify persists the session, and
 * `getCurrentUser` resolves once that persisted state is restored, on any
 * screen. Waiting for it here is what lets a returning redirect complete the
 * login instead of stranding the user signed out.
 *
 * Amplify has no redirect-result to consume for email sign-in, and after a
 * federated redirect the tokens may still be settling, so a first miss is
 * retried until the timeout rather than believed at once.
 */
export async function waitForCognitoUser(
  timeoutMs = 10000,
): Promise<AuthUser | null> {
  if (!ensureAmplifyConfigured()) return null;
  const started = Date.now();
  for (;;) {
    try {
      return await getCurrentUser();
    } catch {
      // No signed-in user yet -- or the redirect tokens are still settling.
    }
    if (Date.now() - started >= timeoutMs) return null;
    await new Promise((resolve) => window.setTimeout(resolve, 250));
  }
}

/** Send a password-reset code to the email. The user types it back here. */
export async function requestPasswordReset(email: string): Promise<void> {
  requireConfigured();
  await resetPassword({ username: email.trim() });
}

/** Complete a password reset with the code Cognito emailed. */
export async function confirmPasswordReset(
  email: string,
  code: string,
  newPassword: string,
): Promise<void> {
  requireConfigured();
  await confirmResetPassword({
    username: email.trim(),
    confirmationCode: code.trim(),
    newPassword,
  });
}

/**
 * The ID token for the signed-in user. The user argument is accepted for
 * call-site compatibility with the old wrapper and ignored: the session lives
 * in Amplify, not on a user object.
 */
export async function currentIdToken(
  _user?: unknown,
  forceRefresh = true,
): Promise<string> {
  requireConfigured();
  const session = await fetchAuthSession({ forceRefresh });
  const token = session.tokens?.idToken?.toString();
  if (!token) throw new Error("cognito-no-id-token");
  return token;
}

export async function signOutCognito(): Promise<void> {
  if (!ensureAmplifyConfigured()) return;
  try {
    await signOut();
  } catch {
    // Signing out of the local session already happened; a failed Cognito
    // sign-out must not keep the operator in the dashboard.
  }
}

/**
 * Translate a Cognito/Amplify error into something an operator can act on.
 *
 * Amplify v6 errors carry the Cognito code in `name` (and usually in the
 * message too). Unknown codes fall through to Amplify's own message -- inventing
 * a friendlier explanation for an error we do not understand would hide the
 * fact that it is one.
 */
export function cognitoErrorMessage(error: unknown, isRtl: boolean): string {
  const name =
    typeof error === "object" && error && "name" in error
      ? String((error as { name?: unknown }).name ?? "")
      : "";
  const fallback =
    typeof error === "object" && error && "message" in error
      ? String((error as { message?: unknown }).message ?? "")
      : String(error ?? "");

  const messages: Record<string, string> = {
    UserNotConfirmedException: isRtl
      ? "بريدك لم يُؤكَّد بعد. أدخل رمز التأكيد الذي أرسلناه إلى بريدك."
      : "Your email is not confirmed yet. Enter the confirmation code we sent to your email.",
    NotAuthorizedException: isRtl
      ? "بيانات الدخول غير صحيحة."
      : "Those credentials were not accepted.",
    UserNotFoundException: isRtl
      ? "بيانات الدخول غير صحيحة."
      : "Those credentials were not accepted.",
    UsernameExistsException: isRtl
      ? "هذا البريد مسجّل بالفعل. سجّل الدخول بدلًا من إنشاء حساب."
      : "That email is already registered. Sign in instead.",
    CodeMismatchException: isRtl
      ? "رمز التأكيد غير صحيح. تحقّق منه وأعد المحاولة."
      : "That confirmation code is not correct. Check it and try again.",
    ExpiredCodeException: isRtl
      ? "انتهت صلاحية رمز التأكيد. اطلب رمزًا جديدًا."
      : "That confirmation code has expired. Request a new one.",
    InvalidPasswordException: isRtl
      ? "كلمة المرور لا تطابق سياسة المجموعة (8 أحرف على الأقل، مع رقم وحرف خاص وحرف كبير وصغير)."
      : "That password does not meet the pool policy (at least 8 characters, with a number, a special character, and upper- and lowercase letters).",
    InvalidParameterException: isRtl
      ? "البيانات المدخلة غير صالحة. تحقّق من البريد وكلمة المرور."
      : "The details entered are not valid. Check the email and password.",
    LimitExceededException: isRtl
      ? "محاولات كثيرة. انتظر قليلًا ثم أعد المحاولة."
      : "Too many attempts. Wait a moment and try again.",
    UserUnAuthenticatedException: isRtl
      ? "لا يوجد مستخدم مسجّل دخوله."
      : "Nobody is signed in.",
    "cognito-no-id-token": isRtl
      ? "لا يوجد رمز هوية في الجلسة. سجّل الدخول من جديد."
      : "No ID token in this session. Sign in again.",
    "invalid-auth-response": isRtl
      ? "أعاد الخادم استجابة دخول غير مكتملة أو غير صالحة؛ لم تُنشأ جلسة."
      : "The server returned an incomplete or invalid sign-in response; no session was created.",
    "cognito-not-configured": isRtl
      ? "لم يُضبط Cognito في هذه النسخة."
      : "Cognito is not configured in this build.",
  };
  if (name && messages[name]) return messages[name];
  if (fallback && messages[fallback]) return messages[fallback];
  // Federated sign-in before the provider exists: Amplify reports a missing
  // OAuth configuration rather than a Cognito code.
  if (/oauth/i.test(fallback)) {
    return isRtl
      ? "تسجيل الدخول عبر Google غير مُفعّل بعد في مجموعة Cognito هذه."
      : "Google sign-in is not enabled in this Cognito user pool yet.";
  }
  if (/network|Failed to fetch|ERR_NETWORK/i.test(fallback)) {
    return isRtl
      ? "تعذّر الوصول إلى Cognito — تحقّق من الاتصال."
      : "Cognito could not be reached — check the connection.";
  }
  return fallback || name || "unknown error";
}
