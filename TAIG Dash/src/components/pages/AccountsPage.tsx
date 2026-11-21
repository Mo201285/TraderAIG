import { useEffect, useMemo, useState } from "react";
import type {
  AccountRow,
  AccountDecisionDeskView,
  AccountRuntimeStartView,
  AccountRiskPolicyLimits,
  AccountLearningRecord,
  AccountRegistrationResult,
  ChallengePolicyRecord,
  ForTradersAccountType,
  Language,
  OnboardingApproval,
  OnboardingCandidate,
  OnboardingDiscovery,
  OnboardingReport,
  OnboardingScanView,
  OnboardingTournamentTemplate,
  StrategyContract,
} from "../../types";
import {
  Btn,
  Card,
  EmptyState,
  LoadingState,
  PageHeader,
  SectionLabel,
  StateChip,
  UnreachableState,
  ff,
  fd,
} from "../ui/shared";
import { ErrorState } from "../../design";
import { toneColors } from "../../design/tokens";
import { useData, api } from "../../lib/useData";
import ChallengeManager from "./ChallengeManager";

// Venue identity is not uniform -- an MT5 account is addressed by (login,
// server) because the same login on another server is a different account,
// while a CEX account is (venue, login) with a passphrase only on OKX. The form
// must ask for exactly the fields the backend will require, or a submission
// fails after the operator has typed a secret.
const VENUES = ["mt5", "binance", "okx", "bybit"] as const;
type Venue = (typeof VENUES)[number];

const VENUE_FIELDS: Record<Venue, { key: string; secret: boolean; required: boolean }[]> = {
  mt5: [
    { key: "login", secret: false, required: true },
    { key: "password", secret: true, required: true },
    { key: "server", secret: false, required: true },
  ],
  binance: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
  ],
  okx: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
    { key: "passphrase", secret: true, required: true },
  ],
  bybit: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
  ],
};

const VENUE_LABEL: Record<string, string> = {
  mt5: "MT5",
  binance: "Binance",
  okx: "OKX",
  bybit: "Bybit",
};

const STATUS_COLOR: Record<string, string> = {
  active: "#22c55e",
  connected: "#22c55e",
  pending: "#f59e0b",
  error: "#ef4444",
};

type Source = "mt5" | "cex";
type AccountKind = "real" | "demo" | "challenge";
type ForTradersWorkerLaunch = "launched" | "not_alive" | "unknown";

const isForTradersProvider = (value: string) =>
  ["fortraders", "fortradersltd", "fttrading", "fttradingltd"].includes(
    value.replace(/[^a-z]/gi, "").toLowerCase(),
  );

const isVerifiedForTradersScan = (report: OnboardingReport) =>
  report.identity.provider_basis === "probe" &&
  isForTradersProvider(report.identity.provider) &&
  report.verification.status === "verified" &&
  report.kind_confirmed &&
  report.approval.allowed &&
  !report.approval.requires_acknowledgement;

const PROGRAM_TYPE_LABEL: Record<
  ForTradersAccountType["program_type"],
  { en: string; ar: string }
> = {
  tournament: { en: "Tournament", ar: "مسابقة" },
  challenge: { en: "Challenge", ar: "تحدٍّ" },
  funded: { en: "Funded / instant", ar: "ممول / فوري" },
};

type ChallengePolicyOption = {
  key: string;
  provider: string;
  program: string;
  server: string;
  policies: ChallengePolicyRecord[];
};

const SOURCE_LABEL: Record<Source, { en: string; ar: string }> = {
  mt5: { en: "MT5 — broker account", ar: "MT5 — حساب وسيط" },
  cex: { en: "CEX — crypto exchange", ar: "CEX — منصة عملات رقمية" },
};

const KIND_LABEL: Record<AccountKind, { en: string; ar: string }> = {
  real: { en: "Real account", ar: "حساب حقيقي" },
  demo: { en: "Demo account", ar: "حساب تجريبي" },
  challenge: { en: "Challenge / funded", ar: "حساب تحدٍّ / تمويل" },
};

const KIND_COLOR: Record<string, string> = {
  real: "#22c55e",
  demo: "#38bdf8",
  challenge: "#a78bfa",
  unknown: "#f59e0b",
};

const MT5_COMPATIBILITY_LABEL: Record<string, { en: string; ar: string }> = {
  mt5_outside_us: { en: "MT5 documented outside the US", ar: "MT5 موثق خارج الولايات المتحدة" },
  event_specific: { en: "event-specific; verify in the event", ar: "حسب الفعالية؛ تحقق من تفاصيلها" },
  unconfirmed: { en: "not confirmed for MT5", ar: "توافق MT5 غير مؤكد" },
  not_mt5: { en: "not an MT5 product", ar: "ليس منتج MT5" },
};

const REFUSAL_LABEL: Record<string, { en: string; ar: string }> = {
  challenge_requires_binding: {
    en: "A challenge account needs a recorded binding. A server name is not evidence.",
    ar: "حساب التحدّي يحتاج ربطاً مسجّلاً. اسم الخادم ليس دليلاً.",
  },
  challenge_requires_policy: {
    en: "The binding names a program with no policy in force, so its terms are unknown.",
    ar: "الربط يشير إلى برنامج بلا سياسة سارية، لذا شروطه غير معروفة.",
  },
};

const UNCERTAINTY_LABEL: Record<string, { en: string; ar: string }> = {
  probe_unavailable: { en: "No read-only probe ran", ar: "لم يُشغَّل فحص للقراءة فقط" },
  credentials_not_verified: { en: "Credentials were not verified", ar: "لم تُتحقَّق بيانات الاعتماد" },
  account_kind_unconfirmed: { en: "Account kind is declared, not confirmed", ar: "نوع الحساب مُعلَن وليس مؤكداً" },
  trade_permission_unknown: { en: "Trade permission is unknown", ar: "صلاحية التداول غير معروفة" },
  login_corrected_by_probe: { en: "The venue corrected the login", ar: "صحّحت المنصة رقم الحساب" },
  server_corrected_by_probe: { en: "The venue corrected the server", ar: "صحّحت المنصة اسم الخادم" },
  risk_rules_unknown: { en: "Risk rules are unknown", ar: "قواعد المخاطر غير معروفة" },
};

const TERM_LABEL: Record<string, { en: string; ar: string }> = {
  profit_target: { en: "profit target", ar: "هدف الربح" },
  daily_loss_limit: { en: "daily loss limit", ar: "حد الخسارة اليومي" },
  max_drawdown: { en: "max drawdown", ar: "أقصى تراجع" },
  minimum_trading_days: { en: "min trading days", ar: "أقل عدد أيام تداول" },
  max_leverage: { en: "max leverage", ar: "أقصى رافعة" },
  account_size: { en: "account size", ar: "حجم الحساب" },
  drawdown_type: { en: "drawdown type", ar: "نوع التراجع" },
  policy_version: { en: "policy version", ar: "إصدار السياسة" },
  server: { en: "policy server", ar: "خادم السياسة" },
};

// Machine vocabulary the backend returns as codes. The chip still shows the
// code's meaning in the reader's language, so an operator never has to know
// what "unverified" or "policy" means in English.
const VERIFICATION_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "VERIFIED", ar: "مُتحقَّق" },
  failed: { en: "VERIFICATION FAILED", ar: "فشل التحقق" },
  unverified: { en: "UNVERIFIED", ar: "غير مُتحقَّق" },
};

const CONFIDENCE_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "verified before", ar: "موثّق سابقاً" },
  policy: { en: "policy catalog", ar: "دليل السياسات" },
  registered: { en: "provider registry", ar: "سجل المزوّدين" },
};

const PERMISSION_LABEL: Record<string, { en: string; ar: string }> = {
  read: { en: "read", ar: "القراءة" },
  trade: { en: "trade", ar: "التداول" },
  withdraw: { en: "withdraw", ar: "السحب" },
};

const PERMISSION_VALUE_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "verified", ar: "مُتحقَّقة" },
  allowed_by_broker: { en: "allowed by broker", ar: "مسموحة من الوسيط" },
  allowed: { en: "allowed", ar: "مسموحة" },
  denied: { en: "denied", ar: "مرفوضة" },
  unknown: { en: "unknown", ar: "غير معروفة" },
  unverified: { en: "unverified", ar: "غير مُتحقَّقة" },
};

export default function AccountsPage({ lang }: { lang: Language }) {
  const en = lang === "en";

  // Re-read the list after a successful mutation by bumping `version`; the
  // page never keeps a second copy of server state it might drift from.
  const [version, setVersion] = useState(0);
  const [competitionView, setCompetitionView] = useState(false);
  const accounts = useData(async () => {
    const res = await api.getAccounts();
    if (!res.ok || res.source !== "live") return res;
    // The registry list carries the account rows but not their vault status --
    // credentials live in the vault, addressed per account, not in the row. So
    // each row's set-flags come from its own read, in parallel, and are merged
    // onto the row. Without this every account would render "missing" and the
    // one field an operator must trust would be a lie.
    const withStatus = await Promise.all(
      res.data.map(async (row) => {
        const status = await api.getAccountCredentialStatus(row.account_id);
        return status.ok ? { ...row, credentials: status.data } : row;
      }),
    );
    return { ...res, data: withStatus };
  }, version);
  const challengePolicies = useData(
    () => api.getChallengePolicies("", ""),
    version,
  );
  const challengePrograms = useData(
    () => api.getChallengePrograms(),
    version,
  );
  const forTradersCatalog = useData(
    () => api.getForTradersAccountCatalog(),
    version,
  );

  // -- Smart Account Onboarding wizard ------------------------------------
  // Step 1 source/kind, step 2 details + discovery and registration mode,
  // step 3 evidence report, step 4 registration result. Secrets are only
  // collected for the read-only scan and are never sent by direct registration.
  const [step, setStep] = useState<0 | 1 | 2 | 3 | 4>(1);
  const [source, setSource] = useState<Source>("mt5");
  const [accountKind, setAccountKind] = useState<AccountKind>("real");
  const [cexVenue, setCexVenue] = useState<Venue>("binance");
  const [hint, setHint] = useState("");
  const [server, setServer] = useState("");
  const [login, setLogin] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [discovery, setDiscovery] = useState<OnboardingDiscovery | null>(null);
  const [scan, setScan] = useState<OnboardingScanView | null>(null);
  const [approved, setApproved] = useState<OnboardingApproval | null>(null);
  const [directRegistration, setDirectRegistration] =
    useState<AccountRegistrationResult | null>(null);
  const [acknowledge, setAcknowledge] = useState(false);
  const [canRegister, setCanRegister] = useState(false);
  const [ownerOverride, setOwnerOverride] = useState(false);
  const [registrationMode, setRegistrationMode] =
    useState<"verify" | "direct">("verify");
  const [wizardBusy, setWizardBusy] = useState(false);
  const [wizardError, setWizardError] = useState<string | null>(null);
  const [wizardNotice, setWizardNotice] = useState<string | null>(null);
  const [mt5ProbeEnabled, setMt5ProbeEnabled] = useState<boolean | null>(null);
  const [challengeProgram, setChallengeProgram] = useState("");
  const [challengePolicyOptionKey, setChallengePolicyOptionKey] = useState("");
  const [challengeEnrollmentSource, setChallengeEnrollmentSource] = useState("");
  const [challengeSetupConfirmed, setChallengeSetupConfirmed] = useState(false);
  const [forTradersProductType, setForTradersProductType] = useState("");
  const [tournamentTemplateId, setTournamentTemplateId] = useState("");
  const [tournamentTemplates, setTournamentTemplates] = useState<
    OnboardingTournamentTemplate[]
  >([]);
  const [forTradersCredentialsSaved, setForTradersCredentialsSaved] =
    useState(false);
  const [forTradersWorkerLaunch, setForTradersWorkerLaunch] =
    useState<ForTradersWorkerLaunch | null>(null);

  useEffect(() => {
    let mounted = true;
    api.onboardingPolicy().then((res) => {
      if (mounted && res.ok) {
        const enabled = res.data.probe_environment.mt5_enabled;
        setMt5ProbeEnabled(enabled);
        setTournamentTemplates(res.data.tournament_templates ?? []);
        if (!enabled) {
          setSecrets((current) => {
            const next = { ...current };
            delete next.password;
            return next;
          });
        }
      }
    });
    api.getEntitlementsStatus().then((res) => {
      if (mounted && res.ok && res.source === "live") {
        const owner = res.data?.owner_override === true;
        setOwnerOverride(owner);
        setCanRegister(
          (owner || res.data?.subscription_status === "active") &&
            res.data?.entitlements?.can_trade === true,
        );
        setRegistrationMode(owner ? "direct" : "verify");
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  // Per-account credential editor: which account is open, and its draft.
  const [openId, setOpenId] = useState<string | null>(null);
  const [learningOpenId, setLearningOpenId] = useState<string | null>(null);
  const [deskOpenId, setDeskOpenId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [rowError, setRowError] = useState<string | null>(null);
  const [rowNote, setRowNote] = useState<string | null>(null);

  const sourceLabel = accounts.source;
  const rows = accounts.data ?? [];
  const effectiveVenue: Venue = source === "mt5" ? "mt5" : cexVenue;
  const selectedForTradersProduct = forTradersCatalog.data?.account_types.find(
    (item) => item.id === forTradersProductType,
  );
  const selectedTournamentTemplate = tournamentTemplates.find(
    (item) => item.id === tournamentTemplateId,
  );
  const canAutoConnectForTraders = Boolean(
    approved &&
      scan &&
      selectedForTradersProduct?.selection_enabled &&
      scan.report.identity.provider_product_type === forTradersProductType &&
      isVerifiedForTradersScan(scan.report),
  );
  const challengePolicyOptions = useMemo(() => {
    if (challengePolicies.source !== "live" || !challengePolicies.data) return [];
    const groups = new Map<string, ChallengePolicyOption>();
    const enteredServer = server.trim().toLowerCase();
    for (const policy of challengePolicies.data.detail) {
      const provider = policy.provider.trim();
      const program = policy.program.trim();
      const policyServer = policy.server?.trim() ?? "";
      const serverKey = policyServer.toLowerCase();
      if (!provider || !program || (enteredServer && serverKey
        && serverKey !== enteredServer)) continue;
      const key = JSON.stringify([
        provider.toLowerCase(), program.toLowerCase(), serverKey,
      ]);
      const option = groups.get(key) ?? {
        key,
        provider,
        program,
        server: policyServer,
        policies: [],
      };
      option.policies.push(policy);
      groups.set(key, option);
    }
    return [...groups.values()]
      .map((option) => ({
        ...option,
        policies: [...option.policies].sort((left, right) =>
          (right.effective_from ?? "").localeCompare(left.effective_from ?? "")
          || right.policy_version.localeCompare(left.policy_version)),
      }))
      .sort((left, right) =>
        left.provider.localeCompare(right.provider)
        || left.program.localeCompare(right.program)
        || left.server.localeCompare(right.server));
  }, [challengePolicies.data, challengePolicies.source, server]);
  const selectedChallengePolicyOption = challengePolicyOptions.find((option) =>
    option.key === challengePolicyOptionKey
    && option.provider.toLowerCase() === hint.trim().toLowerCase()
    && option.program.toLowerCase() === challengeProgram.trim().toLowerCase());
  const mt5ProbeDisabled = mt5ProbeEnabled === false;
  const registrationGateMessage = ownerOverride
    ? en
      ? "Permanent owner access removes the subscription requirement. CAN_TRADE is still required."
      : "يلغي وصول المالك الدائم شرط الاشتراك، مع بقاء استحقاق CAN_TRADE مطلوباً."
    : en
      ? "Account registration requires an active subscription and CAN_TRADE."
      : "يتطلب تسجيل الحساب اشتراكاً نشطاً واستحقاق CAN_TRADE.";

  const programWindowFor = (row: AccountRow) => {
    if (row.venue !== "mt5" || !row.program.trim()) return null;
    if (
      challengePolicies.source === "loading" ||
      challengePrograms.source === "loading"
    ) {
      return { state: "loading" as const };
    }
    if (challengePolicies.source !== "live" || !challengePolicies.data) {
      return { state: "unavailable" as const };
    }

    const registrationDate = row.created_at.slice(0, 10);
    const server = row.venue_server.trim().toLowerCase();
    const binding =
      challengePrograms.source === "live"
        ? challengePrograms.data?.bindings.find(
            (item) =>
              item.account_login === row.venue_login &&
              item.server.trim().toLowerCase() === server,
          )
        : undefined;
    const provider = binding?.provider ?? row.provider;
    const program = binding?.program ?? row.program;
    const candidates = challengePolicies.data.detail.filter((policy) => {
      if (policy.provider !== provider || policy.program !== program) {
        return false;
      }
      const policyServer = policy.server?.trim().toLowerCase() ?? "";
      return !policyServer || policyServer === server;
    });
    const exactServer = candidates.filter(
      (policy) =>
        Boolean(server) && policy.server?.trim().toLowerCase() === server,
    );
    const serverCandidates = exactServer.length
      ? exactServer
      : candidates.filter((policy) => !policy.server?.trim());
    const covering = serverCandidates.filter((policy) => {
      const starts = policy.effective_from?.slice(0, 10);
      const ends = policy.effective_until?.slice(0, 10);
      return (
        (!registrationDate || !starts || starts <= registrationDate) &&
        (!registrationDate || !ends || ends >= registrationDate)
      );
    });
    const versionCandidates = covering.length ? covering : serverCandidates;
    const selected = versionCandidates.sort(
      (left, right) =>
        (right.effective_from ?? "").localeCompare(left.effective_from ?? "") ||
        right.policy_version.localeCompare(left.policy_version),
    )[0];
    if (!selected) return { state: "unmatched" as const };

    const today = new Date();
    const todayDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    const starts = selected.effective_from?.slice(0, 10) ?? "";
    const ends = selected.effective_until?.slice(0, 10) ?? "";
    const state = ends && ends < todayDate
      ? "expired"
      : starts && starts > todayDate
        ? "upcoming"
        : !starts && !ends
          ? "undated"
          : "current";
    return { state, starts, ends };
  };

  const resetWizard = () => {
    setStep(1);
    setSource("mt5");
    setAccountKind("real");
    setCexVenue("binance");
    setHint("");
    setServer("");
    setLogin("");
    setDisplayName("");
    setSecrets({});
    setDiscovery(null);
    setScan(null);
    setApproved(null);
    setDirectRegistration(null);
    setAcknowledge(false);
    setRegistrationMode(ownerOverride ? "direct" : "verify");
    setWizardError(null);
    setWizardNotice(null);
    setChallengeProgram("");
    setChallengePolicyOptionKey("");
    setChallengeEnrollmentSource("");
    setChallengeSetupConfirmed(false);
    setForTradersProductType("");
    setTournamentTemplateId("");
    setForTradersCredentialsSaved(false);
    setForTradersWorkerLaunch(null);
  };

  const applyCandidate = (candidate: OnboardingCandidate) => {
    if (candidate.provider) {
      setHint(candidate.provider);
      if (!isForTradersProvider(candidate.provider)) {
        setForTradersProductType("");
        setTournamentTemplateId("");
      }
      setChallengePolicyOptionKey("");
      setChallengeProgram("");
      setChallengeEnrollmentSource("");
      setChallengeSetupConfirmed(false);
    }
    if (candidate.server) {
      setServer(candidate.server);
      setChallengeSetupConfirmed(false);
    }
    if (source === "cex" && (VENUES as readonly string[]).includes(candidate.venue)) {
      setCexVenue(candidate.venue as Venue);
    }
  };

  const runDiscover = async () => {
    setWizardBusy(true);
    setWizardError(null);
    setWizardNotice(null);
    const res = await api.onboardingDiscover({
      source,
      account_kind: accountKind,
      hint: hint.trim(),
      venue: source === "cex" ? cexVenue : "",
    });
    setWizardBusy(false);
    if (!res.ok) {
      setWizardError(res.error ?? (en ? "Discovery refused" : "رُفض الاكتشاف"));
      return;
    }
    setDiscovery(res.data);
    const prefill = res.data.questions.find((q) => q.field === "server")?.prefill;
    if (prefill && !server) setServer(prefill);
    setStep(2);
  };

  const scanCredentials = (): Record<string, string> => {
    if (source === "mt5") {
      const credentials: Record<string, string> = {
        login: login.trim(),
        server: server.trim(),
      };
      if (!mt5ProbeDisabled) {
        credentials.password = secrets.password ?? "";
      }
      return credentials;
    }
    const out: Record<string, string> = {
      api_key: secrets.api_key ?? "",
      api_secret: secrets.api_secret ?? "",
    };
    if (cexVenue === "okx") out.passphrase = secrets.passphrase ?? "";
    return out;
  };

  const missingScanFields = (): string[] => {
    const missing: string[] = [];
    if (!login.trim()) missing.push("login");
    if (source === "mt5") {
      if (!server.trim()) missing.push("server");
      if (!mt5ProbeDisabled && !secrets.password?.trim()) {
        missing.push("password");
      }
    } else {
      if (!secrets.api_key?.trim()) missing.push("api_key");
      if (!secrets.api_secret?.trim()) missing.push("api_secret");
      if (cexVenue === "okx" && !secrets.passphrase?.trim()) missing.push("passphrase");
    }
    return missing;
  };

  const prepareChallengeProgram = async (): Promise<boolean> => {
    if (accountKind !== "challenge") return true;
    if (source !== "mt5") {
      setWizardError(en ? "Challenge programs require an MT5 account." : "برامج التحدّي تتطلب حساب MT5.");
      return false;
    }

    const provider = hint.trim();
    const program = challengeProgram.trim();
    const serverName = server.trim();
    if (
      !challengeSetupConfirmed ||
      !provider ||
      !program ||
      !serverName ||
      !challengeEnrollmentSource.trim()
    ) {
      setWizardError(
        en
          ? "Confirm the enrollment and provide its source. Register the event policy in Competition Management first."
          : "أكّد التسجيل وأدخل مصدره. سجّل سياسة الفعالية أولاً في إدارة المسابقات.",
      );
      return false;
    }

    const policyList = await api.getChallengePolicies(provider, program);
    if (!policyList.ok || policyList.source !== "live") {
      setWizardError(policyList.error ?? (en ? "Could not read challenge policies." : "تعذّرت قراءة سياسات التحدّي."));
      return false;
    }

    const policyExists = policyList.data.detail.some(
      (row) => (row.server ?? "").trim().toLowerCase() === serverName.toLowerCase(),
    );
    if (!policyExists) {
      setWizardError(
        en
          ? "No policy is registered for this provider, program, and MT5 server. Add a sourced version in Competition Management first."
          : "لا توجد سياسة مسجلة لهذا المزوّد والبرنامج وخادم MT5. أضف إصداراً موثقاً أولاً في إدارة المسابقات.",
      );
      return false;
    }

    const programState = await api.getChallengePrograms();
    if (!programState.ok || programState.source !== "live") {
      setWizardError(programState.error ?? (en ? "Could not read program bindings." : "تعذّرت قراءة روابط البرامج."));
      return false;
    }

    const existingBinding = programState.data.bindings.find(
      (row) =>
        row.account_login.trim() === login.trim() &&
        row.server.trim().toLowerCase() === serverName.toLowerCase(),
    );
    if (existingBinding) {
      if (existingBinding.provider !== provider || existingBinding.program !== program) {
        setWizardError(
          en
            ? "This login and server are already bound to another program. No binding was changed."
            : "هذا الحساب والخادم مرتبطان ببرنامج آخر. لم يتم تغيير الربط.",
        );
        return false;
      }
    }
    // Binding now requires the registered account's id and is applied after the
    // account is created, so pre-scan validation stops here.
    return true;
  };

  const bindChallengeForAccount = async (accountId: string): Promise<boolean> => {
    if (accountKind !== "challenge") return true;
    if (source !== "mt5") return false;
    const provider = hint.trim();
    const program = challengeProgram.trim();
    if (!provider || !program || !challengeEnrollmentSource.trim()) return false;
    const binding = await api.bindChallengeProgram({
      account_id: accountId,
      provider,
      program,
      source: challengeEnrollmentSource.trim(),
    });
    if (!binding.ok || binding.source !== "live") {
      setWizardError(
        binding.error ?? (en ? "Program binding refused." : "رُفض ربط البرنامج."),
      );
      return false;
    }
    return true;
  };

  const runScan = async () => {
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    const missing = missingScanFields();
    if (missing.length > 0) {
      setWizardError(
        en
          ? `Missing: ${missing.join(", ")}`
          : `الناقص: ${missing.join(", ")}`,
      );
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    setWizardNotice(null);
    const challengeReady = await prepareChallengeProgram();
    if (!challengeReady) {
      setWizardBusy(false);
      return;
    }
    const res = await api.onboardingScan({
      source,
      account_kind: accountKind,
      venue: effectiveVenue,
      provider: hint.trim(),
      login: login.trim(),
      server: source === "mt5" ? server.trim() : "",
      display_name: displayName.trim(),
      credentials: scanCredentials(),
      provider_product_type: forTradersProductType,
      tournament_template_id: tournamentTemplateId,
    });
    if (!res.ok) {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Scan refused" : "رُفض الفحص"));
      return;
    }
    if (source === "mt5"
      && res.data.report.kind_basis === "probe:trade_mode=1"
      && accountKind !== "challenge") {
      setWizardBusy(false);
      setAccountKind("challenge");
      setChallengeSetupConfirmed(false);
      setScan(null);
      setStep(2);
      setWizardNotice(
        en
          ? "MT5 reports Contest mode; Challenge was selected. This does not identify a provider or competition, prove enrollment, or supply customized rules. Add the exact sourced policy and enrollment before scanning again."
          : "أبلغ MT5 عن وضع Contest؛ تم اختيار «تحدٍّ». هذا لا يحدد المزوّد أو المسابقة، ولا يثبت التسجيل أو يوفّر الشروط المخصصة. أضف السياسة ومصدر التسجيل المحددين قبل إعادة الفحص.",
      );
      return;
    }
    setScan(res.data);
    setAcknowledge(false);
    const autoRegisterForTraders = Boolean(
      source === "mt5" &&
        isVerifiedForTradersScan(res.data.report) &&
        (
          (
            selectedForTradersProduct?.selection_enabled &&
            res.data.report.identity.provider_product_type === forTradersProductType
          ) ||
          (
            selectedTournamentTemplate?.auto_register_after_verified_scan &&
            res.data.report.identity.tournament_template_id === tournamentTemplateId &&
            res.data.report.account_kind === "demo"
          )
        ),
    );
    if (autoRegisterForTraders) {
      setWizardNotice(
        en
          ? "MT5 verified the For Traders identity and account kind. Registering the account now; this does not save credentials, start a worker, bind an event, create a baseline, or arm trading."
          : "تحقّق MT5 من هوية For Traders ونوع الحساب. يجري تسجيل الحساب الآن؛ لا يحفظ ذلك بيانات الاعتماد أو يشغّل عاملاً أو يربط فعالية أو ينشئ خط أساس أو يفعّل التداول.",
      );
      const approval = await api.onboardingApprove({
        scan_id: res.data.scan_id,
        acknowledge_unverified: false,
        display_name: displayName.trim(),
      });
      if (!approval.ok) {
        setWizardBusy(false);
        setStep(3);
        setWizardError(
          approval.error ??
            (en ? "Automatic registration refused; review the scan." : "رُفض التسجيل التلقائي؛ راجع نتيجة الفحص."),
        );
        return;
      }
      if (!(await bindChallengeForAccount(approval.data.account.account_id))) {
        // Account is registered but binding was refused: show both truths.
        setApproved(approval.data);
        setStep(4);
        setVersion((v) => v + 1);
        setWizardNotice(
          en
            ? "Account registered, but the program binding was refused. Review the binding state before proceeding."
            : "تم تسجيل الحساب، لكن رُفض ربط البرنامج. راجع حالة الربط قبل المتابعة.",
        );
        // bindChallengeForAccount set the refusal as wizardError.
        setWizardBusy(false);
        return;
      }
      setApproved(approval.data);
      setStep(4);
      setVersion((v) => v + 1);
    } else {
      setStep(3);
    }
    setWizardBusy(false);
  };

  const runApprove = async () => {
    if (!scan) return;
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    const res = await api.onboardingApprove({
      scan_id: scan.scan_id,
      acknowledge_unverified: acknowledge,
      display_name: displayName.trim(),
    });
    if (!res.ok) {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Approval refused" : "رُفض الاعتماد"));
      return;
    }
    if (!(await bindChallengeForAccount(res.data.account.account_id))) {
      setApproved(res.data);
      setStep(4);
      setVersion((v) => v + 1);
      setWizardNotice(
        en
          ? "Account registered, but the program binding was refused. Review the binding state before proceeding."
          : "تم تسجيل الحساب، لكن رُفض ربط البرنامج. راجع حالة الربط قبل المتابعة.",
      );
      setWizardBusy(false);
      return;
    }
    setWizardBusy(false);
    setApproved(res.data);
    setStep(4);
    setVersion((v) => v + 1);
  };

  const runDirectRegister = async () => {
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    if (accountKind === "challenge" && !challengeSetupConfirmed) {
      setWizardError(
        en
          ? "Confirm that this login is enrolled in the challenge program and uses its existing binding and policy."
          : "أكّد تسجيل هذا الحساب في برنامج التحدي واستخدام الربط والسياسة المسجلين مسبقاً.",
      );
      return;
    }
    if (!login.trim() || (source === "mt5" && !server.trim())) {
      setWizardError(
        en
          ? "Enter the account login and, for MT5, its server."
          : "أدخل رقم الحساب وخادمه في MT5.",
      );
      return;
    }

    setWizardBusy(true);
    setWizardError(null);
    const res = await api.registerAccount({
      venue: effectiveVenue,
      venue_login: login.trim(),
      venue_server: source === "mt5" ? server.trim() : "",
      account_kind: accountKind,
      provider: hint.trim(),
      provider_product_type: forTradersProductType,
      tournament_template_id: tournamentTemplateId,
      display_name: displayName.trim(),
    });
    if (!res.ok || res.source !== "live") {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Registration refused" : "رُفض التسجيل"));
      return;
    }
    if (!(await bindChallengeForAccount(res.data.account.account_id))) {
      setDirectRegistration(res.data);
      setSecrets({});
      setVersion((v) => v + 1);
      setStep(4);
      setWizardNotice(
        en
          ? "Account registered, but the program binding was refused. Review the binding state before proceeding."
          : "تم تسجيل الحساب، لكن رُفض ربط البرنامج. راجع حالة الربط قبل المتابعة.",
      );
      setWizardBusy(false);
      return;
    }
    setWizardBusy(false);
    setDirectRegistration(res.data);
    setSecrets({});
    setVersion((v) => v + 1);
    setStep(4);
  };

  const vaultPayload = (): Record<string, string> => {
    if (source === "mt5") {
      return { login: login.trim(), password: secrets.password ?? "", server: server.trim() };
    }
    const out: Record<string, string> = {
      api_key: secrets.api_key ?? "",
      api_secret: secrets.api_secret ?? "",
    };
    if (cexVenue === "okx") out.passphrase = secrets.passphrase ?? "";
    return out;
  };

  const finishWizard = async (storeCredentials: boolean) => {
    setWizardError(null);
    if (storeCredentials && source === "mt5" && mt5ProbeDisabled) {
      setWizardError(
        en
          ? "MT5 credential verification is disabled on this deployment. Credentials were not sent or stored; retry after the operator enables the read-only MT5 probe."
          : "التحقق من بيانات MT5 معطّل في هذا النشر. لم تُرسل بيانات الاعتماد أو تُحفظ؛ أعد المحاولة بعد أن يفعّل المشغّل فاحص MT5 للقراءة فقط.",
      );
      return;
    }
    if (storeCredentials && approved?.account?.account_id) {
      setWizardBusy(true);
      const res = await api.setAccountCredentials(
        approved.account.account_id,
        vaultPayload(),
      );
      setWizardBusy(false);
      if (!res.ok) {
        setWizardError(
          res.error ??
            (en
              ? "The account was added, but the credentials were refused. Use Manage to retry."
              : "أُضيف الحساب لكن رُفضت البيانات. استخدم إدارة للمحاولة."),
        );
        return;
      }
    }
    resetWizard();
    setVersion((v) => v + 1);
  };

  const saveAndStartForTradersWorker = async () => {
    if (mt5ProbeDisabled) {
      setWizardError(
        en
          ? "MT5 credential verification is disabled on this deployment."
          : "التحقق من بيانات MT5 معطّل في هذا النشر.",
      );
      return;
    }
    if (
      !approved?.account.account_id ||
      !scan ||
      !isVerifiedForTradersScan(scan.report) ||
      !forTradersProductType ||
      scan.report.identity.provider_product_type !== forTradersProductType
    ) {
      setWizardError(en
        ? "A verified For Traders MT5 scan is required."
        : "يلزم فحص MT5 موثّق لحساب For Traders.");
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    setWizardNotice(null);
    if (!forTradersCredentialsSaved) {
      const saved = await api.setAccountCredentials(
        approved.account.account_id,
        vaultPayload(),
      );
      if (!saved.ok) {
        setWizardBusy(false);
        setWizardError(
          saved.error ??
            (en ? "The account is registered, but credentials were not saved." : "سُجل الحساب لكن لم تُحفظ بيانات الاعتماد."),
        );
        return;
      }
      setForTradersCredentialsSaved(true);
      setSecrets({});
    }

    const runtime = await api.startAccountRuntime(approved.account.account_id);
    setWizardBusy(false);
    if (!runtime.ok) {
      setWizardNotice(
        en
          ? "Credentials are saved. The worker did not start; retry or use Manage to inspect the account."
          : "حُفظت بيانات الاعتماد. لم يبدأ العامل؛ أعد المحاولة أو استخدم إدارة لفحص الحساب.",
      );
      setWizardError(runtime.error ?? (en ? "Worker start refused" : "رُفض تشغيل العامل"));
      return;
    }
    if (!runtime.data.started) {
      setWizardNotice(
        en
          ? "Credentials are saved, but the worker start was not confirmed."
          : "حُفظت بيانات الاعتماد، لكن لم يتأكد بدء العامل.",
      );
      setWizardError(en ? "Worker start was not confirmed." : "لم يتأكد بدء العامل.");
      return;
    }

    const launchState: ForTradersWorkerLaunch =
      runtime.data.process_alive === true
        ? "launched"
        : runtime.data.process_alive === false
          ? "not_alive"
          : "unknown";
    setForTradersWorkerLaunch(launchState);
    setVersion((v) => v + 1);
    setWizardNotice(
      launchState === "launched"
        ? en
          ? "Worker process is alive. Confirm it connects to the intended account before starting any decision desk; trading remains off."
          : "عملية العامل حية. تحقق من اتصالها بالحساب المقصود قبل تشغيل أي مكتب قرارات؛ يظل التداول متوقفاً."
        : launchState === "not_alive"
          ? en
            ? "The worker process is not alive. Inspect its runtime status before any retry; the decision desk and trading remain off."
            : "عملية العامل ليست حية. افحص حالة التشغيل قبل أي إعادة محاولة؛ يظل مكتب القرارات والتداول متوقفين."
          : en
            ? "The worker launch was accepted, but process liveness is unknown. Verify runtime status before starting a decision desk; trading remains off."
            : "قُبل تشغيل العامل لكن حالة العملية غير معروفة. تحقق من حالة التشغيل قبل تشغيل مكتب قرارات؛ يظل التداول متوقفاً.",
    );
  };

  // -- existing account management ---------------------------------------
  const openEditor = (row: AccountRow) => {
    if (openId === row.account_id) {
      setOpenId(null);
      return;
    }
    setOpenId(row.account_id);
    setDraft({});
    setRowError(null);
    setRowNote(null);
  };

  const saveCredentials = async (row: AccountRow) => {
    setRowError(null);
    setRowNote(null);
    if (row.venue === "mt5" && mt5ProbeDisabled) {
      setRowError(
        en
          ? "MT5 credential verification is disabled on this deployment; credentials were not sent."
          : "التحقق من بيانات MT5 معطّل في هذا النشر؛ لم تُرسل بيانات الاعتماد.",
      );
      return;
    }
    const fields = VENUE_FIELDS[(row.venue as Venue)] ?? [];
    const payload: Record<string, string> = {};
    for (const f of fields) {
      const val = draft[f.key];
      if (val !== undefined && val.trim() !== "") payload[f.key] = val.trim();
    }
    if (Object.keys(payload).length === 0) {
      setRowError(en ? "Enter at least one field" : "أدخل حقلاً واحداً على الأقل");
      return;
    }
    setBusy(true);
    const res = await api.setAccountCredentials(row.account_id, payload);
    setBusy(false);
    if (!res.ok) {
      // The backend refuses a partial submission whole, so the message it sends
      // (e.g. "password is required") is the most honest thing to show.
      setRowError(res.error ?? (en ? "Credentials refused" : "رُفضت البيانات"));
      return;
    }
    setDraft({});
    setRowNote(
      res.data?.complete
        ? en ? "All credentials set" : "اكتملت جميع البيانات"
        : en ? `Saved — still missing: ${(res.data?.missing ?? []).join(", ")}` : `حُفظ — الناقص: ${(res.data?.missing ?? []).join(", ")}`,
    );
    setVersion((v) => v + 1);
  };

  const removeAccount = async (row: AccountRow) => {
    setRowError(null);
    setRowNote(null);
    setBusy(true);
    const res = await api.deleteAccount(row.account_id);
    setBusy(false);
    if (!res.ok) {
      setRowError(res.error ?? (en ? "Delete refused" : "رُفض الحذف"));
      return;
    }
    setOpenId(null);
    setVersion((v) => v + 1);
  };

  return (
    <div>
      <PageHeader
        title={en ? "Accounts" : "الحسابات"}
        subtitle={
          en
            ? "Register an account directly as unverified, or use a read-only probe first. Registration never stores credentials, creates a baseline, or arms live trading."
            : "سجّل الحساب مباشرةً كغير متحقق، أو استخدم فحصاً للقراءة فقط أولاً. التسجيل لا يحفظ بيانات الاعتماد ولا ينشئ خط أساس ولا يفعّل التداول الحي."
        }
        lang={lang}
        actions={
          <StateChip
            label={sourceLabel === "live" ? "● LIVE" : sourceLabel === "loading" ? (en ? "● LOADING" : "● تحميل") : en ? "● DOWN" : "● متوقف"}
            color={sourceLabel === "live" ? "#22c55e" : "#f59e0b"}
          />
        }
      />

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: "1rem" }}>
        <Btn
          variant={!competitionView ? "primary" : "ghost"}
          onClick={() => setCompetitionView(false)}
        >
          {en ? "Accounts" : "الحسابات"}
        </Btn>
        <Btn
          variant={competitionView ? "primary" : "ghost"}
          onClick={() => setCompetitionView(true)}
        >
          {en ? "Competition Management" : "إدارة المسابقات"}
        </Btn>
      </div>

      {competitionView ? (
        <ChallengeManager
          lang={lang}
          accounts={rows}
          accountsSource={accounts.source}
          accountsError={accounts.error}
          onChanged={() => setVersion((current) => current + 1)}
        />
      ) : (
      <>
      {/* Smart Account Onboarding wizard */}
      <Card style={{ marginBottom: "1.25rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <SectionLabel lang={lang}>{en ? "SMART ACCOUNT ONBOARDING" : "إضافة حساب ذكية"}</SectionLabel>
          {step !== 1 && (
            <Btn variant="ghost" onClick={resetWizard} disabled={wizardBusy}>
              {en ? "Start over" : "البدء من جديد"}
            </Btn>
          )}
        </div>

        <StepBar step={step} lang={lang} direct={registrationMode === "direct"} />
        {ownerOverride && (
          <div style={{ ...hintStyle(en, lang), color: "#22c55e", marginTop: 10 }}>
            {en
              ? "Permanent owner service access: no subscription renewal is required to add an account. Direct registration leaves it unverified and does not enable trading; CAN_TRADE is still required."
              : "وصول المالك للخدمات دائم: لا يلزم تجديد اشتراك لإضافة حساب. يترك التسجيل المباشر الحساب غير متحقق ولا يفعّل التداول؛ ويظل استحقاق CAN_TRADE مطلوباً."}
          </div>
        )}
        {!canRegister && (
          <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginTop: 10 }}>
            {registrationGateMessage}
          </div>
        )}

        {step === 1 && (
          <div style={{ marginTop: 12 }}>
            <div style={labelStyle}>{en ? "1 · SOURCE" : "١ · المصدر"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              {(["mt5", "cex"] as Source[]).map((s) => (
                <Btn
                  key={s}
                  variant={s === source ? "primary" : "ghost"}
                  onClick={() => {
                    setSource(s);
                    if (s !== "mt5") setForTradersProductType("");
                    if (s !== "mt5") setTournamentTemplateId("");
                    setDiscovery(null);
                    setScan(null);
                    setChallengeSetupConfirmed(false);
                    setWizardNotice(null);
                  }}
                >
                  {en ? SOURCE_LABEL[s].en : SOURCE_LABEL[s].ar}
                </Btn>
              ))}
            </div>

            <div style={labelStyle}>{en ? "2 · ACCOUNT TYPE" : "٢ · نوع الحساب"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              {(["challenge", "real", "demo"] as AccountKind[]).map((k) => (
                <Btn
                  key={k}
                  variant={k === accountKind ? "primary" : "ghost"}
                  onClick={() => {
                    setAccountKind(k);
                    if (k !== "demo") setTournamentTemplateId("");
                    setDiscovery(null);
                    setScan(null);
                    setChallengeSetupConfirmed(false);
                    setWizardNotice(null);
                  }}
                >
                  {en ? KIND_LABEL[k].en : KIND_LABEL[k].ar}
                </Btn>
              ))}
            </div>

            {source === "cex" && (
              <>
                <div style={labelStyle}>{en ? "3 · EXCHANGE" : "٣ · المنصة"}</div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
                  {(["binance", "okx", "bybit"] as Venue[]).map((v) => (
                    <Btn
                      key={v}
                      variant={v === cexVenue ? "primary" : "ghost"}
                      onClick={() => setCexVenue(v)}
                    >
                      {VENUE_LABEL[v]}
                    </Btn>
                  ))}
                </div>
              </>
            )}

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end", marginBottom: 10 }}>
              <Field
                lang={lang}
                label={
                  en
                    ? "provider / firm / exchange name (optional)"
                    : "اسم الوسيط أو شركة التمويل أو المنصة (اختياري)"
                }
                value={hint}
                onChange={(value) => {
                  setHint(value);
                  if (forTradersProductType && !isForTradersProvider(value)) {
                    setForTradersProductType("");
                  }
                  if (tournamentTemplateId && !isForTradersProvider(value)) {
                    setTournamentTemplateId("");
                  }
                  setChallengePolicyOptionKey("");
                  setChallengeProgram("");
                  setChallengeEnrollmentSource("");
                  setChallengeSetupConfirmed(false);
                }}
              />
              <Btn variant="primary" onClick={runDiscover} disabled={wizardBusy}>
                {wizardBusy
                  ? en ? "Searching…" : "جارٍ البحث…"
                  : en ? "Discover provider & server" : "اكتشاف المزوّد والخادم"}
              </Btn>
            </div>

            <div style={hintStyle(en, lang)}>
              {en
                ? "Discovery is read-only and asks for no credential. It searches verified provider/server memory first; you only add what it cannot find."
                : "الاكتشاف للقراءة فقط ولا يطلب أي بيانات اعتماد. يبحث أولاً في ذاكرة المزوّدين والخوادم الموثّقة؛ ولا تضيف إلا ما لا يجده."}
            </div>
          </div>
        )}

        {step === 2 && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip
                label={source === "mt5" ? "MT5" : VENUE_LABEL[cexVenue]}
                color="#38bdf8"
              />
              <StateChip
                label={(en ? KIND_LABEL[accountKind].en : KIND_LABEL[accountKind].ar).toUpperCase()}
                color={KIND_COLOR[accountKind] ?? "#f59e0b"}
              />
              {discovery?.connector && (
                <StateChip
                  label={`${discovery.connector.id} · ${en ? "READ-ONLY" : "للقراءة فقط"}`}
                  color="#a78bfa"
                />
              )}
            </div>

            <div style={labelStyle}>{en ? "REGISTRATION METHOD" : "طريقة التسجيل"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
              <Btn
                variant={registrationMode === "verify" ? "primary" : "ghost"}
                onClick={() => setRegistrationMode("verify")}
              >
                {en ? "Read-only verification" : "تحقق للقراءة فقط"}
              </Btn>
              {canRegister && (
                <Btn
                  variant={registrationMode === "direct" ? "primary" : "ghost"}
                  onClick={() => {
                    setRegistrationMode("direct");
                    setSecrets({});
                    setScan(null);
                  }}
                >
                  {en ? "Direct · unverified" : "مباشر · غير متحقق"}
                </Btn>
              )}
            </div>

            {discovery && discovery.candidates.length > 0 && (
              <div style={{ marginBottom: 12 }}>
                <div style={labelStyle}>{en ? "CANDIDATES" : "المرشّحون"}</div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {discovery.candidates.slice(0, 6).map((c, idx) => (
                    <Btn
                      key={`${c.provider}-${c.server}-${idx}`}
                      variant="ghost"
                      onClick={() => applyCandidate(c)}
                    >
                      {(c.provider || c.venue || "?")}
                      {c.server ? ` · ${c.server}` : ""}
                      {` · ${(en ? CONFIDENCE_LABEL[c.confidence]?.en : CONFIDENCE_LABEL[c.confidence]?.ar) ?? c.confidence}`}
                    </Btn>
                  ))}
                </div>
              </div>
            )}

            {source === "mt5" && (
              <div style={{ marginBottom: 12, padding: 12, border: "1px solid var(--border)", borderRadius: 8 }}>
                <div style={labelStyle}>
                  {en ? "FORTRADERS · MT5 PRODUCT CHANNEL" : "قناة منتجات ForTraders · MT5"}
                </div>
                <label style={{ display: "flex", flexDirection: "column", gap: 5, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "monthly tournament model (optional)" : "نموذج المسابقة الشهرية (اختياري)"}
                  </span>
                  <select
                    value={tournamentTemplateId}
                    disabled={accountKind !== "demo" || tournamentTemplates.length === 0}
                    onChange={(event) => {
                      const templateId = event.target.value;
                      setTournamentTemplateId(templateId);
                      if (templateId) setHint("For Traders");
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 250,
                    }}
                  >
                    <option value="">
                      {tournamentTemplates.length
                        ? (en ? "No tournament template" : "بدون نموذج مسابقة")
                        : (en ? "Template catalog unavailable" : "دليل النماذج غير متاح")}
                    </option>
                    {tournamentTemplates.map((template) => (
                      <option key={template.id} value={template.id}>
                        {en ? template.label_en : template.label_ar}
                      </option>
                    ))}
                  </select>
                </label>
                {accountKind !== "demo" && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 6 }}>
                    {en ? "Select Demo account type to use this template." : "اختر نوع الحساب التجريبي لاستخدام هذا النموذج."}
                  </div>
                )}
                {selectedTournamentTemplate && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 6 }}>
                    {en
                      ? "This versioned template records the monthly MT5 Demo model only. It does not prove event enrollment or fee, import event rules, create an event binding or baseline, or authorize trading."
                      : "يسجل هذا النموذج ذو الإصدار نموذج MT5 التجريبي الشهري فقط. لا يثبت التسجيل في فعالية أو رسومها، ولا يستورد قواعد نسخة، ولا ينشئ ربط فعالية أو خط أساس، ولا يمنح إذن تداول."}
                  </div>
                )}
                <label style={{ display: "flex", flexDirection: "column", gap: 5, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "optional account / tournament product type" : "نوع منتج الحساب / المسابقة (اختياري)"}
                  </span>
                  <select
                    value={forTradersProductType}
                    disabled={forTradersCatalog.source !== "live"}
                    onChange={(event) => {
                      const typeId = event.target.value;
                      setForTradersProductType(typeId);
                      if (typeId && !isForTradersProvider(hint)) {
                        setHint("For Traders");
                      }
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 250,
                    }}
                  >
                    <option value="">
                      {forTradersCatalog.source === "loading"
                        ? (en ? "Loading curated product catalog…" : "جارٍ تحميل دليل المنتجات...")
                        : forTradersCatalog.source !== "live"
                          ? (en ? "Live catalog unavailable" : "الدليل الحي غير متاح")
                          : (en ? "No ForTraders product label" : "بدون تصنيف منتج ForTraders")}
                    </option>
                    {[...new Set(forTradersCatalog.data?.account_types.map((item) => item.group) ?? [])]
                      .map((group) => (
                        <optgroup key={group} label={group}>
                          {forTradersCatalog.data?.account_types
                            .filter((item) => item.group === group)
                            .map((item) => (
                              <option
                                key={item.id}
                                value={item.id}
                                disabled={!item.selection_enabled}
                              >
                                {en ? item.label_en : item.label_ar}
                              </option>
                            ))}
                        </optgroup>
                      ))}
                  </select>
                </label>
                <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                  {en
                    ? `Curated public catalog reviewed ${forTradersCatalog.data?.reviewed_at || "—"}; not a live offer or price feed. This selection is an unverified label only: it does not prove purchase, enrollment, event fee, account kind, policy, or trading permission.`
                    : `دليل عام مُراجع بتاريخ ${forTradersCatalog.data?.reviewed_at || "—"}؛ وليس عروضاً أو أسعاراً مباشرة. هذا الاختيار تصنيف غير متحقق فقط؛ لا يثبت الشراء أو التسجيل أو رسوم الفعالية أو نوع الحساب أو السياسة أو صلاحية التداول.`}
                </div>
                {selectedForTradersProduct && (
                  <div style={{ marginTop: 8, fontSize: "0.7rem" }}>
                    <div>
                      {en ? "Catalog class" : "تصنيف الدليل"}:{" "}
                      {en
                        ? PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].en
                        : PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].ar}
                      {" · "}
                      {en
                        ? selectedForTradersProduct.fee_model_en
                        : selectedForTradersProduct.fee_model_ar}
                      {" · "}
                      {en
                        ? `MT5 status: ${MT5_COMPATIBILITY_LABEL[selectedForTradersProduct.mt5_compatibility]?.en
                          ?? selectedForTradersProduct.mt5_compatibility}`
                        : `حالة MT5: ${MT5_COMPATIBILITY_LABEL[selectedForTradersProduct.mt5_compatibility]?.ar
                          ?? selectedForTradersProduct.mt5_compatibility}`}
                    </div>
                    <a
                      href={selectedForTradersProduct.source_url}
                      target="_blank"
                      rel="noreferrer"
                      style={{ color: "var(--primary)", overflowWrap: "anywhere" }}
                    >
                      {en ? "Open product source" : "فتح مصدر المنتج"}
                    </a>
                  </div>
                )}
                {forTradersProductType && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                    {en
                      ? "For a selected For Traders type, a successful MT5 identity and account-kind check automatically registers the account. Credentials and worker startup remain a separate explicit action; no program is bound and no trading is armed."
                      : "عند اختيار نوع For Traders، يؤدي نجاح تحقق MT5 من الهوية ونوع الحساب إلى تسجيل الحساب تلقائياً. يبقى حفظ الاعتماد وبدء العامل إجراءً صريحاً منفصلاً؛ ولا يُربط برنامج ولا يُفعّل التداول."}
                  </div>
                )}
                {tournamentTemplateId && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                    {en
                      ? "A successful read-only MT5 verification automatically registers this selected monthly-template account. Credential storage and monitoring remain separate explicit actions."
                      : "يؤدي نجاح تحقق MT5 للقراءة فقط إلى تسجيل هذا الحساب المختار وفق النموذج الشهري تلقائياً. يظل حفظ بيانات الاعتماد وبدء المراقبة إجراءين منفصلين وصريحين."}
                  </div>
                )}
              </div>
            )}

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
              {source === "mt5" && (
                <Field
                  lang={lang}
                  label={en ? "MT5 server" : "خادم MT5"}
                  value={server}
                  onChange={(value) => {
                    setServer(value);
                    setChallengeEnrollmentSource("");
                    setChallengeSetupConfirmed(false);
                  }}
                  placeholder={discovery?.questions.find((q) => q.field === "server")?.prefill ?? ""}
                />
              )}
              <Field
                lang={lang}
                label={source === "mt5" ? (en ? "login" : "رقم الحساب") : en ? "account UID" : "معرّف الحساب"}
                value={login}
                onChange={(value) => {
                  setLogin(value);
                  setChallengeEnrollmentSource("");
                  setChallengeSetupConfirmed(false);
                }}
              />
              {source === "mt5" ? (
                registrationMode === "direct" || mt5ProbeDisabled ? null : (
                  <Field
                    lang={lang}
                    label="password"
                    secret
                    value={secrets.password ?? ""}
                    onChange={(v) => setSecrets((s) => ({ ...s, password: v }))}
                  />
                )
              ) : (
                registrationMode === "direct" ? null : (
                  <>
                    <Field
                      lang={lang}
                      label="api_key"
                      value={secrets.api_key ?? ""}
                      onChange={(v) => setSecrets((s) => ({ ...s, api_key: v }))}
                    />
                    <Field
                      lang={lang}
                      label="api_secret"
                      secret
                      value={secrets.api_secret ?? ""}
                      onChange={(v) => setSecrets((s) => ({ ...s, api_secret: v }))}
                    />
                    {cexVenue === "okx" && (
                      <Field
                        lang={lang}
                        label="passphrase"
                        secret
                        value={secrets.passphrase ?? ""}
                        onChange={(v) => setSecrets((s) => ({ ...s, passphrase: v }))}
                      />
                    )}
                  </>
                )
              )}
              <Field
                lang={lang}
                label={en ? "display name (optional)" : "الاسم المعروض (اختياري)"}
                value={displayName}
                onChange={setDisplayName}
              />
            </div>

            {source === "mt5" && accountKind === "challenge" && (
              <div style={{ marginTop: 12, padding: 12, border: "1px solid var(--border)", borderRadius: 8 }}>
                <div style={labelStyle}>
                  {registrationMode === "direct"
                    ? (en ? "REGISTERED COMPETITION POLICY" : "سياسة المسابقة المسجلة")
                    : (en ? "COMPETITION ENROLLMENT" : "تسجيل المسابقة")}
                </div>
                <label style={{ display: "flex", flexDirection: "column", gap: 3, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "registered competition policy option" : "خيار سياسة مسابقة مسجل"}
                  </span>
                  <select
                    value={selectedChallengePolicyOption?.key ?? ""}
                    disabled={challengePolicies.source !== "live" || challengePolicyOptions.length === 0}
                    onChange={(event) => {
                      const option = challengePolicyOptions.find(
                        (row) => row.key === event.target.value,
                      );
                      setChallengePolicyOptionKey(option?.key ?? "");
                      setChallengeSetupConfirmed(false);
                      setChallengeEnrollmentSource("");
                      if (option) {
                        setHint(option.provider);
                        setChallengeProgram(option.program);
                      }
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 150,
                    }}
                  >
                    <option value="">
                      {challengePolicies.source === "loading"
                        ? (en ? "Loading registered policies…" : "جارٍ تحميل السياسات المسجلة…")
                        : challengePolicies.source !== "live"
                          ? (en ? "Live policy registry unavailable" : "سجل السياسات الحي غير متاح")
                          : challengePolicyOptions.length === 0
                            ? (en ? "No matching registered policy" : "لا توجد سياسة مسجلة مطابقة")
                            : (en ? "Choose a registered competition" : "اختر مسابقة مسجلة")}
                    </option>
                    {challengePolicyOptions.map((option) => (
                      <option key={option.key} value={option.key}>
                        {option.provider} · {option.program} ·
                        {" "}{option.server || (en ? "all MT5 servers" : "كل خوادم MT5")} ·
                        {" "}{option.policies.map((policy) => policy.policy_version).join(", ")}
                      </option>
                    ))}
                  </select>
                </label>
                {selectedChallengePolicyOption?.policies.map((policy) => {
                  const drawdown = policy.max_drawdown;
                  const drawdownLabel = drawdown?.status === "known"
                    && typeof drawdown.value === "number"
                    ? `${drawdown.value * 100}%`
                    : drawdown?.status === "not_applicable"
                      ? (en ? "not applicable" : "لا ينطبق")
                      : (en ? "unknown" : "غير معروف");
                  return (
                    <div key={policy.policy_version} style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid var(--border)", fontSize: "0.7rem" }}>
                      <div>
                        {en ? "Version" : "الإصدار"} {policy.policy_version}
                        {" · "}
                        {policy.is_fully_resolved
                          ? (en ? "resolved" : "مكتمل")
                          : (en ? "incomplete · restrictive" : "ناقص · مقيّد")}
                      </div>
                      <div>{en ? "Starting balance" : "رصيد البداية"}: {policy.account_size}</div>
                      <div>{en ? "Maximum drawdown" : "أقصى تراجع"}: {drawdownLabel}</div>
                      <div>
                        {en ? "Window" : "الفترة"}: {policy.effective_from || "—"}
                        {" → "}{policy.effective_until || "—"}
                        {" · "}{policy.window_utc_offset_hours == null
                          ? (en ? "UTC offset unknown" : "إزاحة UTC مجهولة")
                          : `UTC${policy.window_utc_offset_hours >= 0 ? "+" : ""}${policy.window_utc_offset_hours}`}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Size source" : "مصدر الرصيد"}: {policy.account_size_source || (en ? "not recorded" : "غير مسجل")}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Drawdown source" : "مصدر التراجع"}: {drawdown?.source || (en ? "not recorded" : "غير مسجل")}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Window source" : "مصدر الفترة"}: {policy.effective_window_source || (en ? "not recorded" : "غير مسجل")}
                        {" · "}{policy.window_utc_offset_source || (en ? "offset source not recorded" : "مصدر الإزاحة غير مسجل")}
                      </div>
                      {(policy.missing_rules?.length ?? 0) > 0 && (
                        <div style={{ color: "#f59e0b" }}>
                          {en ? "Still unresolved; trading remains restrictive:" : "لا تزال غير محسومة؛ يبقى التداول مقيّداً:"}
                          {" "}{policy.missing_rules?.join(", ")}
                        </div>
                      )}
                    </div>
                  );
                })}
                <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
                  {registrationMode === "direct"
                    ? (en
                      ? "Choose only a policy already recorded for this provider/program. Direct registration uses the existing binding and policy; it does not create, change, or prove either."
                      : "اختر سياسة مسجلة مسبقاً لهذا المزوّد والبرنامج فقط. يستخدم التسجيل المباشر الربط والسياسة القائمين؛ ولا ينشئهما أو يغيّرهما أو يثبت التسجيل.")
                    : (en
                      ? "Choose a registered sourced policy, then provide the enrollment source and confirm. This scan step records only the login/server binding; it creates no baseline and does not enable trading."
                      : "اختر سياسة موثقة مسجلة، ثم أدخل مصدر التسجيل وأكّد الالتحاق. تسجّل خطوة الفحص ربط الدخول والخادم فقط؛ ولا تنشئ خط أساس ولا تفعّل التداول.")}
                </div>
                {registrationMode !== "direct" && (
                  <>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
                      <Field
                        lang={lang}
                        label={en ? "tournament / program" : "البطولة / البرنامج"}
                        value={challengeProgram}
                        onChange={(value) => {
                          setChallengeProgram(value);
                          setChallengePolicyOptionKey("");
                          setChallengeEnrollmentSource("");
                          setChallengeSetupConfirmed(false);
                        }}
                      />
                      <Field
                        lang={lang}
                        label={en ? "account enrollment source" : "مصدر تسجيل الحساب في الفعالية"}
                        value={challengeEnrollmentSource}
                        onChange={(value) => {
                          setChallengeEnrollmentSource(value);
                          setChallengeSetupConfirmed(false);
                        }}
                      />
                    </div>
                    <label style={{ display: "flex", gap: 8, alignItems: "flex-start", marginTop: 10, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                      <input
                        type="checkbox"
                        checked={challengeSetupConfirmed}
                        onChange={(event) => setChallengeSetupConfirmed(event.target.checked)}
                        style={{ marginTop: 2 }}
                      />
                      <span>
                        {en
                          ? `I confirm MT5 login ${login || "—"} on ${server || "this server"} is enrolled in ${challengeProgram || "this competition"}.`
                          : `أؤكد أن حساب MT5 ${login || "—"} على ${server || "هذا الخادم"} مسجل في ${challengeProgram || "هذه المسابقة"}.`}
                      </span>
                    </label>
                  </>
                )}
              </div>
            )}

            {source === "mt5" && accountKind === "challenge" &&
              registrationMode === "direct" && (
                <div style={{ ...hintStyle(en, lang), marginTop: 12 }}>
                  <label style={{ display: "flex", gap: 8, alignItems: "flex-start", fontSize: "0.72rem", fontFamily: ff(lang) }}>
                    <input
                      type="checkbox"
                      checked={challengeSetupConfirmed}
                      onChange={(event) => setChallengeSetupConfirmed(event.target.checked)}
                      style={{ marginTop: 2 }}
                    />
                    <span>
                      {en
                        ? "I understand direct registration requires a previously recorded matching competition binding and policy; it will not create or change them."
                        : "أفهم أن التسجيل المباشر يتطلب ربطاً وسياسة مسجلين مسبقاً للمسابقة؛ ولن ينشئهما أو يغيّرهما."}
                    </span>
                  </label>
                </div>
              )}

            {registrationMode === "direct" ? (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b" }}>
                {en
                  ? "No probe or credentials are used. The account stays explicitly unverified; no baseline or trading authorization is created. Challenge accounts still require a matching binding and in-force policy."
                  : "لن يُجرى فحص ولن تُستخدم بيانات اعتماد. سيظل الحساب غير متحقق صراحةً؛ ولن يُنشأ خط أساس أو تفويض تداول. ما زالت حسابات التحدي تتطلب ربطاً مطابقاً وسياسة سارية."}
              </div>
            ) : source === "mt5" && mt5ProbeDisabled ? (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b" }}>
                {en
                  ? "The MT5 read-only probe is disabled. No password is needed; the account remains explicitly unverified."
                  : "فحص MT5 للقراءة فقط معطّل. لا حاجة لكلمة مرور؛ سيظل الحساب غير مُتحقَّق صراحةً."}
              </div>
            ) : null}

            <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
              {registrationMode === "direct" ? (
                <Btn
                  variant="primary"
                  onClick={runDirectRegister}
                  disabled={wizardBusy || !canRegister}
                >
                  {wizardBusy
                    ? en ? "Registering…" : "جارٍ التسجيل…"
                    : en ? "Register without verification" : "تسجيل دون تحقق"}
                </Btn>
              ) : (
                <Btn
                  variant="primary"
                  onClick={runScan}
                  disabled={wizardBusy || !canRegister}
                >
                  {wizardBusy
                    ? source === "mt5" && mt5ProbeDisabled
                      ? en ? "Preparing…" : "جارٍ الإعداد…"
                      : en ? "Verifying…" : "جارٍ التحقق…"
                    : source === "mt5" && mt5ProbeDisabled
                      ? en ? "Prepare unverified report" : "إعداد تقرير غير متحقق"
                      : forTradersProductType || tournamentTemplateId
                        ? en ? "Verify & add automatically" : "تحقّق وأضف تلقائياً"
                        : en ? "Scan this account" : "فحص هذا الحساب"}
                </Btn>
              )}
              <Btn variant="ghost" onClick={() => setStep(1)} disabled={wizardBusy}>
                {en ? "Back" : "رجوع"}
              </Btn>
            </div>
            <div style={hintStyle(en, lang)}>
              {registrationMode === "direct"
                ? en
                  ? "The direct request sends only venue identity, declared account kind, and display details. It sends no password or API secret."
                  : "يرسل التسجيل المباشر هوية المنصة ونوع الحساب المعلن وبيانات العرض فقط؛ ولا يرسل كلمة مرور أو مفتاح API."
                : source === "mt5" && mt5ProbeDisabled
                ? en
                  ? "No MT5 password is requested or sent. You must acknowledge the unverified report before approval."
                  : "لن تُطلب كلمة مرور MT5 أو تُرسل. يجب الإقرار بالتقرير غير المتحقق قبل الاعتماد."
                : en
                  ? "Credentials are used for this read-only probe only. They are not written to the scan report, and they are not stored until you approve the account and choose to enroll them."
                  : "تُستخدم بيانات الاعتماد لهذا الفحص للقراءة فقط. لا تُكتب في تقرير الفحص، ولا تُحفظ حتى تعتمد الحساب وتختار تسجيلها."}
            </div>
          </div>
        )}

        {step === 3 && scan && (
          <div style={{ marginTop: 12 }}>
            <ScanReport
              scan={scan}
              lang={lang}
              forTradersTypes={forTradersCatalog.data?.account_types ?? []}
            />

            {scan.report.approval.requires_acknowledgement && (
              <label style={{ display: "flex", gap: 8, alignItems: "flex-start", marginTop: 12, fontSize: "0.75rem", fontFamily: ff(lang), color: "#f59e0b" }}>
                <input
                  type="checkbox"
                  checked={acknowledge}
                  onChange={(e) => setAcknowledge(e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <span>
                  {en
                    ? "I understand this account was not fully verified and I approve it anyway. Approval still does not arm live trading."
                    : "أفهم أن هذا الحساب لم يُتحقَّق منه بالكامل وأعتمده رغم ذلك. الاعتماد لا يشغّل التداول الحي."}
                </span>
              </label>
            )}

            <div style={{ display: "flex", gap: 8, marginTop: 14, flexWrap: "wrap" }}>
              <Btn
                variant="primary"
                onClick={runApprove}
                disabled={
                  wizardBusy ||
                  !canRegister ||
                  !scan.report.approval.allowed ||
                  (scan.report.approval.requires_acknowledgement && !acknowledge)
                }
              >
                {wizardBusy
                  ? en ? "Approving…" : "جارٍ الاعتماد…"
                  : en ? "Approve account" : "اعتماد الحساب"}
              </Btn>
              <Btn
                variant="ghost"
                onClick={() => {
                  setScan(null);
                  setStep(2);
                }}
                disabled={wizardBusy}
              >
                {en ? "Scan again" : "إعادة الفحص"}
              </Btn>
            </div>
          </div>
        )}

        {step === 4 && directRegistration && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip
                label={en ? "REGISTERED · UNVERIFIED" : "مُسجّل · غير متحقق"}
                color="#f59e0b"
              />
              <StateChip
                label={en ? "TRADING NOT ARMED" : "التداول غير مُفعّل"}
                color="#38bdf8"
              />
            </div>
            <div style={{ fontFamily: fd(lang), fontSize: "0.9rem", marginBottom: 4 }}>
              {directRegistration.account.display_name ||
                `${VENUE_LABEL[directRegistration.account.venue] ?? directRegistration.account.venue} ${directRegistration.account.venue_login}`}
            </div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
              {directRegistration.account.venue}
              {directRegistration.account.venue_server
                ? ` · ${directRegistration.account.venue_server}`
                : ""}
              {directRegistration.account.program
                ? ` · ${directRegistration.account.program}`
                : ""}
            </div>
            {directRegistration.account.provider_product_type && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                {forTradersCatalog.data?.account_types.find(
                  (item) => item.id === directRegistration.account.provider_product_type,
                )?.[en ? "label_en" : "label_ar"]
                  ?? directRegistration.account.provider_product_type}
              </div>
            )}
            {directRegistration.account.tournament_template_id && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                {tournamentTemplates.find(
                  (template) => template.id === directRegistration.account.tournament_template_id,
                )?.[en ? "label_en" : "label_ar"]
                  ?? directRegistration.account.tournament_template_id}
              </div>
            )}
            <div style={hintStyle(en, lang)}>
              {en
                ? "The account identity was registered as an assertion. No probe, credentials, or baseline were used or created; this did not authorize or start trading. Add credentials separately if permitted, then complete the Risk Governor gates."
                : "سُجلت هوية الحساب كإقرار. لم يُجرَ فحص ولم تُستخدم بيانات اعتماد ولم يُنشأ خط أساس؛ ولم يمنح ذلك تفويضاً أو يشغّل التداول. أضف بيانات الاعتماد بشكل منفصل إن كان مسموحاً، ثم استوفِ بوابات حاكم المخاطر."}
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
              <Btn variant="ghost" onClick={resetWizard}>
                {en ? "Done" : "إنهاء"}
              </Btn>
            </div>
          </div>
        )}

        {step === 4 && approved && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip label={en ? "APPROVED" : "مُعتمد"} color="#22c55e" />
              <StateChip
                label={[
                  (en ? KIND_LABEL[approved.account_kind as AccountKind]?.en : KIND_LABEL[approved.account_kind as AccountKind]?.ar) ??
                    approved.account_kind.toUpperCase(),
                  (en ? VERIFICATION_LABEL[approved.verification]?.en : VERIFICATION_LABEL[approved.verification]?.ar) ??
                    approved.verification.toUpperCase(),
                ].join(" · ")}
                color={KIND_COLOR[approved.account_kind] ?? "#f59e0b"}
              />
              <StateChip label={en ? "TRADING NOT ARMED" : "التداول غير مُفعّل"} color="#38bdf8" />
            </div>
            <div style={{ fontFamily: fd(lang), fontSize: "0.9rem", marginBottom: 4 }}>
              {approved.account.display_name ||
                `${VENUE_LABEL[approved.account.venue] ?? approved.account.venue} ${approved.account.venue_login}`}
            </div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
              {approved.account.venue}
              {approved.account.venue_server ? ` · ${approved.account.venue_server}` : ""}
              {approved.account.program ? ` · ${approved.account.program}` : ""}
            </div>
            {approved.account.provider_product_type && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                {forTradersCatalog.data?.account_types.find(
                  (item) => item.id === approved.account.provider_product_type,
                )?.[en ? "label_en" : "label_ar"]
                  ?? approved.account.provider_product_type}
                {selectedForTradersProduct && (
                  <>
                    {" · "}
                    {en
                      ? PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].en
                      : PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].ar}
                  </>
                )}
                {approved.account.tournament_template_id && (
                  <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                    {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                    {tournamentTemplates.find(
                      (template) => template.id === approved.account.tournament_template_id,
                    )?.[en ? "label_en" : "label_ar"]
                      ?? approved.account.tournament_template_id}
                  </div>
                )}
              </div>
            )}
            <div style={hintStyle(en, lang)}>
              {en
                ? "The account is added. Live trading stays off until its provider/program binding, sourced policy, baseline, and all Risk Governor gates are satisfied. For verified For Traders MT5 accounts, you can explicitly save credentials and start a monitoring worker below; this does not start the decision desk or place trades."
                : "أُضيف الحساب. يبقى التداول الحي متوقفاً حتى استيفاء ربط المزوّد/البرنامج والسياسة الموثقة وخط الأساس وكل بوابات حاكم المخاطر. لحسابات For Traders MT5 الموثقة، يمكنك صراحةً حفظ بيانات الاعتماد وبدء عامل مراقبة أدناه؛ ولا يشغّل ذلك مكتب القرارات أو يرسل أوامر."}
            </div>
            {source === "mt5" && mt5ProbeDisabled && (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginTop: 8 }}>
                {en
                  ? "Credential saving is blocked because the deployment's MT5 verifier is disabled. Credentials are not sent; ask the operator to enable the read-only verifier."
                  : "حفظ بيانات الاعتماد متوقف لأن فاحص MT5 معطّل في هذا النشر. لن تُرسل البيانات؛ اطلب من المشغّل تفعيل الفاحص للقراءة فقط."}
              </div>
            )}
            <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
              {canAutoConnectForTraders ? (
                <>
                  <Btn
                    variant="primary"
                    onClick={saveAndStartForTradersWorker}
                    disabled={wizardBusy || forTradersWorkerLaunch !== null}
                  >
                    {wizardBusy
                      ? en ? "Saving & starting…" : "جارٍ الحفظ والتشغيل…"
                      : forTradersWorkerLaunch
                        ? en ? "Worker start submitted" : "أُرسل طلب بدء العامل"
                        : forTradersCredentialsSaved
                          ? en ? "Retry worker start" : "إعادة محاولة بدء العامل"
                          : en ? "Save credentials & start monitor" : "حفظ البيانات وبدء المراقبة"}
                  </Btn>
                  <Btn
                    variant="ghost"
                    onClick={() => finishWizard(true)}
                    disabled={wizardBusy}
                  >
                    {en ? "Store credentials only" : "حفظ بيانات الاعتماد فقط"}
                  </Btn>
                </>
              ) : (
                <Btn
                  variant="primary"
                  onClick={() => finishWizard(true)}
                  disabled={wizardBusy || (source === "mt5" && mt5ProbeDisabled)}
                >
                  {wizardBusy
                    ? en ? "Storing…" : "جارٍ الحفظ…"
                    : en ? "Store credentials & finish" : "حفظ البيانات والانتهاء"}
                </Btn>
              )}
              <Btn variant="ghost" onClick={() => finishWizard(false)} disabled={wizardBusy}>
                {en ? "Finish without storing" : "الانتهاء دون حفظ"}
              </Btn>
            </div>
            {forTradersWorkerLaunch && (
              <div style={{ ...hintStyle(en, lang), marginTop: 10 }}>
                {forTradersWorkerLaunch === "launched"
                  ? en
                    ? "The worker process is alive; verify its account connection in Manage before starting a decision desk."
                    : "عملية العامل حية؛ تحقق من اتصال الحساب في إدارة قبل تشغيل مكتب القرارات."
                  : forTradersWorkerLaunch === "not_alive"
                    ? en
                      ? "The worker process is not alive. Inspect runtime status in Manage before retrying."
                      : "عملية العامل ليست حية. افحص حالة التشغيل في إدارة قبل إعادة المحاولة."
                    : en
                      ? "The worker start was accepted, but process liveness is unknown. Verify runtime status in Manage."
                      : "قُبل بدء العامل لكن حالة العملية غير معروفة. تحقق من حالة التشغيل في إدارة."}
              </div>
            )}
          </div>
        )}

        {wizardError && (
          <div style={{ marginTop: 10, fontSize: "0.74rem", color: "#f87171", fontFamily: ff(lang) }}>
            {wizardError}
          </div>
        )}
        {wizardNotice && (
          <div style={{ marginTop: 10, fontSize: "0.74rem", color: "#38bdf8", fontFamily: ff(lang) }}>
            {wizardNotice}
          </div>
        )}
      </Card>

      {/* List */}
      {sourceLabel !== "live" && (
        <Card>
          {sourceLabel === "loading" ? (
            <LoadingState lang={lang} label={en ? "Loading accounts…" : "جارٍ تحميل الحسابات…"} />
          ) : (
            <UnreachableState
              lang={lang}
              hint={
                en
                  ? "Your accounts and their credential status are read live. The API could not be reached, so none are shown — nothing is fabricated."
                  : "تُقرأ حساباتك وحالة بياناتها مباشرةً. تعذّر الوصول إلى الواجهة، لذا لا يُعرض أي منها — لا يُختلق شيء."
              }
            />
          )}
        </Card>
      )}

      {sourceLabel === "live" && rows.length === 0 && (
        <EmptyState
          lang={lang}
          title={en ? "No accounts yet" : "لا حسابات بعد"}
          hint={en ? "Use the onboarding flow above to add your first account." : "استخدم تدفّق الإضافة أعلاه لإضافة أول حساب."}
        />
      )}

      {sourceLabel === "live" &&
        rows.map((row) => {
          const creds = row.credentials;
          const complete = creds?.complete ?? false;
          const fields = VENUE_FIELDS[row.venue as Venue] ?? [];
          const open = openId === row.account_id;
          const programWindow = programWindowFor(row);
          return (
            <Card key={row.account_id} style={{ marginBottom: "0.85rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <div>
                  <div style={{ fontFamily: fd(lang), fontWeight: 600, fontSize: "0.95rem" }}>
                    {row.display_name || `${VENUE_LABEL[row.venue] ?? row.venue} ${row.venue_login}`}
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                    {VENUE_LABEL[row.venue] ?? row.venue}
                    {row.venue_login ? ` · ${row.venue_login}` : ""}
                    {row.venue_server ? ` · ${row.venue_server}` : ""}
                    {row.venue_currency ? ` · ${row.venue_currency}` : ""}
                  </div>
                  {(row.provider || row.program) && (
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.64rem", color: "var(--muted-foreground)", marginTop: 2 }}>
                      {row.provider}
                      {row.program ? ` · ${row.program}` : ""}
                    </div>
                  )}
                  {row.provider_product_type && (
                    <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                      {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                      {forTradersCatalog.data?.account_types.find(
                        (item) => item.id === row.provider_product_type,
                      )?.[en ? "label_en" : "label_ar"]
                        ?? row.provider_product_type}
                    </div>
                  )}
                  {row.tournament_template_id && (
                    <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                      {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                      {tournamentTemplates.find(
                        (template) => template.id === row.tournament_template_id,
                      )?.[en ? "label_en" : "label_ar"]
                        ?? row.tournament_template_id}
                    </div>
                  )}
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.62rem", color: "var(--muted-foreground)", marginTop: 2 }}>
                    {row.account_id}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6, alignItems: "flex-start", flexWrap: "wrap" }}>
                  <StateChip
                    label={`${en ? "RECORD" : "السجل"} · ${(row.status || "—").toUpperCase()}`}
                    color={STATUS_COLOR[row.status] ?? "var(--muted-foreground)"}
                  />
                  {row.binding_source?.includes("unverified") && (
                    <StateChip
                      label={en ? "UNVERIFIED" : "غير متحقق"}
                      color="#f59e0b"
                    />
                  )}
                  <StateChip
                    label={
                      complete
                        ? en ? "CREDENTIALS OK" : "البيانات كاملة"
                        : en ? "CREDENTIALS MISSING" : "بيانات ناقصة"
                    }
                    color={complete ? "#22c55e" : "#f59e0b"}
                  />
                  <Btn onClick={() => openEditor(row)}>
                    {open ? (en ? "Close" : "إغلاق") : en ? "Manage" : "إدارة"}
                  </Btn>
                  <Btn
                    variant="ghost"
                    onClick={() =>
                      setLearningOpenId((current) =>
                        current === row.account_id ? null : row.account_id,
                      )
                    }
                  >
                    {learningOpenId === row.account_id
                      ? en ? "Hide learning" : "إخفاء التعلم"
                      : en ? "Learning history" : "سجل التعلم"}
                  </Btn>
                  {row.venue === "mt5" && (
                    <Btn
                      variant="ghost"
                      onClick={() =>
                        setDeskOpenId((current) =>
                          current === row.account_id ? null : row.account_id,
                        )
                      }
                    >
                      {deskOpenId === row.account_id
                        ? en ? "Hide strategy & desk" : "إخفاء الاستراتيجية والمكتب"
                        : en ? "Strategy & desk" : "الاستراتيجية والمكتب"}
                    </Btn>
                  )}
                </div>
              </div>

              {programWindow && (
                <div
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "0.66rem",
                    color:
                      programWindow.state === "expired"
                        ? "#f59e0b"
                        : programWindow.state === "current"
                          ? "#22c55e"
                          : "var(--muted-foreground)",
                    marginTop: 8,
                  }}
                >
                  {en ? "GOVERNANCE PROGRAM PERIOD" : "مدة برنامج الحوكمة"} ·{" "}
                  {programWindow.state === "unavailable"
                    ? en
                      ? "unavailable"
                      : "غير متاحة"
                    : programWindow.state === "loading"
                      ? en
                        ? "loading"
                        : "جارٍ التحميل"
                    : programWindow.state === "unmatched"
                      ? en
                        ? "no matching period for the account registration date"
                        : "لا توجد مدة مطابقة لتاريخ تسجيل الحساب"
                      : programWindow.state === "expired"
                        ? en
                          ? `expired · ended ${programWindow.ends}`
                          : `منتهية · انتهت ${programWindow.ends}`
                        : programWindow.state === "upcoming"
                          ? en
                            ? `starts ${programWindow.starts}${programWindow.ends ? ` · ends ${programWindow.ends}` : ""}`
                            : `تبدأ ${programWindow.starts}${programWindow.ends ? ` · تنتهي ${programWindow.ends}` : ""}`
                          : programWindow.state === "undated"
                            ? en
                              ? "no dates recorded"
                              : "لا توجد تواريخ مسجلة"
                            : en
                              ? `${programWindow.starts || "open"} → ${programWindow.ends || "open"}`
                              : `${programWindow.starts || "مفتوح"} ← ${programWindow.ends || "مفتوح"}`}
                  {en
                    ? " · program timing only; this does not grant service or trading permission"
                    : " · مدة البرنامج فقط؛ ولا تمنح صلاحية خدمة أو تداول"}
                </div>
              )}

              {learningOpenId === row.account_id && (
                <AccountLearningPanel
                  accountId={row.account_id}
                  lang={lang}
                  version={version}
                />
              )}

              {deskOpenId === row.account_id && row.venue === "mt5" && (
                <AccountDecisionDeskPanel
                  accountId={row.account_id}
                  lang={lang}
                  version={version}
                />
              )}

              {!complete && creds && creds.missing.length > 0 && (
                <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#f59e0b", fontFamily: ff(lang) }}>
                  {en ? `Missing: ${creds.missing.join(", ")}` : `الناقص: ${creds.missing.join(", ")}`}
                </div>
              )}

              {open && (
                <div style={{ marginTop: 12, borderTop: "1px solid var(--border)", paddingTop: 12 }}>
                  <SectionLabel lang={lang}>
                    {en ? "CREDENTIALS — STORED IN THE VAULT, NEVER SHOWN BACK" : "بيانات الاعتماد — تُحفظ في الخزنة ولا تُعرض أبداً"}
                  </SectionLabel>
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", marginBottom: 10, fontFamily: ff(lang) }}>
                    {en
                      ? "Enter the full set; a partial submission is refused whole. Values you leave blank keep their current secret."
                      : "أدخل المجموعة كاملةً؛ يُرفض الإدخال الجزئي بالكامل. الحقول الفارغة تُبقي السر الحالي."}
                  </div>
                  {row.venue === "mt5" && mt5ProbeDisabled && (
                    <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginBottom: 10 }}>
                      {en
                        ? "The deployment's read-only MT5 verifier is disabled. Save is blocked here; ask the operator to enable it before entering credentials."
                        : "فاحص MT5 للقراءة فقط معطّل في هذا النشر. تم إيقاف الحفظ هنا؛ اطلب من المشغّل تفعيله قبل إدخال بيانات الاعتماد."}
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    {fields.map((f) => (
                      <Field
                        key={f.key}
                        lang={lang}
                        label={f.key}
                        secret={f.secret}
                        placeholder={creds?.fields?.[f.key] ? (en ? "set" : "مضبوط") : ""}
                        value={draft[f.key] ?? ""}
                        onChange={(val) => setDraft((s) => ({ ...s, [f.key]: val }))}
                      />
                    ))}
                    <Btn
                      variant="primary"
                      onClick={() => saveCredentials(row)}
                      disabled={busy || (row.venue === "mt5" && mt5ProbeDisabled)}
                    >
                      {en ? "Save credentials" : "حفظ البيانات"}
                    </Btn>
                    <Btn variant="danger" onClick={() => removeAccount(row)} disabled={busy}>
                      {en ? "Delete account" : "حذف الحساب"}
                    </Btn>
                  </div>
                  {rowError && (
                    <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang) }}>{rowError}</div>
                  )}
                  {rowNote && (
                    <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#22c55e", fontFamily: ff(lang) }}>{rowNote}</div>
                  )}
                </div>
              )}
            </Card>
          );
        })}
      </>
      )}
    </div>
  );
}

function AccountDecisionDeskPanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [selectedStrategy, setSelectedStrategy] = useState("");
  const [symbolsInput, setSymbolsInput] = useState("");
  const [timeframe, setTimeframe] = useState("M15");
  const [intervalInput, setIntervalInput] = useState("30");
  const [deskPaper, setDeskPaper] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const desk = useData(
    () => api.getAccountDecisionDesk(accountId),
    version + refreshVersion,
  );
  const strategyState = useData(() => api.getStrategies(), version);

  const bindings = desk.data?.bindings.bindings ?? [];
  const bindableStrategies =
    strategyState.source === "live"
      ? (strategyState.data ?? []).filter((strategy) =>
          ["validated", "paper", "production"].includes(strategy.stage),
        )
      : [];
  const selected = bindableStrategies.find(
    (strategy) => strategy.id === selectedStrategy,
  );
  const selectedAlreadyEnabled = Boolean(
    selected &&
      bindings.some(
        (binding) =>
          binding.strategy_id === selected.id &&
          binding.status === "enabled" &&
          (!selected.variantHash ||
            binding.variant_hash === selected.variantHash),
      ),
  );
  const worker = desk.data?.worker;
  const workerReady = worker?.connected === true;
  const workerStartable =
    worker?.known_connection === false ||
    worker?.process_alive === false ||
    (worker?.known_connection === true &&
      worker.pid == null &&
      worker.status === "disconnected");
  const hasEnabledBinding =
    strategyState.source === "live" &&
    bindings.some((binding) => {
      if (
        binding.status !== "enabled" ||
        !binding.in_registry ||
        !["validated", "paper", "production"].includes(
          binding.registry_stage ?? "",
        )
      ) {
        return false;
      }
      const current = strategyState.data?.find(
        (strategy) => strategy.id === binding.strategy_id,
      );
      return Boolean(
        current &&
          ["validated", "paper", "production"].includes(current.stage) &&
          (!current.variantHash ||
            current.variantHash === binding.variant_hash),
      );
    });
  const interval = Number(intervalInput);
  const symbols = symbolsInput
    .split(",")
    .map((symbol) => symbol.trim())
    .filter(Boolean);

  async function mutate<T>(
    key: string,
    request: () => Promise<{
      ok: boolean;
      data: T;
      source: "live" | "mock";
      error?: string;
    }>,
    success: string,
  ): Promise<T | null> {
    setBusy(key);
    setActionError(null);
    setActionNote(null);
    try {
      const result = await request();
      if (!result.ok || result.source !== "live") {
        setActionError(
          result.error ??
            (en ? "The API did not confirm the action." : "لم تؤكد الواجهة تنفيذ الإجراء."),
        );
        return null;
      }
      setActionNote(success);
      setRefreshVersion((current) => current + 1);
      return result.data;
    } catch (error) {
      setActionError(String(error));
      return null;
    } finally {
      setBusy(null);
    }
  }

  async function bindSelectedStrategy() {
    if (!selected || selectedAlreadyEnabled) return;
    await mutate(
      "bind",
      () => api.bindAccountStrategy(accountId, selected.id),
      en ? "Current registry version bound to this account." : "رُبط إصدار السجل الحالي بهذا الحساب.",
    );
  }

  async function startWorker() {
    if (!desk.data || desk.data.running || !workerStartable) return;
    const confirmed = window.confirm(
      en
        ? "Start a separate worker for this account using its stored MT5 credentials? This attaches to the account terminal but does not start the decision desk or submit an order. The worker may serve later governed decisions; the Risk Governor remains authoritative."
        : "هل تريد تشغيل عامل منفصل لهذا الحساب باستخدام بيانات MT5 المحفوظة؟ سيتصل العامل بطرفية الحساب، لكنه لن يشغّل مكتب القرارات أو يرسل أمراً. قد يخدم العامل قرارات محكومة لاحقاً، ويظل حاكم المخاطر صاحب القرار.",
    );
    if (!confirmed) return;
    const result = await mutate(
      "worker-start",
      () => api.startAccountRuntime(accountId),
      en
        ? "Worker process launched. Verify that it connects before starting the decision desk."
        : "بدأت عملية العامل. تحقّق من اتصاله قبل تشغيل مكتب القرارات.",
    );
    if (
      result &&
      (result.account_id !== accountId ||
        result.started !== true ||
        result.process_alive !== true ||
        result.is_authorisation !== false ||
        result.trade_authority !== "risk/governor.py")
    ) {
      setActionError(
        en
          ? "The API response did not confirm this account's live worker and authority. Check the worker status and logs before proceeding."
          : "لم تؤكد استجابة الواجهة العامل الحي لهذا الحساب وحدود الصلاحية. تحقّق من حالة العامل وسجلاته قبل المتابعة.",
      );
      setActionNote(null);
    }
  }

  async function stopWorker() {
    if (!worker || desk.data?.running) return;
    const confirmed = window.confirm(
      en
        ? "Stop this account's worker process? Open broker positions are not closed by this action. The decision desk must already be stopped."
        : "إيقاف عملية عامل هذا الحساب؟ لن تُغلق مراكز الوسيط المفتوحة بهذا الإجراء. يجب إيقاف مكتب القرارات أولاً.",
    );
    if (!confirmed) return;
    const result = await mutate(
      "worker-stop",
      () => api.stopAccountRuntime(accountId),
      en
        ? "Account worker stopped. Open positions were not closed."
        : "أُوقف عامل الحساب. لم تُغلق المراكز المفتوحة.",
    );
    if (
      result &&
      (result.account_id !== accountId ||
        result.stopped !== true ||
        (result.forgot_pid !== null &&
          result.process_alive_after !== false) ||
        result.is_authorisation !== false ||
        result.trade_authority !== "risk/governor.py")
    ) {
      setActionError(
        en
          ? "The API did not confirm that this account worker exited. Check runtime status before proceeding."
          : "لم تؤكد الواجهة خروج عامل هذا الحساب. تحقّق من حالة التشغيل قبل المتابعة.",
      );
      setActionNote(null);
    }
  }

  async function removeBinding(binding: (typeof bindings)[number]) {
    const confirmed = window.confirm(
      en
        ? `Remove ${binding.strategy_id} from this account? This changes the account's strategy selection.`
        : `إزالة ${binding.strategy_id} من هذا الحساب؟ سيغيّر ذلك اختيار استراتيجيات الحساب.`,
    );
    if (!confirmed) return;
    await mutate(
      `unbind:${binding.strategy_id}`,
      () =>
        api.unbindAccountStrategy(
          accountId,
          binding.strategy_id,
          binding.variant_hash,
        ),
      en ? "Account strategy binding removed." : "أُزيل ربط الاستراتيجية بالحساب.",
    );
  }

  async function startDesk() {
    if (
      !desk.data ||
      desk.data.running ||
      !workerReady ||
      !hasEnabledBinding ||
      symbols.length === 0 ||
      !timeframe.trim() ||
      !Number.isFinite(interval) ||
      interval <= 0
    ) {
      setActionError(
        en
          ? "A live worker, an enabled binding, symbols, a timeframe, and a positive interval are required."
          : "يلزم عامل حي وربط مفعّل ورموز وإطار زمني وفترة موجبة.",
      );
      return;
    }
    const confirmed = window.confirm(
      deskPaper
        ? en
          ? "Start this account desk in paper-only mode? It will not construct a live venue order or flip MT5_LIVE_TRADING."
          : "تشغيل مكتب الحساب في وضع الورق فقط؟ لن ينشئ أمر سوق حياً ولا يغيّر MT5_LIVE_TRADING."
        : en
          ? "Starting live mode is operational. If the live rail is armed and every server gate passes, it may reach governed live execution. The Risk Governor remains authoritative. Continue?"
          : "تشغيل الوضع الحي إجراء تشغيلي. إذا كان مسار التداول الحي مفعّلاً واجتازت بوابات الخادم، فقد يصل إلى تنفيذ حي محكوم. يظل حاكم المخاطر صاحب القرار. هل تريد المتابعة؟",
    );
    if (!confirmed) return;
    const result = await mutate(
      "start",
      () =>
        api.startAccountDecisionDesk(accountId, {
          symbols,
          timeframe: timeframe.trim(),
          interval,
          paper: deskPaper,
        }),
      en ? "Account decision desk started." : "بدأ مكتب قرارات الحساب.",
    );
    if (result && !result.running) {
      setActionError(
        en
          ? "The API responded, but the desk is not running."
          : "استجابت الواجهة، لكن مكتب الحساب ليس قيد التشغيل.",
      );
      setActionNote(null);
    }
  }

  async function stopDesk() {
    if (!desk.data?.running) return;
    const confirmed = window.confirm(
      en
        ? "Stop this account's decision loop? Open positions are not closed by this action."
        : "إيقاف حلقة قرارات هذا الحساب؟ لن يُغلق هذا الإجراء المراكز المفتوحة.",
    );
    if (!confirmed) return;
    const result = await mutate(
      "stop",
      () => api.stopAccountDecisionDesk(accountId),
      en ? "Account decision desk stopped; open positions were not closed." : "أُوقف مكتب الحساب؛ ولم تُغلق المراكز المفتوحة.",
    );
    if (result?.running) {
      setActionError(
        en
          ? "The API responded, but the desk still reports running."
          : "استجابت الواجهة، لكن المكتب ما زال يبلّغ عن التشغيل.",
      );
      setActionNote(null);
    }
  }

  const statusLabel = (status: AccountDecisionDeskView["status"]) => {
    if (status === "running") return en ? "RUNNING" : "يعمل";
    if (status === "stopped") return en ? "STOPPED" : "متوقف";
    return en ? "NOT STARTED" : "لم يبدأ";
  };
  const workerLabel =
    worker?.connected === true
      ? en
        ? "Connected"
        : "متصل"
      : worker?.connected === false
        ? en
          ? "Worker is running; terminal is not attached"
          : "العامل يعمل؛ الطرفية غير متصلة"
        : worker?.health_error
          ? en
            ? "Worker health check failed"
            : "فشل فحص صحة العامل"
          : worker?.process_alive === true
            ? en
              ? "Process alive; terminal attachment not confirmed"
              : "العملية حية؛ لم يُؤكّد اتصال الطرفية"
            : worker?.process_alive === false
              ? en
                ? "Worker process is not alive"
                : "عملية العامل غير حيّة"
              : worker?.known_connection === true &&
                  worker.pid == null &&
                  worker.status === "disconnected"
                ? en
                  ? "No worker process is recorded"
                  : "لا توجد عملية عامل مسجّلة"
                : worker?.known_connection === false
                  ? en
                    ? "No worker runtime is recorded"
                    : "لا يوجد تشغيل عامل مسجّل"
                  : en
                    ? "Worker state unavailable"
                    : "حالة العامل غير متاحة";

  return (
    <div
      style={{
        marginTop: 12,
        borderTop: "1px solid var(--border)",
        paddingTop: 12,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
          marginBottom: 8,
        }}
      >
        <SectionLabel lang={lang}>
          {en ? "STRATEGY & ACCOUNT DECISION DESK" : "الاستراتيجية ومكتب قرارات الحساب"}
        </SectionLabel>
        <StateChip
          label={
            desk.source === "live" && desk.data
              ? statusLabel(desk.data.status)
              : desk.source === "loading"
                ? en ? "LOADING" : "جارٍ التحميل"
                : en ? "UNAVAILABLE" : "غير متاح"
          }
          color={
            desk.source === "live" && desk.data?.running
              ? "#22c55e"
              : desk.source === "live"
                ? "#f59e0b"
                : "var(--muted-foreground)"
          }
        />
      </div>
      <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
        {en
          ? "Bindings select an eligible research version; they do not authorize trades. Starting the desk is operational and the server rechecks all account, worker, entitlement, challenge, policy, and Risk Governor gates. The worker runtime is a separate rail."
          : "تختار الروابط إصداراً بحثياً مؤهلاً ولا تمنح صلاحية التداول. تشغيل المكتب إجراء تشغيلي، ويعيد الخادم فحص الحساب والعامل والاستحقاقات والتحدي والسياسة وبوابات حاكم المخاطر. تشغيل العامل مسار منفصل."}
      </div>

      {desk.source === "loading" ? (
        <LoadingState
          label={en ? "Reading account desk…" : "جارٍ قراءة مكتب الحساب…"}
          lang={lang}
        />
      ) : desk.source !== "live" || !desk.data ? (
        <ErrorState
          title={en ? "Account desk unavailable" : "مكتب الحساب غير متاح"}
          hint={
            desk.error ??
            (en
              ? "The owner-scoped decision-desk route could not be read."
              : "تعذّرت قراءة مسار مكتب الحساب المقيّد بالمالك.")
          }
          lang={lang}
        />
      ) : (
        <>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 8,
              marginBottom: 10,
              fontSize: "0.7rem",
              color: "var(--muted-foreground)",
              fontFamily: ff(lang),
            }}
          >
            <span>
              {en ? "Worker" : "العامل"}: {workerLabel}
              {worker?.port ? ` · ${worker.port}` : ""}
            </span>
            <span>
              {en ? "Cycles" : "الدورات"}: {desk.data.cycles}
            </span>
            <span>
              {en ? "Open positions" : "المراكز المفتوحة"}:{" "}
              {desk.data.positions_open ?? "—"}
            </span>
            {desk.data.running && (
              <span>
                {desk.data.symbols.join(", ") || "—"} · {desk.data.timeframe || "—"}
              </span>
            )}
          </div>
          {desk.data.last_error && (
            <div
              role="alert"
              style={{
                color: "#f59e0b",
                fontSize: "0.72rem",
                marginBottom: 8,
                fontFamily: ff(lang),
              }}
            >
              {en ? "Desk / worker issue: " : "مشكلة في المكتب / العامل: "}
              {desk.data.last_error}
            </div>
          )}

          <div style={{ marginBottom: 12, padding: "10px", border: "1px solid var(--border)", borderRadius: 6 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <SectionLabel lang={lang}>
                {en ? "MT5 LIVE READINESS" : "جاهزية تداول MT5 الحي"}
              </SectionLabel>
              <StateChip
                label={
                  desk.data.execution_readiness.status === "LIVE"
                    ? (en ? "LIVE" : "مباشر")
                    : (en ? "BLOCKED" : "محجوب")
                }
                color={desk.data.execution_readiness.ready
                  ? toneColors.ok
                  : toneColors.danger}
              />
            </div>
            {desk.data.execution_readiness.blockers.length === 0 ? (
              <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)" }}>
                {en ? "No readiness blocker is reported." : "لا توجد عوائق جاهزية معلن عنها."}
              </div>
            ) : (
              <div style={{ display: "grid", gap: 6, fontSize: "0.72rem", color: "var(--muted-foreground)" }}>
                {desk.data.execution_readiness.blockers.map((blocker) => (
                  <div key={blocker.code}>
                    <strong>{blocker.code}</strong>
                    {blocker.detail ? ` — ${blocker.detail}` : ""}
                    {blocker.missing_rules?.length
                      ? `: ${blocker.missing_rules.join(", ")}`
                      : ""}
                    {typeof blocker.enabled_binding_count === "number"
                      ? ` (${en ? "enabled" : "مفعّلة"} ${blocker.enabled_binding_count}`
                      : ""}
                    {typeof blocker.paper_stage_count === "number"
                      ? `, ${en ? "paper" : "ورقي"} ${blocker.paper_stage_count})`
                      : typeof blocker.enabled_binding_count === "number"
                        ? ")"
                        : ""}
                  </div>
                ))}
              </div>
            )}
          </div>

          <AccountGovernancePanel
            accountId={accountId}
            lang={lang}
            version={version + refreshVersion}
          />

          <div style={{ marginBottom: 12 }}>
            <SectionLabel lang={lang}>
              {en ? "ACCOUNT BINDINGS" : "روابط الحساب"}
            </SectionLabel>
            {bindings.length === 0 ? (
              <EmptyState
                title={en ? "No strategies are bound" : "لا توجد استراتيجيات مرتبطة"}
                hint={
                  en
                    ? "Only registry strategies at validated, paper, or production stage may be bound."
                    : "لا يُربط إلا ما بلغ مرحلة validated أو paper أو production في السجل."
                }
                lang={lang}
              />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {bindings.map((binding) => (
                  <div
                    key={`${binding.strategy_id}:${binding.variant_hash}`}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      padding: "0.5rem 0.6rem",
                      fontSize: "0.7rem",
                      fontFamily: ff(lang),
                    }}
                  >
                    <span>
                      {binding.strategy_id} · {binding.status.toUpperCase()} ·{" "}
                      {binding.registry_stage ?? (en ? "unknown stage" : "مرحلة غير معروفة")}
                      {!binding.in_registry
                        ? en ? " · missing from registry" : " · غير موجودة في السجل"
                        : ""}
                      {binding.variant_hash
                        ? ` · ${binding.variant_hash.slice(0, 12)}`
                        : ""}
                    </span>
                    <Btn
                      variant="danger"
                      disabled={busy !== null}
                      onClick={() => removeBinding(binding)}
                    >
                      {en ? "Remove binding" : "إزالة الربط"}
                    </Btn>
                  </div>
                ))}
              </div>
            )}

            {strategyState.source === "loading" ? (
              <LoadingState
                label={en ? "Reading the live strategy registry…" : "جارٍ قراءة سجل الاستراتيجيات الحي…"}
                lang={lang}
              />
            ) : strategyState.source !== "live" ? (
              <ErrorState
                title={en ? "Strategy registry unavailable" : "سجل الاستراتيجيات غير متاح"}
                hint={
                  strategyState.error ??
                  (en
                    ? "Eligible strategies cannot be offered without the live registry."
                    : "لا يمكن عرض استراتيجيات مؤهلة دون السجل الحي.")
                }
                lang={lang}
              />
            ) : bindableStrategies.length === 0 ? (
              <EmptyState
                title={en ? "No bindable strategy versions" : "لا توجد إصدارات قابلة للربط"}
                hint={en ? "Source: live /strategies registry." : "المصدر: سجل /strategies الحي."}
                lang={lang}
              />
            ) : (
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  alignItems: "center",
                  flexWrap: "wrap",
                  marginTop: 8,
                }}
              >
                <label
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                    color: "var(--muted-foreground)",
                    fontSize: "0.68rem",
                    fontFamily: ff(lang),
                  }}
                >
                  {en ? "Validated strategy version" : "إصدار استراتيجية مُتحقق"}
                  <select
                    aria-label={en ? "Validated strategy version" : "إصدار استراتيجية مُتحقق"}
                    value={selectedStrategy}
                    onChange={(event) => setSelectedStrategy(event.target.value)}
                    style={{
                      minWidth: 240,
                      color: "var(--foreground)",
                      background: "var(--background)",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      padding: "0.45rem 0.55rem",
                    }}
                  >
                    <option value="">
                      {en ? "Select from live registry" : "اختر من السجل الحي"}
                    </option>
                    {bindableStrategies.map((strategy) => (
                      <option
                        key={`${strategy.id}:${strategy.variantHash ?? ""}`}
                        value={strategy.id}
                      >
                        {strategy.name} · {strategy.stage} ·{" "}
                        {strategy.id.slice(0, 8)} ·{" "}
                        {strategy.variantHash?.slice(0, 12) ??
                          (en ? "unversioned" : "بلا بصمة إصدار")}
                      </option>
                    ))}
                  </select>
                </label>
                <Btn
                  variant="primary"
                  disabled={
                    busy !== null ||
                    !selected ||
                    selectedAlreadyEnabled ||
                    strategyState.source !== "live"
                  }
                  onClick={bindSelectedStrategy}
                >
                  {busy === "bind"
                    ? en ? "Binding…" : "جارٍ الربط…"
                    : selectedAlreadyEnabled
                      ? en ? "Current version already bound" : "الإصدار الحالي مرتبط"
                      : en ? "Bind current version" : "ربط الإصدار الحالي"}
                </Btn>
              </div>
            )}
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border)",
              paddingTop: 10,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <SectionLabel lang={lang}>
              {en ? "DECISION DESK" : "مكتب القرارات"}
            </SectionLabel>
            {!workerReady && !desk.data.running && (
              <>
                <div
                  role="status"
                  style={{
                    color: "#f59e0b",
                    fontSize: "0.72rem",
                    fontFamily: ff(lang),
                  }}
                >
                  {workerStartable
                    ? en
                      ? "The account worker is separate from the decision desk. Start it with stored MT5 credentials, then verify its connection before starting the desk."
                      : "عامل الحساب منفصل عن مكتب القرارات. شغّله ببيانات MT5 المحفوظة، ثم تحقّق من اتصاله قبل تشغيل المكتب."
                    : en
                      ? "Worker status is unavailable or ambiguous. The start control stays disabled until the runtime status is clear."
                      : "حالة العامل غير متاحة أو ملتبسة. سيظل التشغيل معطلاً حتى تتضح حالة التشغيل."}
                </div>
                <Btn
                  variant="primary"
                  disabled={busy !== null || !workerStartable}
                  onClick={startWorker}
                >
                  {busy === "worker-start"
                    ? en ? "Starting worker…" : "جارٍ تشغيل العامل…"
                    : en ? "Start account worker" : "تشغيل عامل الحساب"}
                </Btn>
              </>
            )}
            {worker?.known_connection === true &&
              (worker.pid != null || worker.port != null) && (
                <Btn
                  variant="danger"
                  disabled={busy !== null || desk.data.running}
                  onClick={stopWorker}
                >
                  {busy === "worker-stop"
                    ? en ? "Stopping worker…" : "جارٍ إيقاف العامل…"
                    : en ? "Stop account worker" : "إيقاف عامل الحساب"}
                </Btn>
              )}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Symbols (comma-separated)" : "الرموز (افصل بينها بفواصل)"}
                <input
                  aria-label={en ? "Symbols (comma-separated)" : "الرموز (افصل بينها بفواصل)"}
                  value={symbolsInput}
                  onChange={(event) => setSymbolsInput(event.target.value)}
                  placeholder={en ? "e.g. a registered symbol" : "مثال: رمز مسجّل"}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                  }}
                />
              </label>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Timeframe" : "الإطار الزمني"}
                <input
                  aria-label={en ? "Timeframe" : "الإطار الزمني"}
                  value={timeframe}
                  onChange={(event) => setTimeframe(event.target.value)}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                  }}
                />
              </label>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Cycle interval (seconds)" : "فترة الدورة (ثوانٍ)"}
                <input
                  aria-label={en ? "Cycle interval (seconds)" : "فترة الدورة (ثوانٍ)"}
                  type="number"
                  min="1"
                  step="1"
                  value={intervalInput}
                  onChange={(event) => setIntervalInput(event.target.value)}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                    width: 130,
                  }}
                />
              </label>
              <label style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                marginBottom: 8,
                fontSize: "0.72rem",
                color: "var(--muted-foreground)",
              }}>
                <input
                  type="checkbox"
                  checked={deskPaper}
                  onChange={(event) => setDeskPaper(event.target.checked)}
                />
                {en
                  ? "Paper-only desk (no live venue orders)"
                  : "مكتب ورقي فقط (لا أوامر سوق حية)"}
              </label>
              <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                <Btn
                  variant="primary"
                  disabled={
                    busy !== null ||
                    desk.data.running ||
                    !workerReady ||
                    !hasEnabledBinding ||
                    symbols.length === 0 ||
                    !timeframe.trim() ||
                    !Number.isFinite(interval) ||
                    interval <= 0
                  }
                  onClick={startDesk}
                >
                  {busy === "start"
                    ? en ? "Starting…" : "جارٍ التشغيل…"
                    : en ? "Start decision desk" : "تشغيل مكتب القرارات"}
                </Btn>
                <Btn
                  variant="danger"
                  disabled={busy !== null || !desk.data.running}
                  onClick={stopDesk}
                >
                  {busy === "stop"
                    ? en ? "Stopping…" : "جارٍ الإيقاف…"
                    : en ? "Stop decision desk" : "إيقاف مكتب القرارات"}
                </Btn>
              </div>
            </div>
          </div>
        </>
      )}
      {actionError && (
        <div
          role="alert"
          style={{
            color: "#f87171",
            fontSize: "0.72rem",
            marginTop: 8,
            fontFamily: ff(lang),
          }}
        >
          {actionError}
        </div>
      )}
      {actionNote && (
        <div
          role="status"
          style={{
            color: "#22c55e",
            fontSize: "0.72rem",
            marginTop: 8,
            fontFamily: ff(lang),
          }}
        >
          {actionNote}
        </div>
      )}
    </div>
  );
}

function AccountGovernancePanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [riskDraft, setRiskDraft] = useState<AccountRiskPolicyLimits | null>(null);
  const risk = useData(
    () => api.getAccountRiskPolicy(accountId),
    version + refreshVersion,
  );
  const authorization = useData(
    () => api.getAccountLiveAuthorization(accountId),
    version + refreshVersion,
  );

  useEffect(() => {
    if (risk.source === "live" && risk.data) {
      setRiskDraft(risk.data.policy);
    }
  }, [risk.data, risk.source]);

  const numericFields: {
    key: Exclude<keyof AccountRiskPolicyLimits, "require_stop_loss">;
    label: { en: string; ar: string };
  }[] = [
    { key: "max_risk_per_trade", label: { en: "Max risk per trade", ar: "أقصى مخاطر للصفقة" } },
    { key: "max_daily_loss", label: { en: "Max daily loss", ar: "أقصى خسارة يومية" } },
    { key: "max_drawdown", label: { en: "Max drawdown", ar: "أقصى تراجع" } },
    { key: "max_open_positions", label: { en: "Max open positions", ar: "أقصى مراكز مفتوحة" } },
    { key: "max_leverage", label: { en: "Max leverage", ar: "أقصى رافعة" } },
  ];

  async function mutate<T>(
    request: () => Promise<{
      ok: boolean;
      data: T;
      source: "live" | "mock";
      error?: string;
    }>,
    success: string,
  ): Promise<T | null> {
    setBusy("action");
    setActionError(null);
    setActionNote(null);
    try {
      const result = await request();
      if (!result.ok || result.source !== "live") {
        setActionError(
          result.error ??
            (en ? "The API did not confirm the action." : "لم تؤكد الواجهة تنفيذ الإجراء."),
        );
        return null;
      }
      setActionNote(success);
      setRefreshVersion((current) => current + 1);
      return result.data;
    } catch (error) {
      setActionError(String(error));
      return null;
    } finally {
      setBusy(null);
    }
  }

  function changedRiskPolicy(): Partial<AccountRiskPolicyLimits> {
    if (!risk.data || !riskDraft) return {};
    const changed: Partial<AccountRiskPolicyLimits> = {};
    if (riskDraft.max_risk_per_trade !== risk.data.policy.max_risk_per_trade)
      changed.max_risk_per_trade = riskDraft.max_risk_per_trade;
    if (riskDraft.max_daily_loss !== risk.data.policy.max_daily_loss)
      changed.max_daily_loss = riskDraft.max_daily_loss;
    if (riskDraft.max_drawdown !== risk.data.policy.max_drawdown)
      changed.max_drawdown = riskDraft.max_drawdown;
    if (riskDraft.max_open_positions !== risk.data.policy.max_open_positions)
      changed.max_open_positions = riskDraft.max_open_positions;
    if (riskDraft.max_leverage !== risk.data.policy.max_leverage)
      changed.max_leverage = riskDraft.max_leverage;
    if (riskDraft.require_stop_loss !== risk.data.policy.require_stop_loss)
      changed.require_stop_loss = riskDraft.require_stop_loss;
    return changed;
  }

  async function saveRiskPolicy() {
    const changes = changedRiskPolicy();
    if (Object.keys(changes).length === 0) return;
    const result = await mutate(
      () => api.updateAccountRiskPolicy(accountId, changes),
      en
        ? "Account risk limits updated. The Risk Governor still controls every execution."
        : "حُدّثت حدود مخاطر الحساب. يظل حاكم المخاطر متحكماً في كل تنفيذ.",
    );
    if (
      result &&
      (result.account_id !== accountId ||
        result.is_authorisation !== false ||
        result.authoritative_body !== "risk/governor.py")
    ) {
      setActionError(
        en
          ? "The API response did not confirm the account risk profile."
          : "لم تؤكد استجابة الواجهة ملف مخاطر الحساب.",
      );
      setActionNote(null);
    }
  }

  async function resetRiskPolicy() {
    if (!risk.data || Object.keys(risk.data.override).length === 0) return;
    const confirmed = window.confirm(
      en
        ? "Remove all account-specific risk overrides and inherit the owner's limits?"
        : "إزالة جميع تجاوزات المخاطر الخاصة بالحساب والعودة إلى حدود المالك؟",
    );
    if (!confirmed) return;
    await mutate(
      () => api.resetAccountRiskPolicy(accountId),
      en
        ? "Account overrides removed; owner risk limits are inherited."
        : "أُزيلت تجاوزات الحساب؛ يجري توريث حدود مخاطر المالك.",
    );
  }

  async function grantLiveAuthorization() {
    const confirmed = window.confirm(
      en
        ? "Grant this account's explicit live-trading authorization after the server rechecks its MT5 identity? This does not start a worker or decision desk and does not place an order."
        : "منح هذا الحساب تفويض التداول الحي الصريح بعد أن يعيد الخادم التحقق من هوية MT5؟ لن يشغّل ذلك عاملاً أو مكتب قرارات ولن يرسل أمراً.",
    );
    if (!confirmed) return;
    const result = await mutate(
      () => api.grantAccountLiveAuthorization(accountId),
      en
        ? "Live authorization updated. No worker, desk, or order was started."
        : "حُدّث تفويض التداول الحي. لم يبدأ عامل أو مكتب ولم يُرسل أمر.",
    );
    if (
      result &&
      (result.account_id !== accountId ||
        result.authorized !== true ||
        result.is_authorisation !== false ||
        result.trade_authority !== "risk/governor.py")
    ) {
      setActionError(
        en
          ? "The API did not confirm this account's live authorization."
          : "لم تؤكد الواجهة تفويض التداول الحي لهذا الحساب.",
      );
      setActionNote(null);
    }
  }

  async function revokeLiveAuthorization() {
    const confirmed = window.confirm(
      en
        ? "Revoke this account's live-trading authorization? Existing broker positions are not closed by revocation."
        : "إلغاء تفويض التداول الحي لهذا الحساب؟ لا يؤدي الإلغاء إلى إغلاق مراكز الوسيط المفتوحة.",
    );
    if (!confirmed) return;
    const result = await mutate(
      () => api.revokeAccountLiveAuthorization(accountId),
      en
        ? "Live authorization revoked. Existing broker positions were not closed."
        : "أُلغي تفويض التداول الحي. لم تُغلق مراكز الوسيط المفتوحة.",
    );
    if (result && (result.account_id !== accountId || result.authorized !== false)) {
      setActionError(
        en
          ? "The API did not confirm that live authorization was revoked."
          : "لم تؤكد الواجهة إلغاء تفويض التداول الحي.",
      );
      setActionNote(null);
    }
  }

  const riskChanges = changedRiskPolicy();

  return (
    <div style={{ marginBottom: 12, padding: 10, border: "1px solid var(--border)", borderRadius: 6 }}>
      <SectionLabel lang={lang}>
        {en ? "ACCOUNT RISK & LIVE AUTHORIZATION" : "مخاطر الحساب والتفويض الحي"}
      </SectionLabel>
      <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
        {en
          ? "Risk overrides can only tighten inherited limits. Risk values are fractions (0.004 = 0.4%); positions are a count and leverage is a multiple. Live authorization never starts execution."
          : "لا يمكن لتجاوزات المخاطر إلا تشديد الحدود الموروثة. قيم المخاطر كسور (0.004 = 0.4٪)، والمراكز عدد والرافعة مضاعف. التفويض الحي لا يبدأ التنفيذ."}
      </div>

      {risk.source === "loading" ? (
        <LoadingState label={en ? "Reading account risk limits…" : "جارٍ قراءة حدود مخاطر الحساب…"} lang={lang} />
      ) : risk.source !== "live" || !risk.data ? (
        <ErrorState
          title={en ? "Account risk policy unavailable" : "سياسة مخاطر الحساب غير متاحة"}
          hint={risk.error ?? (en ? "The live owner-scoped policy could not be read." : "تعذّرت قراءة السياسة الحية المقيّدة بالمالك.")}
          lang={lang}
        />
      ) : (
        <>
          <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
            {en ? "Effective limits inherited from " : "الحدود الفعلية موروثة من "}
            {risk.data.source === "owner"
              ? en ? "owner policy" : "سياسة المالك"
              : en ? "account policy" : "سياسة الحساب"}
            {risk.data.authoritative_body
              ? ` · ${en ? "authority" : "المرجعية"}: ${risk.data.authoritative_body}`
              : ""}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
            {numericFields.map((field) => (
              <label
                key={field.key}
                style={{ display: "flex", flexDirection: "column", gap: 4, color: "var(--muted-foreground)", fontSize: "0.68rem", fontFamily: ff(lang) }}
              >
                {field.label[en ? "en" : "ar"]}
                <input
                  aria-label={field.label[en ? "en" : "ar"]}
                  type="number"
                  min={field.key === "max_open_positions" ? "1" : "0.001"}
                  step={field.key === "max_open_positions" ? "1" : "any"}
                  value={
                    riskDraft?.[field.key] ??
                    risk.data?.policy[field.key] ??
                    ""
                  }
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    setRiskDraft((current) =>
                      current ? { ...current, [field.key]: value } : current,
                    );
                  }}
                  style={{ width: 130, color: "var(--foreground)", background: "var(--background)", border: "1px solid var(--border)", borderRadius: 6, padding: "0.45rem 0.55rem" }}
                />
              </label>
            ))}
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              <input
                type="checkbox"
                checked={riskDraft?.require_stop_loss ?? risk.data.policy.require_stop_loss}
                onChange={(event) =>
                  setRiskDraft((current) =>
                    current
                      ? { ...current, require_stop_loss: event.target.checked }
                      : current,
                  )
                }
              />
              {en ? "Require stop loss" : "اشتراط وقف الخسارة"}
            </label>
            <Btn
              variant="primary"
              disabled={busy !== null || Object.keys(riskChanges).length === 0}
              onClick={saveRiskPolicy}
            >
              {busy === "action"
                ? en ? "Saving…" : "جارٍ الحفظ…"
                : en ? "Save risk limits" : "حفظ حدود المخاطر"}
            </Btn>
            <Btn
              variant="ghost"
              disabled={
                busy !== null ||
                Object.keys(risk.data?.override ?? {}).length === 0
              }
              onClick={resetRiskPolicy}
            >
              {en ? "Inherit owner limits" : "توريث حدود المالك"}
            </Btn>
          </div>
        </>
      )}

      <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
          <strong style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>
            {en ? "MT5 live authorization" : "تفويض MT5 الحي"}
          </strong>
          <StateChip
            label={
              authorization.source === "live" && authorization.data
                ? authorization.data.authorized
                  ? en ? "AUTHORIZED" : "مفوّض"
                  : en ? "NOT AUTHORIZED" : "غير مفوّض"
                : authorization.source === "loading"
                  ? en ? "LOADING" : "جارٍ التحميل"
                  : en ? "UNAVAILABLE" : "غير متاح"
            }
            color={
              authorization.source === "live" && authorization.data?.authorized
                ? "#22c55e"
                : "#f59e0b"
            }
          />
          {authorization.source === "live" && authorization.data?.account_environment && (
            <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
              {en ? "Environment" : "البيئة"}: {authorization.data.account_environment}
            </span>
          )}
          {authorization.source === "live" && authorization.data?.consented_at && (
            <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
              {en ? "Consented" : "الموافقة"}: {authorization.data.consented_at}
            </span>
          )}
        </div>
        {authorization.source === "loading" ? (
          <LoadingState label={en ? "Reading live authorization…" : "جارٍ قراءة التفويض الحي…"} lang={lang} />
        ) : authorization.source !== "live" || !authorization.data ? (
          <ErrorState
            title={en ? "Live authorization unavailable" : "التفويض الحي غير متاح"}
            hint={authorization.error ?? (en ? "Authorization status could not be verified." : "تعذّر التحقق من حالة التفويض.")}
            lang={lang}
          />
        ) : (
          <Btn
            variant={authorization.data.authorized ? "danger" : "primary"}
            disabled={busy !== null}
            onClick={authorization.data.authorized ? revokeLiveAuthorization : grantLiveAuthorization}
          >
            {busy === "action"
              ? en ? "Updating…" : "جارٍ التحديث…"
              : authorization.data.authorized
                ? en ? "Revoke live authorization" : "إلغاء التفويض الحي"
                : en ? "Grant live authorization" : "منح التفويض الحي"}
          </Btn>
        )}
      </div>
      {actionError && (
        <div role="alert" style={{ color: "#f87171", fontSize: "0.72rem", marginTop: 8, fontFamily: ff(lang) }}>
          {actionError}
        </div>
      )}
      {actionNote && (
        <div role="status" style={{ color: "#22c55e", fontSize: "0.72rem", marginTop: 8, fontFamily: ff(lang) }}>
          {actionNote}
        </div>
      )}
    </div>
  );
}

function AccountLearningPanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const learning = useData(() => api.getAccountLearning(accountId), version);
  const rows = learning.data?.records ?? [];
  return (
    <div
      style={{
        marginTop: 12,
        borderTop: "1px solid var(--border)",
        paddingTop: 12,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
          marginBottom: 8,
        }}
      >
        <SectionLabel lang={lang}>
          {en ? "ACCOUNT LEARNING" : "تعلم الحساب"}
        </SectionLabel>
        <StateChip
          label={
            learning.source === "live"
              ? en ? "LIVE" : "مباشر"
              : learning.source === "loading"
                ? en ? "LOADING" : "جارٍ التحميل"
                : en ? "UNAVAILABLE" : "غير متاح"
          }
          color={learning.source === "live" ? "#22c55e" : "#f59e0b"}
        />
      </div>
      {learning.source === "loading" ? (
        <LoadingState
          label={en ? "Reading account learning history…" : "جارٍ قراءة سجل تعلم الحساب…"}
          lang={lang}
        />
      ) : learning.source !== "live" ? (
        <ErrorState
          title={en ? "Account learning unavailable" : "تعلم الحساب غير متاح"}
          hint={
            learning.error ??
            (en
              ? "The account learning route could not be reached."
              : "تعذر الوصول إلى مسار تعلم الحساب.")
          }
          lang={lang}
        />
      ) : (
        <>
          {learning.data?.history_sync_error && (
            <div
              role="status"
              style={{
                marginBottom: 8,
                color: "#f59e0b",
                fontSize: "0.72rem",
                fontFamily: ff(lang),
              }}
            >
              {en ? "History sync issue: " : "مشكلة في مزامنة السجل: "}
              {learning.data.history_sync_error}
            </div>
          )}
          {learning.data?.storage_enabled === false && (
            <div
              style={{
                marginBottom: 8,
                color: "var(--muted-foreground)",
                fontSize: "0.7rem",
                fontFamily: ff(lang),
              }}
            >
              {en
                ? "Durable storage is disabled; these records may not survive restart."
                : "التخزين الدائم معطّل؛ قد لا تبقى هذه السجلات بعد إعادة التشغيل."}
            </div>
          )}
          {rows.length === 0 ? (
            <EmptyState
              title={en ? "No account experiences yet" : "لا توجد خبرات لهذا الحساب بعد"}
              hint={
                en
                  ? "Only closed-deal history attributed to this account appears here."
                  : "يظهر هنا فقط تاريخ الصفقات المغلقة المنسوب إلى هذا الحساب."
              }
              lang={lang}
            />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {rows.map((record: AccountLearningRecord) => (
                <div
                  key={record.id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 10,
                    flexWrap: "wrap",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.55rem 0.65rem",
                    fontSize: "0.7rem",
                    fontFamily: "var(--font-mono)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600 }}>
                      {record.symbol || record.title}
                      {record.direction ? ` · ${record.direction}` : ""}
                    </div>
                    <div style={{ color: "var(--muted-foreground)", marginTop: 3 }}>
                      {record.at || "—"} · {record.detail}
                    </div>
                  </div>
                  <span
                    style={{
                      color:
                        (record.pnl ?? 0) > 0
                          ? "#22c55e"
                          : (record.pnl ?? 0) < 0
                            ? "#ef4444"
                            : "var(--muted-foreground)",
                      fontWeight: 600,
                    }}
                  >
                    {record.pnl == null ? "—" : record.pnl.toFixed(2)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function StepBar({
  step,
  lang,
  direct,
}: {
  step: number;
  lang: Language;
  direct: boolean;
}) {
  const en = lang === "en";
  const steps = direct
    ? en
      ? ["Source & type", "Account details", "Registration", "Done"]
      : ["المصدر والنوع", "بيانات الحساب", "التسجيل", "تم"]
    : en
      ? ["Source & type", "Verify", "Review", "Done"]
      : ["المصدر والنوع", "التحقق", "المراجعة", "تم"];
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
      {steps.map((label, index) => {
        const active = index + 1 === step;
        const done = index + 1 < step;
        return (
          <StateChip
            key={label}
            label={`${index + 1}. ${label}`}
            color={active ? "#38bdf8" : done ? "#22c55e" : "var(--muted-foreground)"}
          />
        );
      })}
    </div>
  );
}

function ScanReport({
  scan,
  lang,
  forTradersTypes,
}: {
  scan: OnboardingScanView;
  lang: Language;
  forTradersTypes: ForTradersAccountType[];
}) {
  const en = lang === "en";
  const report = scan.report;
  const productType = forTradersTypes.find(
    (item) => item.id === report.identity.provider_product_type,
  );
  const verificationColor =
    report.verification.status === "verified"
      ? "#22c55e"
      : report.verification.status === "failed"
        ? "#ef4444"
        : "#f59e0b";
  const terms = Object.entries(report.risk_rules.terms ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== "",
  );
  const verificationText =
    (en ? VERIFICATION_LABEL[report.verification.status]?.en : VERIFICATION_LABEL[report.verification.status]?.ar) ??
    report.verification.status.toUpperCase();
  const kindText =
    report.account_kind === "real" || report.account_kind === "demo" || report.account_kind === "challenge"
      ? en
        ? KIND_LABEL[report.account_kind].en
        : KIND_LABEL[report.account_kind].ar
      : report.account_kind.toUpperCase();

  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 12 }}>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
        <StateChip label={verificationText} color={verificationColor} />
        <StateChip label={kindText} color={KIND_COLOR[report.account_kind] ?? "#f59e0b"} />
        <StateChip
          label={report.kind_confirmed ? (en ? "KIND CONFIRMED" : "النوع مؤكد") : en ? "KIND ASSERTED" : "النوع مُعلَن"}
          color={report.kind_confirmed ? "#22c55e" : "#f59e0b"}
        />
        <StateChip
          label={report.approval.allowed ? (en ? "APPROVABLE" : "قابل للاعتماد") : en ? "REFUSED" : "مرفوض"}
          color={report.approval.allowed ? "#22c55e" : "#ef4444"}
        />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
        <div>
          <div style={labelStyle}>{en ? "IDENTITY" : "الهوية"}</div>
          <Row label={en ? "venue" : "المنصة"} value={report.identity.venue} />
          <Row label={en ? "login" : "الحساب"} value={report.identity.venue_login} />
          <Row label={en ? "server" : "الخادم"} value={report.identity.venue_server || "—"} />
          <Row label={en ? "provider" : "المزوّد"} value={report.identity.provider || "—"} />
          <Row
            label={en ? "provider evidence" : "دليل المزوّد"}
            value={report.identity.provider_basis ?? "unknown"}
          />
          <Row label={en ? "program" : "البرنامج"} value={report.identity.program || "—"} />
          {report.identity.provider_product_type && (
            <>
              <Row
                label={en
                  ? "ForTraders type · unverified"
                  : "نوع ForTraders · غير متحقق"}
                value={productType
                  ? en ? productType.label_en : productType.label_ar
                  : report.identity.provider_product_type}
              />
              {report.identity.provider_program_type && (
                <Row
                  label={en ? "catalog class" : "تصنيف الدليل"}
                  value={en
                    ? PROGRAM_TYPE_LABEL[report.identity.provider_program_type].en
                    : PROGRAM_TYPE_LABEL[report.identity.provider_program_type].ar}
                />
              )}
            </>
          )}
          <Row label={en ? "currency" : "العملة"} value={report.identity.currency || "—"} />
        </div>

        <div>
          <div style={labelStyle}>{en ? "PERMISSIONS" : "الصلاحيات"}</div>
          {Object.entries(report.permissions ?? {}).map(([key, value]) => (
            <Row
              key={key}
              label={(en ? PERMISSION_LABEL[key]?.en : PERMISSION_LABEL[key]?.ar) ?? key}
              value={
                (en ? PERMISSION_VALUE_LABEL[String(value)]?.en : PERMISSION_VALUE_LABEL[String(value)]?.ar) ??
                String(value)
              }
            />
          ))}
          <div style={{ ...labelStyle, marginTop: 8 }}>{en ? "HOW THE KIND WAS DECIDED" : "كيف حُدّد النوع"}</div>
          <div dir="auto" style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
            {report.kind_basis}
          </div>
          <div dir="auto" style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 3 }}>
            {report.kind_reason}
          </div>
        </div>

        <div>
          <div style={labelStyle}>{en ? "RISK RULES" : "قواعد المخاطر"}</div>
          {report.risk_rules.known ? (
            <>
              {terms.map(([key, value]) => (
                <Row key={key} label={(en ? TERM_LABEL[key]?.en : TERM_LABEL[key]?.ar) ?? key} value={String(value)} />
              ))}
              {report.risk_rules.missing.length > 0 && (
                <div style={{ fontSize: "0.68rem", color: "#f59e0b", fontFamily: ff(lang), marginTop: 4 }}>
                  {en ? "Unknown: " : "غير معروف: "}
                  {report.risk_rules.missing
                    .map((key) => (en ? TERM_LABEL[key]?.en : TERM_LABEL[key]?.ar) ?? key)
                    .join(", ")}
                </div>
              )}
            </>
          ) : (
            <div style={{ fontSize: "0.7rem", color: "#f59e0b", fontFamily: ff(lang) }}>
              {en ? "No in-force policy is attached to this account." : "لا توجد سياسة سارية مرتبطة بهذا الحساب."}
            </div>
          )}
        </div>
      </div>

      {report.approval.refusals.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={labelStyle}>{en ? "WHY IT CANNOT BE APPROVED" : "لماذا لا يمكن اعتماده"}</div>
          {report.approval.refusals.map((reason) => (
            <div key={reason} style={{ fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang), marginTop: 2 }}>
              {en ? REFUSAL_LABEL[reason]?.en ?? reason : REFUSAL_LABEL[reason]?.ar ?? reason}
            </div>
          ))}
        </div>
      )}

      {report.uncertainties.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={labelStyle}>{en ? "WHAT IS NOT CONFIRMED" : "ما لم يُؤكَّد"}</div>
          {report.uncertainties.map((item) => (
            <div key={item.code} style={{ fontSize: "0.7rem", color: "#f59e0b", fontFamily: ff(lang), marginTop: 2 }}>
              <div>{en ? UNCERTAINTY_LABEL[item.code]?.en ?? item.code : UNCERTAINTY_LABEL[item.code]?.ar ?? item.code}</div>
              {item.detail && (
                <div dir="auto" style={{ fontSize: "0.64rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginTop: 1 }}>
                  {item.detail}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div style={{ marginTop: 10, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
        {en
          ? `report ${scan.scan_id} · expires ${new Date(scan.expires_at * 1000).toLocaleTimeString()} · is_authorisation=false · trade_authority=${scan.trade_authority}`
          : `تقرير ${scan.scan_id} · ينتهي ${new Date(scan.expires_at * 1000).toLocaleTimeString()} · is_authorisation=false · trade_authority=${scan.trade_authority}`}
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, fontSize: "0.7rem", fontFamily: "var(--font-mono)", marginTop: 2 }}>
      <span style={{ color: "var(--muted-foreground)" }}>{label}</span>
      <span style={{ textAlign: "end", wordBreak: "break-word" }}>{value}</span>
    </div>
  );
}

const labelStyle: React.CSSProperties = {
  fontSize: "0.62rem",
  fontFamily: "var(--font-mono)",
  color: "var(--muted-foreground)",
  letterSpacing: "0.06em",
  marginBottom: 4,
};

function hintStyle(en: boolean, lang: Language): React.CSSProperties {
  return {
    marginTop: 8,
    fontSize: "0.7rem",
    color: "var(--muted-foreground)",
    fontFamily: ff(lang),
    lineHeight: 1.5,
  };
}

function Field({
  label,
  value,
  onChange,
  secret,
  placeholder,
  type,
  step,
}: {
  lang: Language;
  label: string;
  value: string;
  onChange: (v: string) => void;
  secret?: boolean;
  placeholder?: string;
  type?: string;
  step?: string;
}) {
  return (
    <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.04em" }}>
        {label}
      </span>
      <input
        type={secret ? "password" : type ?? "text"}
        step={step}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        style={{
          padding: "6px 9px",
          borderRadius: 5,
          border: "1px solid var(--border)",
          background: "var(--muted)",
          color: "var(--foreground)",
          fontSize: "0.78rem",
          fontFamily: "var(--font-body)",
          minWidth: 150,
        }}
      />
    </label>
  );
}
