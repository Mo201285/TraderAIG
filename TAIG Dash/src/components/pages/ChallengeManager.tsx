import { useEffect, useState } from "react";
import type {
  AccountChallengeView,
  AccountRow,
  EntitlementsStatus,
  ChallengePolicyRecord,
  ChallengeRuleValue,
  ChallengeStatusView,
  ChallengeWindowView,
  ForTradersPublicReference,
  Language,
} from "../../types";
import { api } from "../../lib/useData";
import {
  Btn,
  Card,
  EmptyState,
  LoadingState,
  SectionLabel,
  StateChip,
  UnreachableState,
  fd,
  ff,
} from "../ui/shared";
import { statusLabel, toneColors } from "../../design/tokens";

type Props = {
  lang: Language;
  accounts: AccountRow[];
  accountsSource: string;
  accountsError?: string;
  onChanged: () => void;
};

type AccountState = {
  account: AccountRow;
  data?: AccountChallengeView;
  error?: string;
};

type RuleDraft = {
  status: "known" | "unknown" | "not_applicable";
  value: string;
  source: string;
  note: string;
};

const numericRules = [
  { key: "profit_target", en: "Profit target (%)", ar: "هدف الربح (%)", percent: true },
  { key: "daily_loss_limit", en: "Daily loss limit (%)", ar: "حد الخسارة اليومي (%)", percent: true },
  { key: "max_drawdown", en: "Maximum drawdown (%)", ar: "أقصى تراجع (%)", percent: true },
  { key: "minimum_trading_days", en: "Minimum trading days", ar: "أقل أيام التداول", percent: false },
  { key: "max_leverage", en: "Maximum leverage", ar: "أقصى رافعة", percent: false },
] as const;

const restrictionOptions = ["unknown", "allowed", "denied", "conditional"] as const;
const accountTypeOptions = ["challenge", "tournament", "funded"] as const;

// A stable machine marker carried in every operator-prefill source string. It
// lets registration force those fields back to `unknown` so an operator's
// manual choice can never be stored (or shown) as a provider-verified fact.
const OPERATOR_MANUAL_MARKER = "[operator:unverified]";
const isOperatorManualSource = (source: string) => source.includes(OPERATOR_MANUAL_MARKER);

function accountTypeLabel(type: string, en: boolean) {
  if (type === "tournament") return en ? "Tournament / competition" : "?????? / ??????";
  if (type === "funded") return en ? "Funded / live account" : "???? ???? / ????";
  return en ? "Challenge / evaluation" : "???? / ?????";
}

function extractOperatorProfile(data: Record<string, unknown> | null | undefined, accountType: string) {
  if (!data) return {} as Record<string, unknown>;
  const profiles = (data.profiles as Record<string, Record<string, unknown>> | undefined) || {};
  const direct = (data.defaults as Record<string, unknown> | undefined) || {};
  const hasProfileShape = typeof direct === "object" && direct && (
    "profit_target" in direct || "drawdown_type" in direct || "allowed_instruments" in direct
  );
  return profiles[accountType] || (hasProfileShape ? direct : {}) || {};
}
const initialRules = (): Record<string, RuleDraft> =>
  Object.fromEntries(numericRules.map(({ key }) => [
    key,
    { status: "unknown", value: "", source: "", note: "" },
  ]));

const inputStyle: React.CSSProperties = {
  width: "100%",
  minWidth: 150,
  boxSizing: "border-box",
  padding: "8px 10px",
  color: "var(--foreground)",
  background: "var(--background)",
  border: "1px solid var(--border)",
  borderRadius: 6,
  font: "inherit",
};

const labelStyle: React.CSSProperties = {
  display: "grid",
  gap: 5,
  flex: "1 1 190px",
  fontSize: "0.7rem",
  color: "var(--muted-foreground)",
  fontFamily: "var(--font-body)",
};

function ruleDescription(rule: ChallengeRuleValue | undefined, percent = false) {
  if (!rule || rule.status === "unknown" || rule.status === "conflicted") {
    return { value: rule?.note || "Unknown", source: rule?.source || "",
      status: rule?.status === "conflicted" ? "conflicted" : "unknown" };
  }
  if (rule.status === "not_applicable") {
    return { value: "Not applicable", source: rule.source || "", status: "not_applicable" };
  }
  const raw = typeof rule.value === "number" ? rule.value : null;
  return {
    value: raw === null ? "Unknown" : `${percent ? `${raw * 100}%` : raw}`,
    source: rule.source || "",
    status: raw === null ? "unknown" : "known",
  };
}

function policyHasOperatorSource(policy: ChallengePolicyRecord): boolean {
  const sources: unknown[] = [
    policy.account_size_source, policy.server_source, policy.effective_window_source,
    policy.drawdown_type_source, policy.consistency_rule_source, policy.max_lot_source,
    policy.margin_level_stop_out_source, policy.internal_margin_floor_source,
    policy.weekend_close_lead_source, policy.weekend_risk_multiplier_source,
    policy.server_utc_offset_source, policy.window_utc_offset_source,
    policy.overnight_source, policy.weekend_source, policy.instruments?.source,
    policy.news?.source,
    ...Object.values(policy).filter((v): v is ChallengeRuleValue =>
      v !== null && typeof v === "object" && "status" in v)
      .map((v) => v.source),
  ];
  return sources.some((value) => typeof value === "string" && isOperatorManualSource(value));
}

function Field({
  label,
  value,
  onChange,
  type = "text",
  step,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  step?: string;
  placeholder?: string;
}) {
  return (
    <label style={labelStyle}>
      {label}
      <input
        style={inputStyle}
        type={type}
        step={step}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

function SelectField({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: readonly string[];
  onChange: (value: string) => void;
}) {
  return (
    <label style={labelStyle}>
      {label}
      <select
        style={inputStyle}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map((option) => (
          <option key={option} value={option}>{option}</option>
        ))}
      </select>
    </label>
  );
}

function TextArea({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label style={{ ...labelStyle, flexBasis: "100%" }}>
      {label}
      <textarea
        style={{ ...inputStyle, minHeight: 66, resize: "vertical" }}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

export default function ChallengeManager({
  lang,
  accounts,
  accountsSource,
  accountsError,
  onChanged,
}: Props) {
  const en = lang === "en";
  const mt5Accounts = accounts.filter((account) => account.venue === "mt5");
  const accountKey = mt5Accounts.map((account) => account.account_id).join("|");
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [policies, setPolicies] = useState<ChallengePolicyRecord[] | null>(null);
  const [policyError, setPolicyError] = useState<string | null>(null);
  const [operatorDefaults, setOperatorDefaults] =
    useState<Record<string, unknown> | null>(null);
  const [operatorDefaultsError, setOperatorDefaultsError] = useState<string | null>(null);
  const [operatorDefaultsBusy, setOperatorDefaultsBusy] = useState(false);
  const [operatorAccountType, setOperatorAccountType] = useState("challenge");
  const [operatorAccountTypes, setOperatorAccountTypes] =
    useState<string[]>([...accountTypeOptions]);
  const [policyAccountType, setPolicyAccountType] = useState("challenge");
  const [operatorSource, setOperatorSource] = useState("operator supplied");
  const [operatorProfit, setOperatorProfit] = useState("5");
  const [operatorDailyLoss, setOperatorDailyLoss] = useState("5");
  const [operatorDays, setOperatorDays] = useState("5");
  const [operatorLeverage, setOperatorLeverage] = useState("1500");
  const [operatorDrawdown, setOperatorDrawdown] = useState("trailing");
  const [operatorInstruments, setOperatorInstruments] =
    useState("EURUSD,GBPUSD,BTCUSD,ETHUSD,XAUUSD");
  const [operatorOvernight, setOperatorOvernight] = useState("crypto_only");
  const [operatorWeekend, setOperatorWeekend] = useState("crypto_only");
  const [referenceVersion, setReferenceVersion] = useState(0);
  const [publicReference, setPublicReference] =
    useState<ForTradersPublicReference | null>(null);
  const [referenceError, setReferenceError] = useState<string | null>(null);
  const [loadingReference, setLoadingReference] = useState(false);
  const [accountStates, setAccountStates] = useState<AccountState[]>([]);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [actionWarning, setActionWarning] = useState<string | null>(null);
  const [challengeWindow, setChallengeWindow] = useState<ChallengeWindowView | null>(null);
  const [challengeWindowError, setChallengeWindowError] = useState<string | null>(null);
  const [challengeStatus, setChallengeStatus] = useState<ChallengeStatusView | null>(null);
  const [challengeStatusError, setChallengeStatusError] = useState<string | null>(null);
  const [entitlements, setEntitlements] = useState<EntitlementsStatus | null>(null);

  const [bindingProvider, setBindingProvider] = useState("");
  const [bindingProgram, setBindingProgram] = useState("");
  const [bindingSource, setBindingSource] = useState("");
  const [replaceBinding, setReplaceBinding] = useState(false);
  const [bindingReason, setBindingReason] = useState("");
  const [unbindReason, setUnbindReason] = useState("");

  const [baselineAmount, setBaselineAmount] = useState("");
  const [baselineSource, setBaselineSource] = useState("");
  const [baselineVerified, setBaselineVerified] = useState(false);
  const [replaceBaseline, setReplaceBaseline] = useState(false);
  const [baselineReason, setBaselineReason] = useState("");

  const [provider, setProvider] = useState("");
  const [program, setProgram] = useState("");
  const [policyVersion, setPolicyVersion] = useState("");
  const [policyServer, setPolicyServer] = useState("");
  const [policyServerSource, setPolicyServerSource] = useState("");
  const [accountSize, setAccountSize] = useState("");
  const [accountSizeSource, setAccountSizeSource] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [effectiveUntil, setEffectiveUntil] = useState("");
  const [effectiveWindowSource, setEffectiveWindowSource] = useState("");
  const [windowOffset, setWindowOffset] = useState("");
  const [windowOffsetSource, setWindowOffsetSource] = useState("");
  const [serverOffset, setServerOffset] = useState("");
  const [serverOffsetSource, setServerOffsetSource] = useState("");
  const [drawdownType, setDrawdownType] = useState("");
  const [drawdownTypeSource, setDrawdownTypeSource] = useState("");
  const [consistencyRule, setConsistencyRule] = useState("");
  const [consistencyRuleSource, setConsistencyRuleSource] = useState("");
  const [maxLot, setMaxLot] = useState("");
  const [maxLotSource, setMaxLotSource] = useState("");
  const [stopOut, setStopOut] = useState("");
  const [stopOutSource, setStopOutSource] = useState("");
  const [internalMarginFloor, setInternalMarginFloor] = useState("");
  const [internalMarginFloorSource, setInternalMarginFloorSource] = useState("");
  const [weekendLead, setWeekendLead] = useState("");
  const [weekendLeadSource, setWeekendLeadSource] = useState("");
  const [weekendMultiplier, setWeekendMultiplier] = useState("");
  const [weekendMultiplierSource, setWeekendMultiplierSource] = useState("");
  const [symbolSchedules, setSymbolSchedules] = useState("");
  const [instrumentDefault, setInstrumentDefault] = useState("unknown");
  const [instrumentSource, setInstrumentSource] = useState("");
  const [allowedSymbols, setAllowedSymbols] = useState("");
  const [deniedSymbols, setDeniedSymbols] = useState("");
  const [newsMode, setNewsMode] = useState("unknown");
  const [newsSource, setNewsSource] = useState("");
  const [newsBefore, setNewsBefore] = useState("");
  const [newsAfter, setNewsAfter] = useState("");
  const [overnight, setOvernight] = useState("unknown");
  const [overnightSource, setOvernightSource] = useState("");
  const [weekend, setWeekend] = useState("unknown");
  const [weekendSource, setWeekendSource] = useState("");
  const [notes, setNotes] = useState("");
  const [rules, setRules] = useState<Record<string, RuleDraft>>(initialRules);

  useEffect(() => {
    let active = true;
    setPolicies(null);
    setPolicyError(null);
    setAccountStates([]);
    if (accountsSource !== "live") return () => { active = false; };

    api.getChallengePolicies("", "").then((result) => {
      if (!active) return;
      if (result.ok && result.source === "live") {
        setPolicies(result.data.detail);
      } else {
        setPolicyError(result.error || (en ? "Challenge policies are unavailable." : "سياسات المسابقات غير متاحة."));
      }
    });

    if (mt5Accounts.length === 0) {
      setLoadingAccounts(false);
      return () => { active = false; };
    }
    setLoadingAccounts(true);
    Promise.all(mt5Accounts.map(async (account) => {
      const result = await api.getAccountChallenge(account.account_id);
      return result.ok && result.source === "live"
        ? { account, data: result.data }
        : { account, error: result.error || (en ? "Challenge data unavailable." : "بيانات المسابقة غير متاحة.") };
    })).then((rows) => {
      if (active) {
        setAccountStates(rows);
        setSelectedAccountId((current) =>
          current || rows[0]?.account.account_id || "");
        setLoadingAccounts(false);
      }
    });
    return () => { active = false; };
  }, [accountKey, accountsSource, en, refreshVersion]);

  useEffect(() => {
    let active = true;
    if (accountsSource !== "live") return () => { active = false; };
    api.getChallengeOperatorDefaults(operatorAccountType).then((result) => {
      if (!active) return;
      if (!result.ok) {
        setOperatorDefaultsError(result.error || (en
          ? "Operator MT5 defaults are unavailable."
          : "إعدادات مشغل MT5 غير متاحة."));
        return;
      }
      const data = (result.data || {}) as Record<string, unknown>;
      const types = Array.isArray(data.account_types)
        ? (data.account_types as string[]).filter(Boolean)
        : [...accountTypeOptions];
      const resolvedType = String(data.account_type || operatorAccountType || "challenge");
      const defaults = extractOperatorProfile(data, resolvedType);
      setOperatorAccountTypes(types.length ? types : [...accountTypeOptions]);
      setOperatorDefaults(data);
      setOperatorDefaultsError(null);
      setOperatorSource(String(defaults.source || "operator supplied"));
      setOperatorProfit(String(defaults.profit_target ?? 5));
      setOperatorDailyLoss(String(
        typeof defaults.daily_loss_limit === "number"
          ? Number(defaults.daily_loss_limit) * 100
          : 5,
      ));
      setOperatorDays(String(defaults.minimum_trading_days ?? 5));
      setOperatorLeverage(String(defaults.max_leverage ?? 1500));
      setOperatorDrawdown(String(defaults.drawdown_type || "trailing"));
      setOperatorInstruments(
        Array.isArray(defaults.allowed_instruments)
          ? (defaults.allowed_instruments as string[]).join(",")
          : "EURUSD,GBPUSD,BTCUSD,ETHUSD",
      );
      setOperatorOvernight(String(defaults.overnight || "crypto_only"));
      setOperatorWeekend(String(defaults.weekend || "crypto_only"));
    });
    return () => { active = false; };
  }, [accountsSource, en, refreshVersion, operatorAccountType]);

  useEffect(() => {
    let active = true;
    setPublicReference(null);
    setReferenceError(null);
    if (accountsSource !== "live") return () => { active = false; };
    setLoadingReference(true);
    api.getForTradersPublicReference().then((result) => {
      if (!active) return;
      if (result.ok && result.source === "live") {
        setPublicReference(result.data);
      } else {
        setReferenceError(result.error || (en
          ? "The public tournament reference is unavailable."
          : "المرجع العام للمسابقات غير متاح."));
      }
      setLoadingReference(false);
    });
    return () => { active = false; };
  }, [accountsSource, en, referenceVersion]);

  // Read-only tournament truth. These endpoints observe the connected account;
  // an offline or refused read must never be rendered as an open/known window.
  useEffect(() => {
    let active = true;
    setChallengeWindow(null);
    setChallengeWindowError(null);
    setChallengeStatus(null);
    setChallengeStatusError(null);
    setEntitlements(null);
    if (accountsSource !== "live") return () => { active = false; };
    api.getChallengeWindow().then((result) => {
      if (!active) return;
      if (result.ok && result.source === "live") setChallengeWindow(result.data);
      else setChallengeWindowError(result.error || (en
        ? "Challenge window is unknown — fail-closed."
        : "نافذة المسابقة غير معروفة — إيقاف آمن."));
    });
    api.getChallengeStatus().then((result) => {
      if (!active) return;
      if (result.ok && result.source === "live") setChallengeStatus(result.data);
      else setChallengeStatusError(result.error || (en
        ? "Challenge status was not observed."
        : "لم تتم مراقبة حالة المسابقة."));
    });
    api.getEntitlementsStatus().then((result) => {
      if (active && result.ok && result.source === "live") setEntitlements(result.data);
    });
    return () => { active = false; };
  }, [accountsSource, en, refreshVersion]);

  const selected = accountStates.find((row) => row.account.account_id === selectedAccountId);
  const selectedData = selected?.data;

  useEffect(() => {
    setBindingProvider(selectedData?.binding?.provider || "");
    setBindingProgram(selectedData?.binding?.program || "");
    setBindingSource("");
    setReplaceBinding(false);
    setBindingReason("");
    setUnbindReason("");
    setBaselineAmount("");
    setBaselineSource("");
    setBaselineVerified(false);
    setReplaceBaseline(false);
    setBaselineReason("");
  }, [selectedAccountId, selectedData?.binding?.provider, selectedData?.binding?.program]);

  const refresh = () => {
    onChanged();
    setRefreshVersion((current) => current + 1);
  };

  const setNumericRule = (key: string, field: keyof RuleDraft, value: string) => {
    setRules((current) => ({
      ...current,
      [key]: { ...current[key], [field]: value },
    }));
  };

  const mutate = async (
    action: () => Promise<{ ok: boolean; error?: string }>,
    success: string,
  ) => {
    setBusy(true);
    setActionError(null);
    setActionNote(null);
    setActionWarning(null);
    const result = await action();
    setBusy(false);
    if (!result.ok) {
      setActionError(result.error || (en ? "The API refused the change." : "رفضت الواجهة التغيير."));
      return false;
    }
    setActionNote(success);
    refresh();
    return true;
  };

  const saveOperatorDefaults = async () => {
    const profit = Number(operatorProfit);
    const dailyLoss = Number(operatorDailyLoss);
    const days = Number(operatorDays);
    const leverage = Number(operatorLeverage);
    if (!Number.isFinite(profit) || profit < 0
      || !Number.isFinite(dailyLoss) || dailyLoss <= 0 || dailyLoss > 100
      || !Number.isInteger(days) || days < 0
      || !Number.isFinite(leverage) || leverage <= 0
      || !operatorSource.trim()) {
      setOperatorDefaultsError(en
        ? "Enter valid operator values and a source."
        : "أدخل قيماً صالحة ومصدراً لإعدادات المشغل.");
      return;
    }
    const instruments = operatorInstruments
      .split(",")
      .map((value) => value.trim().toUpperCase())
      .filter(Boolean);
    setOperatorDefaultsBusy(true);
    setOperatorDefaultsError(null);
    const result = await api.updateChallengeOperatorDefaults({
      account_type: operatorAccountType,
      profit_target: profit,
      daily_loss_limit: dailyLoss / 100,
      minimum_trading_days: days,
      max_leverage: leverage,
      drawdown_type: operatorDrawdown,
      allowed_instruments: instruments,
      overnight: operatorOvernight,
      weekend: operatorWeekend,
      source: operatorSource.trim(),
    });
    setOperatorDefaultsBusy(false);
    if (!result.ok) {
      setOperatorDefaultsError(result.error || (en
        ? "Could not update operator defaults."
        : "تعذر تحديث إعدادات المشغل."));
      return;
    }
    const data = (result.data || {}) as Record<string, unknown>;
    setOperatorDefaults(data);
    setActionNote(en
      ? `Operator MT5 defaults updated for ${accountTypeLabel(operatorAccountType, true)}.`
      : `تم تحديث إعدادات مشغل MT5 لنوع الحساب: ${accountTypeLabel(operatorAccountType, false)}.`);
    refresh();
  };

  const applyOperatorChoicesToPolicy = () => {
    const profile = extractOperatorProfile(operatorDefaults, operatorAccountType);
    const typeLabel = accountTypeLabel(operatorAccountType, en);
    const manualSource = en
      ? `Operator manual choice (${operatorAccountType}) - not provider-verified ${OPERATOR_MANUAL_MARKER}`
      : `اختيار يدوي للمشغل (${operatorAccountType}) - غير موثق من المزود ${OPERATOR_MANUAL_MARKER}`;
    setPolicyAccountType(operatorAccountType);
    setDrawdownType(String(profile.drawdown_type || ""));
    setDrawdownTypeSource(profile.drawdown_type ? manualSource : "");
    setOperatorDefaultsError(null);
    setActionError(null);
    setActionNote(en
      ? `Manual choices for ${typeLabel} were applied to the policy form. Review each field and provide authoritative sources before registering provider policy facts.`
      : `تم تطبيق الاختيارات اليدوية لنوع ${typeLabel} على نموذج السياسة. راجع كل حقل وقدم مصادر موثوقة قبل تسجيل حقائق سياسة المزود.`);
    setRules((current) => {
      const next = { ...current };
      const setKnown = (key: string, value: unknown) => {
        if (typeof value !== "number" || !Number.isFinite(value)) return;
        next[key] = {
          status: "known",
          value: String(key === "daily_loss_limit" ? value * 100 : value),
          source: manualSource,
          note: "",
        };
      };
      setKnown("profit_target", profile.profit_target);
      setKnown("daily_loss_limit", profile.daily_loss_limit);
      setKnown("minimum_trading_days", profile.minimum_trading_days);
      setKnown("max_leverage", profile.max_leverage);
      return next;
    });
    if (Array.isArray(profile.allowed_instruments)) {
      const instruments = profile.allowed_instruments as string[];
      setAllowedSymbols(instruments.join(","));
      if (instruments.length > 0) {
        setInstrumentDefault("allowed");
        setInstrumentSource(manualSource);
      }
    }
  };

  const bindAccount = async () => {
    if (!selected || !bindingProvider.trim() || !bindingProgram.trim() || !bindingSource.trim()) {
      setActionError(en
        ? "Select an account and provide the competition, provider, and enrollment source."
        : "اختر حساباً وأدخل المسابقة والمزوّد ومصدر التسجيل.");
      return;
    }
    if (effectiveFrom && effectiveUntil && effectiveFrom >= effectiveUntil) {
      setActionError(en
        ? "The policy end must be later than its start."
        : "يجب أن يكون انتهاء السياسة بعد بدايتها.");
      return;
    }
    await mutate(
      () => api.bindAccountChallenge({
        account_id: selected.account.account_id,
        provider: bindingProvider.trim(),
        program: bindingProgram.trim(),
        source: bindingSource.trim(),
        replace: replaceBinding,
        reason: bindingReason.trim(),
      }),
      en ? "Competition binding saved." : "حُفظ ربط المسابقة.",
    );
  };

  const unbindAccount = async () => {
    if (!selected || !unbindReason.trim()) {
      setActionError(en ? "A reason is required to remove a binding." : "يلزم سبب لإزالة الربط.");
      return;
    }
    if (!window.confirm(en
      ? "Remove this account's competition binding? The policy remains unchanged."
      : "إزالة ربط المسابقة لهذا الحساب؟ ستبقى السياسة دون تغيير.")) return;
    await mutate(
      () => api.unbindAccountChallenge({
        account_id: selected.account.account_id,
        reason: unbindReason.trim(),
      }),
      en ? "Competition binding removed." : "أُزيل ربط المسابقة.",
    );
  };

  const declareBaseline = async () => {
    const amount = Number(baselineAmount);
    if (!selected || !Number.isFinite(amount) || amount <= 0 || !baselineSource.trim()) {
      setActionError(en
        ? "Enter a positive opening balance and its source."
        : "أدخل رصيد بداية موجباً ومصدره.");
      return;
    }
    setBusy(true);
    setActionError(null);
    setActionNote(null);
    setActionWarning(null);
    const result = await api.declareAccountChallengeBaseline({
      account_id: selected.account.account_id,
      start_equity: amount,
      source: baselineSource.trim(),
      verified: baselineVerified,
      replace_existing: replaceBaseline,
      reason: baselineReason.trim(),
    });
    setBusy(false);
    if (!result.ok || result.source !== "live") {
      setActionError(result.error || (en
        ? "The API refused the baseline declaration."
        : "رفضت الواجهة تسجيل خط الأساس."));
      return;
    }
    const data = (result.data || {}) as Record<string, unknown>;
    const baseline = (data.baseline || {}) as Record<string, unknown>;
    const gradeable = data.graded === true && baseline.gradeable === true;
    if (!gradeable) {
      // An ASSERTED baseline is a record, not a gradeable account. Say so in
      // amber instead of reporting a plain success the operator would trust.
      setActionWarning(typeof data.warning === "string" && data.warning.trim()
        ? data.warning
        : (en
          ? "Recorded as ASSERTED — the account remains NOT GRADEABLE until the balance is re-entered with verified evidence."
          : "سُجّل كإقرار — يظل الحساب غير قابل للتقييم حتى يُعاد إدخال الرصيد بدليل موثق."));
    } else {
      setActionNote(en ? "Challenge baseline saved and gradeable." : "حُفظ خط أساس المسابقة وهو قابل للتقييم.");
    }
    refresh();
  };

  const registerPolicy = async () => {
    // Operator manual choices are a form-filling convenience, never provider
    // evidence. Force every field whose source still carries the operator
    // marker back to `unknown` before validation/payload so it cannot be stored
    // as a resolved provider fact (notably drawdown basis and instruments).
    const operatorDrawdown = isOperatorManualSource(drawdownTypeSource);
    const safeDrawdownType = operatorDrawdown ? "" : drawdownType;
    const safeDrawdownSource = operatorDrawdown ? "" : drawdownTypeSource;
    const operatorInstruments = isOperatorManualSource(instrumentSource);
    const safeInstrumentDefault = operatorInstruments ? "unknown" : instrumentDefault;
    const safeInstrumentSource = operatorInstruments ? "" : instrumentSource;
    const safeAllowedSymbols = operatorInstruments
      ? [] : allowedSymbols.split(",").map((item) => item.trim()).filter(Boolean);
    const safeDeniedSymbols = operatorInstruments
      ? [] : deniedSymbols.split(",").map((item) => item.trim()).filter(Boolean);
    const safeRules: Record<string, RuleDraft> = { ...rules };
    for (const { key } of numericRules) {
      const draft = safeRules[key];
      if (draft && isOperatorManualSource(draft.source)) {
        safeRules[key] = {
          status: "unknown",
          value: "",
          source: "",
          note: draft.note || (en
            ? "Operator-sourced value is not provider-verified"
            : "القيمة من المشغل غير موثقة من المزود"),
        };
      }
    }
    const size = Number(accountSize);
    if (!provider.trim() || !program.trim() || !policyVersion.trim()
      || !policyServer.trim() || !policyServerSource.trim()
      || !Number.isFinite(size) || size <= 0
      || !accountSizeSource.trim()) {
      setActionError(en
        ? "Provider, competition, version, MT5 server, positive account size, and source are required."
        : "يلزم المزوّد والمسابقة والإصدار وخادم MT5 وحجم حساب موجب ومصدره.");
      return;
    }
    if ((effectiveFrom || effectiveUntil) && !effectiveWindowSource.trim()) {
      setActionError(en
        ? "Policy dates require a source."
        : "تتطلب تواريخ السياسة مصدراً.");
      return;
    }
    if ([effectiveFrom, effectiveUntil].some((value) => value.includes("T"))
      && (!windowOffset.trim() || !windowOffsetSource.trim())) {
      setActionError(en
        ? "Timed policy dates require a sourced event-clock offset."
        : "تتطلب أوقات السياسة إزاحة موثقة لساعة الفعالية.");
      return;
    }
    const numericPayload: Record<string, unknown> = {};
    for (const { key, percent } of numericRules) {
      const draft = safeRules[key];
      if (draft.status === "known") {
        const value = Number(draft.value);
        if (!Number.isFinite(value) || !draft.source.trim()) {
          setActionError(en
            ? `${key} needs a finite value and source.`
            : `${key} يحتاج قيمة محددة ومصدراً.`);
          return;
        }
        numericPayload[key] = {
          value: percent ? value / 100 : value,
          source: draft.source.trim(),
        };
      } else if (draft.status === "not_applicable") {
        if (!draft.source.trim()) {
          setActionError(en
            ? `${key} needs a source proving it is not applicable.`
            : `${key} يحتاج مصدراً يثبت عدم انطباقه.`);
          return;
        }
        numericPayload[key] = {
          status: "not_applicable",
          source: draft.source.trim(),
          note: draft.note.trim() || undefined,
        };
      } else {
        numericPayload[key] = {
          status: "unknown",
          note: draft.note.trim() || "Not verified",
        };
      }
    }
    for (const [label, mode, source] of [
      ["instrument restrictions",
        safeInstrumentDefault !== "unknown" || safeAllowedSymbols.length || safeDeniedSymbols.length
          ? "known" : "unknown",
        safeInstrumentSource],
      ["news restriction", newsMode, newsSource],
      ["overnight restriction", overnight, overnightSource],
      ["weekend restriction", weekend, weekendSource],
    ]) {
      if (mode !== "unknown" && !source.trim()) {
        setActionError(en
          ? `${label} needs its own source.`
          : `يحتاج ${label} إلى مصدر مستقل.`);
        return;
      }
    }
    if ((safeDrawdownType && !safeDrawdownSource.trim())
      || (consistencyRule && !consistencyRuleSource.trim())
      || (maxLot && !maxLotSource.trim())
      || (stopOut && !stopOutSource.trim())
      || (internalMarginFloor && !internalMarginFloorSource.trim())
      || (weekendLead && !weekendLeadSource.trim())
      || (weekendMultiplier && !weekendMultiplierSource.trim())
      || (serverOffset && !serverOffsetSource.trim())
      || (windowOffset && !windowOffsetSource.trim())) {
      setActionError(en
        ? "Every entered term or clock observation needs its own source."
        : "يحتاج كل شرط أو قياس ساعة مُدخل إلى مصدره.");
      return;
    }
    const parseOptional = (value: string) => value.trim() ? Number(value) : undefined;
    const extraNumbers: Record<string, unknown> = {};
    for (const [key, value, source] of [
      ["consistency_rule", consistencyRule, consistencyRuleSource],
      ["max_lot", maxLot, maxLotSource],
      ["margin_level_stop_out", stopOut, stopOutSource],
      ["internal_margin_floor", internalMarginFloor, internalMarginFloorSource],
      ["weekend_close_lead_minutes", weekendLead, weekendLeadSource],
      ["weekend_risk_multiplier", weekendMultiplier, weekendMultiplierSource],
      ["server_utc_offset_hours", serverOffset, serverOffsetSource],
      ["window_utc_offset_hours", windowOffset, windowOffsetSource],
    ]) {
      const parsed = parseOptional(value);
      if (parsed !== undefined) {
        if (!Number.isFinite(parsed)) {
          setActionError(en ? `${key} must be finite.` : `${key} يجب أن يكون رقماً محدوداً.`);
          return;
        }
        extraNumbers[key] = {
          value: key === "consistency_rule" ? parsed / 100 : parsed,
          source: source.trim(),
        };
      }
    }
    let parsedSchedules: Record<string, unknown> = {};
    if (symbolSchedules.trim()) {
      try {
        const value: unknown = JSON.parse(symbolSchedules);
        if (!value || typeof value !== "object" || Array.isArray(value)) {
          throw new Error("expected an object keyed by symbol");
        }
        parsedSchedules = value as Record<string, unknown>;
      } catch (error) {
        setActionError(en
          ? `Symbol schedules must be a JSON object: ${String(error)}`
          : `يجب أن تكون جداول الرموز كائن JSON: ${String(error)}`);
        return;
      }
    }
    const input = {
      provider: provider.trim(),
      program: program.trim(),
      account_type: policyAccountType,
      policy_version: policyVersion.trim(),
      account_size: size,
      account_size_source: accountSizeSource.trim(),
      server: policyServer.trim(),
      server_source: policyServerSource.trim(),
      effective_from: effectiveFrom || undefined,
      effective_until: effectiveUntil || undefined,
      effective_window_source: effectiveWindowSource.trim() || undefined,
      ...numericPayload,
      drawdown_type: safeDrawdownType || undefined,
      drawdown_type_source: safeDrawdownSource.trim() || undefined,
      consistency_rule: extraNumbers.consistency_rule,
      consistency_rule_source: consistencyRuleSource.trim() || undefined,
      max_lot: extraNumbers.max_lot,
      max_lot_source: maxLotSource.trim() || undefined,
      margin_level_stop_out: extraNumbers.margin_level_stop_out,
      internal_margin_floor: extraNumbers.internal_margin_floor,
      weekend_close_lead_minutes: extraNumbers.weekend_close_lead_minutes,
      weekend_risk_multiplier: extraNumbers.weekend_risk_multiplier,
      ...extraNumbers,
      symbol_schedules: parsedSchedules,
      instruments: {
        default: safeInstrumentDefault,
        source: safeInstrumentSource.trim() || undefined,
        allowed_symbols: safeAllowedSymbols,
        denied_symbols: safeDeniedSymbols,
      },
      news: {
        mode: newsMode,
        source: newsSource.trim() || undefined,
        minutes_before: parseOptional(newsBefore),
        minutes_after: parseOptional(newsAfter),
      },
      overnight,
      overnight_source: overnightSource.trim() || undefined,
      weekend,
      weekend_source: weekendSource.trim() || undefined,
      notes: notes.trim() || undefined,
    };
    await mutate(
      () => api.registerChallengePolicy(input),
      en ? "New policy version registered." : "سُجّل إصدار سياسة جديد.",
    );
  };

  const policyGroups = new Map<string, {
    provider: string;
    program: string;
    server: string;
    policies: ChallengePolicyRecord[];
    accounts: AccountState[];
  }>();
  const groupKey = (p: string, n: string, s: string) =>
    `${p.toLocaleLowerCase()}|${n.toLocaleLowerCase()}|${s.toLocaleLowerCase()}`;
  for (const policy of policies || []) {
    const server = policy.server || "";
    const key = groupKey(policy.provider, policy.program, server);
    const group = policyGroups.get(key) || {
      provider: policy.provider,
      program: policy.program,
      server,
      policies: [],
      accounts: [],
    };
    group.policies.push(policy);
    policyGroups.set(key, group);
  }
  for (const row of accountStates) {
    const binding = row.data?.binding;
    if (!binding) continue;
    const hasExactPolicy = policies?.some((policy) =>
      policy.provider === binding.provider
      && policy.program === binding.program
      && policy.server?.trim().toLowerCase()
        === row.account.venue_server.trim().toLowerCase());
    const hasNeutralPolicy = policies?.some((policy) =>
      policy.provider === binding.provider
      && policy.program === binding.program
      && !policy.server?.trim());
    const groupServer = hasExactPolicy || !hasNeutralPolicy
      ? row.account.venue_server : "";
    const key = groupKey(binding.provider, binding.program, groupServer);
    const group = policyGroups.get(key) || {
      provider: binding.provider,
      program: binding.program,
      server: groupServer,
      policies: [],
      accounts: [],
    };
    group.accounts.push(row);
    policyGroups.set(key, group);
  }

  const sourceLine = (label: string, value: string | null | undefined) => (
    <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", overflowWrap: "anywhere" }}>
      <strong>{label}:</strong> {value?.trim() || (en ? "source not recorded" : "المصدر غير مسجل")}
    </div>
  );

  const renderPolicy = (
    policy: ChallengePolicyRecord,
    group: { accounts: AccountState[] },
  ) => {
    const primaryRules = numericRules.map(({ key, en: enLabel, ar: arLabel, percent }) => ({
      label: en ? enLabel : arLabel,
      ...ruleDescription(policy[key] as ChallengeRuleValue | undefined, percent),
    }));
    const operatorSourced = policyHasOperatorSource(policy);
    const unresolved = (policy.missing_rules?.length || 0) > 0;
    const showResolved = Boolean(policy.is_fully_resolved) && !operatorSourced && !unresolved;
    return (
      <div key={`${policy.policy_version}:${policy.server || ""}`} style={{ borderTop: "1px solid var(--border)", paddingTop: 10, marginTop: 10 }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          <strong style={{ fontFamily: fd(lang) }}>
            {en ? "Version" : "الإصدار"} {policy.policy_version}
          </strong>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <StateChip
              label={showResolved
                ? (en ? "RESOLVED · PROVIDER-SOURCED" : "مكتمل · موثق من المزود")
                : (en ? "INCOMPLETE · RESTRICTIVE" : "ناقص · مقيّد")}
              color={showResolved ? "#22c55e" : "#f59e0b"}
            />
            {operatorSourced && (
              <StateChip
                label={en ? "OPERATOR-SOURCED · NOT PROVIDER-VERIFIED" : "من المشغل · غير موثق من المزود"}
                color="#f59e0b"
              />
            )}
          </div>
        </div>
        <div style={{ display: "grid", gap: 5, marginTop: 8 }}>
          <div>{en ? "Account size" : "حجم الحساب"}: {policy.account_size ?? "—"}</div>
          {sourceLine(en ? "Size source" : "مصدر الحجم", policy.account_size_source)}
          <div>{en ? "MT5 server" : "خادم MT5"}: {policy.server || (en ? "not specified" : "غير محدد")}</div>
          {sourceLine(en ? "Server source" : "مصدر الخادم", policy.server_source)}
          <div>{en ? "Effective window" : "فترة السريان"}: {policy.effective_from || "—"} → {policy.effective_until || "—"}</div>
          {sourceLine(en ? "Window source" : "مصدر الفترة", policy.effective_window_source)}
          <div>
            {en ? "Drawdown basis" : "طريقة قياس التراجع"}: {policy.drawdown_type || (en ? "unknown" : "غير معروف")}
            {" "}
            <StateChip
              label={policy.drawdown_type
                ? (en ? "KNOWN" : "معروف")
                : (en ? "UNKNOWN · FAIL-CLOSED" : "غير معروف · إيقاف آمن")}
              color={policy.drawdown_type ? "#22c55e" : "#f59e0b"}
            />
          </div>
          {sourceLine(en ? "Drawdown source" : "مصدر التراجع", policy.drawdown_type_source)}
          {primaryRules.map((item) => (
            <div key={item.label}>
              <strong>{item.label}:</strong>
              {" "}
              <StateChip
                label={item.status === "known"
                  ? (en ? "KNOWN" : "معروف")
                  : item.status === "not_applicable"
                    ? (en ? "NOT APPLICABLE (SOURCED)" : "لا ينطبق (بمصدر)")
                    : item.status === "conflicted"
                      ? (en ? "CONFLICTED · FAIL-CLOSED" : "متعارض · إيقاف آمن")
                      : (en ? "UNKNOWN · FAIL-CLOSED" : "غير معروف · إيقاف آمن")}
                color={item.status === "known" ? "#22c55e" : item.status === "not_applicable" ? "#38bdf8" : "#f59e0b"}
              />
              {" "}{item.value}
              <div style={{ marginInlineStart: 10 }}>{sourceLine(en ? "Source" : "المصدر", item.source)}</div>
            </div>
          ))}
          <div>{en ? "Consistency rule" : "قاعدة الاتساق"}: {policy.consistency_rule == null ? (en ? "unknown" : "غير معروف") : `${policy.consistency_rule * 100}%`}</div>
          {sourceLine(en ? "Consistency source" : "مصدر الاتساق", policy.consistency_rule_source)}
          <div>
            {en ? "Instruments" : "الأدوات"}: {policy.instruments?.default || "unknown"}
            {" "}
            <StateChip
              label={policy.instruments?.default && policy.instruments.default !== "unknown"
                ? (en ? "KNOWN" : "معروف")
                : (en ? "UNKNOWN · FAIL-CLOSED" : "غير معروف · إيقاف آمن")}
              color={policy.instruments?.default && policy.instruments.default !== "unknown" ? "#22c55e" : "#f59e0b"}
            />
            {" · "}{[
              ...(policy.instruments?.allowed_symbols || []).map((symbol) => `+${symbol}`),
              ...(policy.instruments?.denied_symbols || []).map((symbol) => `−${symbol}`),
            ].join(", ") || (en ? "no symbol list" : "لا توجد قائمة رموز")}
          </div>
          {sourceLine(en ? "Instrument source" : "مصدر الأدوات", policy.instruments?.source)}
          <div>{en ? "News / overnight / weekend" : "الأخبار / التبييت / نهاية الأسبوع"}: {policy.news?.mode || "unknown"} / {policy.overnight || "unknown"} / {policy.weekend || "unknown"}</div>
          <div>{en ? "News window (minutes before / after)" : "نافذة الأخبار (دقائق قبل / بعد)"}: {policy.news?.minutes_before ?? "—"} / {policy.news?.minutes_after ?? "—"}</div>
          {sourceLine(en ? "News source" : "مصدر الأخبار", policy.news?.source)}
          {sourceLine(en ? "Overnight source" : "مصدر التبييت", policy.overnight_source)}
          {sourceLine(en ? "Weekend source" : "مصدر نهاية الأسبوع", policy.weekend_source)}
          <div>{en ? "Max lot / margin stop-out" : "أقصى لوت / إيقاف الهامش"}: {policy.max_lot ?? "—"} / {policy.margin_level_stop_out ?? "—"}</div>
          {sourceLine(en ? "Max lot source" : "مصدر أقصى لوت", policy.max_lot_source)}
          {sourceLine(en ? "Margin stop-out source" : "مصدر إيقاف الهامش", policy.margin_level_stop_out_source)}
          <div>{en ? "Internal margin floor" : "حد الهامش الداخلي"}: {policy.internal_margin_floor ?? "—"}</div>
          {sourceLine(en ? "Internal margin source" : "مصدر حد الهامش الداخلي", policy.internal_margin_floor_source)}
          <div>{en ? "Weekend close lead / risk multiplier" : "مهلة إغلاق نهاية الأسبوع / مضاعف المخاطر"}: {policy.weekend_close_lead_minutes ?? "—"} / {policy.weekend_risk_multiplier ?? "—"}</div>
          {sourceLine(en ? "Weekend close source" : "مصدر إغلاق نهاية الأسبوع", policy.weekend_close_lead_source)}
          {sourceLine(en ? "Weekend multiplier source" : "مصدر مضاعف نهاية الأسبوع", policy.weekend_risk_multiplier_source)}
          {Object.entries(policy.symbol_schedules || {}).map(([symbol, schedule]) => (
            <div key={symbol}>
              <strong>{symbol} schedule:</strong> {schedule.observed_close} · {schedule.observed_at}
              {schedule.next_open != null ? ` · ${schedule.next_open}` : ""}
              {schedule.source ? ` · ${schedule.source}` : ""}
            </div>
          ))}
          {policy.notes && <div>{en ? "Notes" : "ملاحظات"}: {policy.notes}</div>}
          <div>{en ? "Server UTC offset" : "إزاحة الخادم عن UTC"}: {policy.server_utc_offset_hours ?? (en ? "unknown" : "غير معروف")}</div>
          {sourceLine(en ? "Server clock source" : "مصدر ساعة الخادم", policy.server_utc_offset_source)}
          <div>{en ? "Event UTC offset" : "إزاحة وقت الفعالية عن UTC"}: {policy.window_utc_offset_hours ?? (en ? "unknown" : "غير معروف")}</div>
          {sourceLine(en ? "Event clock source" : "مصدر ساعة الفعالية", policy.window_utc_offset_source)}
          {(policy.missing_rules?.length || 0) > 0 && (
            <div style={{ color: "#f59e0b" }}>
              {en ? "Unresolved" : "غير محسوم"}: {policy.missing_rules?.join(", ")}
            </div>
          )}
        </div>
        <SectionLabel lang={lang}>{en ? "BOUND ACCOUNTS" : "الحسابات المرتبطة"}</SectionLabel>
        {group.accounts.length === 0 ? (
          <div style={{ color: "var(--muted-foreground)", fontSize: "0.72rem" }}>
            {en ? "No owned MT5 account is bound to this event/server." : "لا يوجد حساب MT5 مملوك مرتبط بهذه المسابقة والخادم."}
          </div>
        ) : group.accounts.map((accountState) => (
          <div key={accountState.account.account_id} style={{ padding: "6px 0", borderTop: "1px solid var(--border)", fontSize: "0.72rem" }}>
            {accountState.account.display_name || accountState.account.venue_login} · {accountState.account.venue_server}
            {" · "}
            {en ? "baseline" : "خط الأساس"}: {accountState.data?.baseline.origin || "unknown"}
            {accountState.data?.baseline.gradeable
              ? (en ? " · gradeable" : " · قابل للتقييم")
              : (en ? " · not gradeable" : " · غير قابل للتقييم")}
          </div>
        ))}
      </div>
    );
  };

  const selectedBaselineDeclared = selectedData?.baseline.origin === "declared";
  const selectedBindingDiffers = Boolean(selectedData?.binding && (
    selectedData.binding.provider !== bindingProvider.trim()
    || selectedData.binding.program !== bindingProgram.trim()
    || (bindingSource.trim() !== ""
      && selectedData.binding.source !== bindingSource.trim())
  ));

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <Card>
        <h2 style={{ fontFamily: fd(lang), fontSize: "1rem", marginTop: 0 }}>
          {en ? "Competition Management" : "إدارة المسابقات"}
        </h2>
        <p style={{ ...labelStyle, display: "block", maxWidth: 900, lineHeight: 1.6 }}>
          {en
            ? "Policies are immutable versions; each competition remains separate. Only owned MT5 accounts appear here. Unknown terms stay unknown, sources are visible, and registering or binding never starts a worker or authorizes a trade."
            : "السياسات إصدارات غير قابلة للاستبدال، وتبقى كل مسابقة منفصلة. تظهر هنا حسابات MT5 المملوكة فقط. تظل الشروط المجهولة مجهولة وتظهر مصادرها؛ ولا يؤدي التسجيل أو الربط إلى تشغيل عامل أو تفويض صفقة."}
        </p>
        <div style={{ fontSize: "0.72rem", lineHeight: 1.6, marginBottom: 10 }}>
          <a
            href="https://www.fortraders.com/our-rules"
            target="_blank"
            rel="noreferrer"
            style={{ color: "var(--primary)", textDecoration: "underline" }}
          >
            {en ? "Open ForTraders' published rules" : "فتح شروط ForTraders المنشورة"}
          </a>
          {" · "}
          {en
            ? "Public reference only: ForTraders says challenges can be customized. These terms are not imported as a specific account policy or proof of enrollment."
            : "مرجع عام فقط: تذكر ForTraders أن التحديات قابلة للتخصيص. لا تُستورد هذه الشروط كسياسة لحساب بعينه ولا كإثبات تسجيل."}
        </div>
        {accountsSource === "loading" ? (
          <LoadingState lang={lang} label={en ? "Loading accounts…" : "جارٍ تحميل الحسابات…"} />
        ) : accountsSource !== "live" ? (
          <UnreachableState
            lang={lang}
            hint={accountsError || (en ? "Owned accounts could not be loaded." : "تعذّر تحميل الحسابات المملوكة.")}
          />
        ) : loadingAccounts ? (
          <LoadingState lang={lang} label={en ? "Loading account challenge records…" : "جارٍ تحميل سجلات مسابقات الحسابات…"} />
        ) : mt5Accounts.length === 0 ? (
          <EmptyState
            lang={lang}
            title={en ? "No MT5 accounts" : "لا توجد حسابات MT5"}
            hint={en ? "Register an MT5 account before binding it to a competition." : "سجّل حساب MT5 قبل ربطه بمسابقة."}
          />
        ) : null}
      </Card>

      <Card>
        <SectionLabel lang={lang}>
          {en ? "MT5 OPERATOR DEFAULTS" : "افتراضات مشغّل MT5"}
        </SectionLabel>
        <p style={{ ...labelStyle, display: "block", maxWidth: 900, lineHeight: 1.6 }}>
          {en
            ? "Operator-authored defaults for MT5 accounts. They are not provider terms and never grant live trading authority."
            : "افتراضات مشغّل MT5 قابلة للتغيير. ليست شروط مزوّد ولا تمنح سلطة تداول حيّة."}
        </p>
        {operatorDefaultsError && (
          <div style={{ color: "#f87171", fontSize: "0.72rem", marginBottom: 8 }}>
            {operatorDefaultsError}
          </div>
        )}
        {operatorDefaults?.provider_verified === false && (
          <div style={{ fontSize: "0.72rem", marginBottom: 10 }}>
            <StateChip
              label={en ? "OPERATOR ONLY · NOT PROVIDER VERIFIED" : "للمشغل فقط · غير موثق كمزوّد"}
              color="#f59e0b"
            />
          </div>
        )}
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <Field label={en ? "Profit target (%)" : "هدف الربح (%)"} value={operatorProfit} onChange={setOperatorProfit} type="number" step="0.1" />
          <Field label={en ? "Daily loss (%)" : "الخسارة اليومية (%)"} value={operatorDailyLoss} onChange={setOperatorDailyLoss} type="number" step="0.1" />
          <Field label={en ? "Minimum trading days" : "أقل أيام التداول"} value={operatorDays} onChange={setOperatorDays} type="number" step="1" />
          <Field label={en ? "Maximum leverage" : "أقصى رافعة"} value={operatorLeverage} onChange={setOperatorLeverage} type="number" step="1" />
          <SelectField
            label={en ? "Drawdown basis" : "طريقة التراجع"}
            value={operatorDrawdown}
            options={["static", "floating", "trailing"]}
            onChange={setOperatorDrawdown}
          />
          <Field label={en ? "Allowed instruments" : "الأدوات المسموحة"} value={operatorInstruments} onChange={setOperatorInstruments} />
          <SelectField
            label={en ? "Overnight" : "التبييت"}
            value={operatorOvernight}
            options={["allowed", "denied", "crypto_only"]}
            onChange={setOperatorOvernight}
          />
          <SelectField
            label={en ? "Weekend" : "نهاية الأسبوع"}
            value={operatorWeekend}
            options={["allowed", "denied", "crypto_only"]}
            onChange={setOperatorWeekend}
          />
          <Field label={en ? "Source" : "المصدر"} value={operatorSource} onChange={setOperatorSource} />
        </div>
        <div style={{ marginTop: 12, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <Btn variant="primary" onClick={saveOperatorDefaults} disabled={operatorDefaultsBusy}>
            {operatorDefaultsBusy
              ? en ? "Saving…" : "جارٍ الحفظ…"
              : en ? "Save operator defaults" : "حفظ إعدادات المشغّل"}
          </Btn>
          <Btn variant="ghost" onClick={applyOperatorChoicesToPolicy} disabled={accountsSource !== "live"}>
            {en ? "Apply to policy form" : "تطبيق على نموذج السياسة"}
          </Btn>
        </div>
        <div style={{ marginTop: 8, fontSize: "0.7rem", color: "var(--muted-foreground)", lineHeight: 1.6 }}>
          {en
            ? "Manual choices are stored per account type as operator preferences (not provider-verified). Applying them prefills the policy form; authoritative provider sources are still required for provider policy facts."
            : "تُحفظ الاختيارات اليدوية لكل نوع حساب كتفضيلات مشغّل (غير موثقة من المزود). تطبيقها يعبئ نموذج السياسة مسبقاً؛ ولا تزال مصادر المزود الموثوقة مطلوبة لحقائق سياسة المزود."}
        </div>
      </Card>

      <Card>
        <SectionLabel lang={lang}>
          {en ? "PUBLIC FORTRADERS TOURNAMENT REFERENCE" : "مرجع مسابقات FORTRADERS العام"}
        </SectionLabel>
        <p style={{ ...labelStyle, display: "block", maxWidth: 900, lineHeight: 1.6 }}>
          {en
            ? "This public article gives generic guidance only. ForTraders says event settings and rules are shown in its dashboard; this reader cannot access those signed-in details and never imports this text into an account policy."
            : "تعرض المقالة العامة إرشادات عامة فقط. تذكر ForTraders أن إعدادات المسابقة وشروطها تظهر في لوحة الحساب؛ لا يستطيع هذا القارئ الوصول إلى التفاصيل التي تتطلب تسجيل الدخول، ولا يستورد النص إلى سياسة حساب."}
        </p>
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 10, fontSize: "0.72rem" }}>
          <a
            href="https://help.fortraders.com/en/articles/10066978-tournaments-for-traders"
            target="_blank"
            rel="noreferrer"
            style={{ color: "var(--primary)", textDecoration: "underline" }}
          >
            {en ? "Open public tournament guide" : "فتح دليل المسابقات العام"}
          </a>
          <a
            href="https://fortraders.com/tournaments-terms-conditions"
            target="_blank"
            rel="noreferrer"
            style={{ color: "var(--primary)", textDecoration: "underline" }}
          >
            {en ? "Open Tournament Terms & Conditions" : "فتح شروط وأحكام المسابقات"}
          </a>
          <a
            href="https://app.fortraders.com/trading/challenges"
            target="_blank"
            rel="noreferrer"
            style={{ color: "var(--primary)", textDecoration: "underline" }}
          >
            {en ? "Open signed-in challenge dashboard" : "فتح لوحة المسابقات بعد تسجيل الدخول"}
          </a>
          <button
            type="button"
            disabled={loadingReference || accountsSource !== "live"}
            onClick={() => setReferenceVersion((current) => current + 1)}
            style={{ ...inputStyle, width: "auto", minWidth: 0, cursor: "pointer" }}
          >
            {loadingReference
              ? (en ? "Reading…" : "جارٍ القراءة…")
              : (en ? "Refresh public reference" : "تحديث المرجع العام")}
          </button>
        </div>
        {loadingReference && (
          <LoadingState lang={lang} label={en ? "Reading the public guide…" : "جارٍ قراءة الدليل العام…"} />
        )}
        {referenceError && <div role="alert" style={{ color: "#f87171" }}>{referenceError}</div>}
        {publicReference && (
          <details>
            <summary style={{ cursor: "pointer" }}>
              {en ? "Fetched generic guidance" : "الإرشادات العامة التي جُلبت"}
              {" · "}
              {publicReference.fetched_at}
            </summary>
            <div style={{ marginTop: 8, fontSize: "0.72rem", lineHeight: 1.6 }}>
              <a
                href={publicReference.source_url}
                target="_blank"
                rel="noreferrer"
                style={{ color: "var(--primary)", overflowWrap: "anywhere" }}
              >
                {publicReference.source_url}
              </a>
              <pre style={{
                whiteSpace: "pre-wrap",
                overflowWrap: "anywhere",
                font: "inherit",
                marginTop: 8,
              }}>
                {publicReference.content}
              </pre>
              <div style={{ color: "var(--muted-foreground)" }}>
                {en
                  ? "Generic reference only · not imported into policy · no enrollment or trade authorization"
                  : "مرجع عام فقط · لم يُستورد إلى السياسة · لا يثبت التسجيل ولا يفوض التداول"}
              </div>
            </div>
          </details>
        )}
      </Card>

      <Card>
        <SectionLabel lang={lang}>
          {en ? "CHALLENGE WINDOW & CLOCK (CONNECTED ACCOUNT)" : "نافذة المسابقة والساعة (الحساب المتصل)"}
        </SectionLabel>
        <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", margin: "6px 0 10px" }}>
          {en
            ? "Read-only observations. A closed window, an unknown broker clock, or an unreachable API all block new entries; none of them authorizes a trade."
            : "ملاحظات للقراءة فقط. إغلاق النافذة أو جهل ساعة الخادم أو تعذر الوصول للواجهة يمنع فتح مراكز جديدة، ولا أي منها يفوض صفقة."}
        </div>
        {challengeWindowError && <div style={{ color: "#f87171", fontSize: "0.72rem" }}>{challengeWindowError}</div>}
        {challengeStatusError && <div style={{ color: "#f87171", fontSize: "0.72rem" }}>{challengeStatusError}</div>}
        {challengeWindow ? (
          <div style={{ display: "grid", gap: 8, fontSize: "0.72rem" }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <StateChip
                label={challengeWindow.window_open
                  ? (en ? "WINDOW OPEN" : "النافذة مفتوحة")
                  : (en ? "WINDOW CLOSED / UNKNOWN" : "النافذة مغلقة / غير معروفة")}
                color={challengeWindow.window_open ? toneColors.ok : toneColors.danger}
              />
              <StateChip
                label={challengeWindow.clock_known
                  ? (en ? "CLOCK KNOWN" : "الساعة معروفة")
                  : (en ? "CLOCK UNKNOWN · FAIL-CLOSED" : "الساعة غير معروفة · إيقاف آمن")}
                color={challengeWindow.clock_known ? toneColors.ok : "#f59e0b"}
              />
              <StateChip
                label={challengeWindow.can_open_new_position
                  ? (en ? "ENTRIES PERMITTED BY WINDOW" : "فتح المراكز مسموح حسب النافذة")
                  : (en ? "ENTRIES BLOCKED" : "فتح المراكز ممنوع")}
                color={challengeWindow.can_open_new_position ? toneColors.ok : toneColors.danger}
              />
              {challengeWindow.applies !== undefined && (
                <StateChip
                  label={challengeWindow.applies
                    ? (en ? "TOURNAMENT APPLIES" : "المسابقة تنطبق")
                    : (en ? "NOT A TOURNAMENT ACCOUNT" : "ليس حساب مسابقة")}
                  color={challengeWindow.applies ? toneColors.ok : "var(--muted-foreground)"}
                />
              )}
              <StateChip label={en ? "OBSERVATION ONLY · NOT AUTHORISATION" : "ملاحظة فقط · ليست تفويضاً"} color="var(--muted-foreground)" />
            </div>
            {(challengeWindow.opens_at || challengeWindow.closes_at) && (
              <div>
                {en ? "Window" : "الفترة"}: {challengeWindow.opens_at || "—"} → {challengeWindow.closes_at || "—"}
              </div>
            )}
            {(challengeWindow.refusal_reason || challengeWindow.reason || challengeWindow.detail) && (
              <div style={{ color: "#f59e0b" }}>
                {en ? "Refusal" : "السبب"}: {challengeWindow.refusal_reason || challengeWindow.reason}
                {challengeWindow.detail ? ` — ${challengeWindow.detail}` : ""}
              </div>
            )}
            {(challengeWindow.server_utc_offset_hours !== undefined
              || challengeWindow.window_utc_offset_hours !== undefined) && (
              <div style={{ color: "var(--muted-foreground)" }}>
                {en ? "Clock basis" : "أساس الساعة"}: {en ? "broker" : "الخادم"} {" "}
                {challengeWindow.server_utc_offset_hours ?? "?"} (
                {challengeWindow.server_utc_offset_source || (en ? "unsourced" : "بدون مصدر")}) · {" "}
                {en ? "event" : "الفعالية"} {challengeWindow.window_utc_offset_hours ?? "?"} (
                {challengeWindow.window_utc_offset_source || (en ? "unsourced" : "بدون مصدر")})
              </div>
            )}
          </div>
        ) : accountsSource === "live" && !challengeWindowError ? (
          <LoadingState lang={lang} label={en ? "Reading challenge window…" : "جارٍ قراءة نافذة المسابقة…"} />
        ) : null}
        {challengeStatus && (
          <div style={{ marginTop: 10, borderTop: "1px solid var(--border)", paddingTop: 10, fontSize: "0.72rem" }}>
            <strong>{en ? "Connected-account status" : "حالة الحساب المتصل"}:</strong>{" "}
            {challengeStatus.observed
              ? (en ? "observed" : "تمت المراقبة")
              : (en ? "NOT OBSERVED / UNAVAILABLE" : "لم تتم المراقبة / غير متاح")}
            {challengeStatus.decision?.permission ? ` · ${challengeStatus.decision.permission}` : ""}
            {challengeStatus.headroom?.policy_known !== undefined
              ? ` · ${en ? "policy known" : "السياسة معروفة"}: ${challengeStatus.headroom.policy_known}`
              : ""}
            {challengeStatus.refusal_reason ? ` · ${challengeStatus.refusal_reason}` : ""}
          </div>
        )}
        {entitlements && (
          <div style={{ marginTop: 10, borderTop: "1px solid var(--border)", paddingTop: 10, fontSize: "0.72rem" }}>
            <strong>{en ? "Effective entitlements" : "الصلاحيات الفعّالة"}:</strong>{" "}
            {Object.entries(entitlements.entitlements || {})
              .filter(([, granted]) => granted === true)
              .map(([name]) => name).join(", ")
              || (en ? "none" : "لا شيء")}
            <div style={{ color: "var(--muted-foreground)" }}>
              {en ? "Commercial product record" : "سجل المنتجات التجاري"}: {" "}
              {(entitlements.product_entitlements || []).join(", ")
                || (en ? "none" : "لا شيء")}
              {entitlements.owner_override ? ` · ${en ? "owner override" : "تجاوز المالك"}` : ""}
            </div>
            {(() => {
              const effective = new Set(Object.entries(entitlements.entitlements || {})
                .filter(([, granted]) => granted === true).map(([name]) => name));
              const product = new Set(entitlements.product_entitlements || []);
              const differs = effective.size !== product.size
                || [...effective].some((name) => !product.has(name));
              return differs ? (
                <div style={{ color: "#f59e0b" }}>
                  {en
                    ? "Effective authority differs from the product record. The server's effective set is what governs refusals here."
                    : "الصلاحية الفعّالة تختلف عن سجل المنتج. المجموعة الفعّالة على الخادم هي التي تحدد الرفض هنا."}
                </div>
              ) : null;
            })()}
          </div>
        )}
      </Card>

      {policyError && (
        <Card><div style={{ color: "#f87171" }}>{policyError}</div></Card>
      )}
      {accountsSource === "live" && policies && policyGroups.size === 0 && (
        <Card><EmptyState lang={lang} title={en ? "No competition policies or bindings" : "لا توجد سياسات أو روابط مسابقات"} hint={en ? "Register a sourced policy version below, then bind an owned MT5 account." : "سجّل إصدار سياسة موثقاً أدناه، ثم اربط حساب MT5 مملوكاً."} /></Card>
      )}
      {Array.from(policyGroups.values()).map((group) => (
        <Card key={groupKey(group.provider, group.program, group.server)}>
          <SectionLabel lang={lang}>{en ? "COMPETITION · MT5 SERVER" : "المسابقة · خادم MT5"}</SectionLabel>
          <h3 style={{ fontFamily: fd(lang), margin: "4px 0" }}>{group.program}</h3>
          <div style={{ color: "var(--muted-foreground)", fontSize: "0.72rem" }}>
            {group.provider} · {group.server || (en ? "server not scoped" : "الخادم غير محدد")}
          </div>
          {group.policies.length === 0 ? (
            <div style={{ color: "#f59e0b", marginTop: 10 }}>
              {en ? "No policy version matches this binding and server." : "لا يوجد إصدار سياسة يطابق هذا الربط والخادم."}
            </div>
          ) : [...group.policies]
            .sort((a, b) => b.policy_version.localeCompare(a.policy_version))
            .map((policy) => renderPolicy(policy, group))}
          {group.accounts.map((row) => row.error && (
            <div key={row.account.account_id} style={{ color: "#f87171", marginTop: 8 }}>
              {row.account.venue_login}: {row.error}
            </div>
          ))}
        </Card>
      ))}

      {accountsSource === "live" && !loadingAccounts && accountStates.some((row) => !row.data && row.error) && (
        <Card>
          <SectionLabel lang={lang}>{en ? "ACCOUNT READ ERRORS" : "أخطاء قراءة الحسابات"}</SectionLabel>
          {accountStates.filter((row) => row.error).map((row) => (
            <div key={row.account.account_id} style={{ color: "#f87171", fontSize: "0.72rem" }}>
              {row.account.venue_login} · {row.error}
            </div>
          ))}
        </Card>
      )}

      <Card>
        <SectionLabel lang={lang}>{en ? "ACCOUNT BINDING & BASELINE" : "ربط الحساب وخط الأساس"}</SectionLabel>
        {mt5Accounts.length === 0 ? (
          <EmptyState lang={lang} title={en ? "MT5 account required" : "يلزم حساب MT5"} hint={en ? "Add an owned MT5 account to manage its competition binding and baseline." : "أضف حساب MT5 مملوكاً لإدارة ربطه وخط أساسه."} />
        ) : (
          <>
            <SelectField
              label={en ? "Owned MT5 account" : "حساب MT5 مملوك"}
              value={selectedAccountId}
              options={["", ...mt5Accounts.map((account) => account.account_id)]}
              onChange={setSelectedAccountId}
            />
            {selected && (
              <>
                <div style={{ margin: "8px 0", color: "var(--muted-foreground)", fontSize: "0.72rem" }}>
                  {selected.account.display_name || selected.account.venue_login} · {selected.account.venue_login} · {selected.account.venue_server}
                </div>
                {selected.error ? (
                  <div style={{ color: "#f87171" }}>{selected.error}</div>
                ) : selectedData && (
                  <>
                    {selectedData.binding_conflict && (
                      <div style={{ color: "#f87171" }}>
                        {en ? "Multiple legacy bindings match this login/server. Writes are blocked until the conflict is resolved." : "تطابق عدة روابط قديمة مع الدخول والخادم. أُوقفت التعديلات حتى حل التعارض."}
                      </div>
                    )}
                    {selectedData.baseline_ambiguous && (
                      <div style={{ color: "#f87171" }}>
                        {en ? "The baseline is keyed by login, and this login exists on multiple servers. Baseline writes are blocked." : "خط الأساس مرتبط برقم الدخول، وهذا الرقم موجود على عدة خوادم. أُوقفت كتابة خط الأساس."}
                      </div>
                    )}
                    <div style={{ margin: "10px 0", padding: 10, background: "var(--muted)", borderRadius: 6, fontSize: "0.72rem" }}>
                      <strong>{en ? "Current binding" : "الربط الحالي"}:</strong>{" "}
                      {selectedData.binding
                        ? `${selectedData.binding.provider} · ${selectedData.binding.program} · ${selectedData.binding.source}`
                        : (en ? "Unbound" : "غير مرتبط")}
                      <br />
                      <strong>{en ? "Baseline" : "خط الأساس"}:</strong>{" "}
                      {selectedData.baseline.origin} · {selectedData.baseline.start_equity ?? (en ? "unknown" : "غير معروف")} · {selectedData.baseline.gradeable ? (en ? "gradeable" : "قابل للتقييم") : (en ? "not gradeable" : "غير قابل للتقييم")}
                      {selectedData.baseline.reason && <div>{selectedData.baseline.reason}</div>}
                      {sourceLine(en ? "Baseline source" : "مصدر خط الأساس", selectedData.baseline.source)}
                    </div>
                    <div style={{ margin: "10px 0", padding: 10, borderTop: "1px solid var(--border)", fontSize: "0.72rem" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                        <SectionLabel lang={lang}>{en ? "LIVE EXECUTION READINESS" : "جاهزية التنفيذ الحي"}</SectionLabel>
                        <StateChip
                          label={statusLabel(
                            selectedData.execution_readiness.ready ? "LIVE" : "BLOCKED",
                            lang,
                          )}
                          color={selectedData.execution_readiness.ready
                            ? toneColors.ok
                            : toneColors.danger}
                        />
                      </div>
                      {selectedData.execution_readiness.blockers.length === 0 ? (
                        <div>{en ? "No readiness blocker is reported." : "لا توجد عوائق جاهزية معلن عنها."}</div>
                      ) : (
                        <div style={{ display: "grid", gap: 6 }}>
                          {selectedData.execution_readiness.blockers.map((blocker) => (
                            <div key={blocker.code} style={{ color: "var(--muted-foreground)" }}>
                              <strong>{blocker.code}</strong>
                              {blocker.detail ? ` — ${blocker.detail}` : ""}
                              {blocker.missing_rules?.length
                                ? `: ${blocker.missing_rules.join(", ")}`
                                : ""}
                                  {typeof blocker.enabled_binding_count === "number"
                                    ? ` (${en ? "enabled bindings" : "الربطات المفعلة"}: ${blocker.enabled_binding_count}`
                                    : ""}
                                  {typeof blocker.paper_stage_count === "number"
                                    ? `, ${en ? "paper" : "ورقي"}: ${blocker.paper_stage_count})`
                                    : typeof blocker.enabled_binding_count === "number"
                                      ? ")"
                                      : ""}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </>
                )}
              </>
            )}

            <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 12 }}>
              <SectionLabel lang={lang}>{en ? "BIND TO A COMPETITION" : "الربط بمسابقة"}</SectionLabel>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <Field label={en ? "Provider" : "المزوّد"} value={bindingProvider} onChange={setBindingProvider} />
                <Field label={en ? "Competition / program" : "المسابقة / البرنامج"} value={bindingProgram} onChange={setBindingProgram} />
                <Field label={en ? "Enrollment source" : "مصدر التسجيل"} value={bindingSource} onChange={setBindingSource} placeholder={en ? "official receipt / operator evidence" : "إيصال رسمي / دليل المشغّل"} />
              </div>
              {selectedBindingDiffers && (
                <label style={{ display: "flex", gap: 7, alignItems: "center", marginTop: 8, fontSize: "0.72rem" }}>
                  <input type="checkbox" checked={replaceBinding} onChange={(event) => setReplaceBinding(event.target.checked)} />
                  {en ? "Explicitly replace the existing event binding" : "استبدال ربط المسابقة الحالي صراحةً"}
                </label>
              )}
              {replaceBinding && <Field label={en ? "Replacement reason" : "سبب الاستبدال"} value={bindingReason} onChange={setBindingReason} />}
              <div style={{ marginTop: 8, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
                <Btn variant="primary" onClick={bindAccount} disabled={busy || !selected || selectedData?.binding_conflict}>
                  {en ? "Save binding" : "حفظ الربط"}
                </Btn>
                {(selectedData?.binding || selectedData?.binding_conflict) && (
                  <>
                    <Field label={en ? "Removal reason" : "سبب الإزالة"} value={unbindReason} onChange={setUnbindReason} />
                    <Btn variant="danger" onClick={unbindAccount} disabled={busy || !selected}>
                      {en ? "Remove binding" : "إزالة الربط"}
                    </Btn>
                  </>
                )}
              </div>
            </div>

            <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 12 }}>
              <SectionLabel lang={lang}>{en ? "DECLARE OPENING BASELINE" : "تسجيل خط أساس البداية"}</SectionLabel>
              <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
                {en ? "The amount must be the account's actual opening balance from provider evidence. Checking verified is your assertion that the source document is in hand; an asserted baseline remains ungradeable." : "يجب أن يكون المبلغ رصيد الحساب الفعلي عند البداية وفق دليل المزوّد. تحديد التحقق إقرار منك بأن المستند أمامك؛ ويظل خط الأساس غير الموثق غير قابل للتقييم."}
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
                <Field label={en ? "Opening balance" : "رصيد البداية"} type="number" step="any" value={baselineAmount} onChange={setBaselineAmount} />
                <Field label={en ? "Balance source" : "مصدر الرصيد"} value={baselineSource} onChange={setBaselineSource} />
              </div>
              <label style={{ display: "flex", gap: 7, alignItems: "center", marginTop: 8, fontSize: "0.72rem" }}>
                <input type="checkbox" checked={baselineVerified} onChange={(event) => setBaselineVerified(event.target.checked)} />
                {en ? "I verified the opening balance against the cited source" : "تحققت من رصيد البداية بمقارنته بالمصدر المذكور"}
              </label>
              {selectedBaselineDeclared && (
                <label style={{ display: "flex", gap: 7, alignItems: "center", marginTop: 8, fontSize: "0.72rem" }}>
                  <input type="checkbox" checked={replaceBaseline} onChange={(event) => setReplaceBaseline(event.target.checked)} />
                  {en ? "Explicitly replace the declared baseline" : "استبدال خط الأساس المعلن صراحةً"}
                </label>
              )}
              {replaceBaseline && <Field label={en ? "Replacement reason" : "سبب الاستبدال"} value={baselineReason} onChange={setBaselineReason} />}
              <div style={{ marginTop: 8 }}>
                <Btn variant="primary" onClick={declareBaseline} disabled={busy || !selected || selectedData?.baseline_ambiguous}>
                  {en ? "Save baseline" : "حفظ خط الأساس"}
                </Btn>
              </div>
            </div>
          </>
        )}
      </Card>

      <Card>
        <SectionLabel lang={lang}>{en ? "REGISTER A NEW POLICY VERSION" : "تسجيل إصدار سياسة جديد"}</SectionLabel>
        <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", marginBottom: 10 }}>
          {en ? "A version is append-only. Every known number or restriction needs its own source; use Unknown when evidence is absent and Not applicable only when the cited terms establish absence. No clock offset is prefilled." : "الإصدار يُضاف ولا يُستبدل. يحتاج كل رقم أو قيد معلوم إلى مصدره؛ استخدم «غير معروف» عند غياب الدليل و«لا ينطبق» فقط إذا أثبتت الشروط ذلك. لا توجد إزاحة ساعة معبأة مسبقاً."}
        </div>
        <div style={{ display: "grid", gap: 8 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
            <SelectField
              label={en ? "Account type" : "نوع الحساب"}
              value={policyAccountType}
              options={operatorAccountTypes.length ? operatorAccountTypes : [...accountTypeOptions]}
              onChange={setPolicyAccountType}
            />
            <Field label={en ? "Provider" : "المزوّد"} value={provider} onChange={setProvider} />
            <Field label={en ? "Competition / program" : "المسابقة / البرنامج"} value={program} onChange={setProgram} />
            <Field label={en ? "Immutable version label" : "مُعرّف النسخة غير القابل للتغيير"} value={policyVersion} onChange={setPolicyVersion} />
            <Field label={en ? "MT5 server" : "خادم MT5"} value={policyServer} onChange={setPolicyServer} />
            <Field label={en ? "Server source" : "مصدر الخادم"} value={policyServerSource} onChange={setPolicyServerSource} />
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <Btn variant="ghost" onClick={applyOperatorChoicesToPolicy} disabled={accountsSource !== "live"}>
              {en ? "Load manual choices for selected account type" : "تحميل الاختيارات اليدوية لنوع الحساب المحدد"}
            </Btn>
            <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              {en
                ? "Manual choices prefill the form by account type. They do not replace provider-verified evidence."
                : "الاختيارات اليدوية تعبئ النموذج مسبقاً بحسب نوع الحساب، ولا تُغني عن أدلة المزود الموثوقة."}
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Field label={en ? "Account size" : "حجم الحساب"} type="number" step="any" value={accountSize} onChange={setAccountSize} />
            <Field label={en ? "Account-size source" : "مصدر حجم الحساب"} value={accountSizeSource} onChange={setAccountSizeSource} />
            <Field label={en ? "Effective from" : "ساري من"} type="datetime-local" value={effectiveFrom} onChange={setEffectiveFrom} />
            <Field label={en ? "Effective until" : "ساري حتى"} type="datetime-local" value={effectiveUntil} onChange={setEffectiveUntil} />
            <Field label={en ? "Window source" : "مصدر الفترة"} value={effectiveWindowSource} onChange={setEffectiveWindowSource} />
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Field label={en ? "Event UTC offset (hours)" : "إزاحة ساعة الفعالية (ساعات)"} type="number" step="0.25" value={windowOffset} onChange={setWindowOffset} />
            <Field label={en ? "Event-clock source" : "مصدر ساعة الفعالية"} value={windowOffsetSource} onChange={setWindowOffsetSource} />
            <Field label={en ? "MT5 server UTC offset (hours)" : "إزاحة خادم MT5 عن UTC (ساعات)"} type="number" step="0.25" value={serverOffset} onChange={setServerOffset} />
            <Field label={en ? "Server-clock source" : "مصدر ساعة الخادم"} value={serverOffsetSource} onChange={setServerOffsetSource} />
          </div>
          <SectionLabel lang={lang}>{en ? "NUMERIC RULES" : "القواعد الرقمية"}</SectionLabel>
          {numericRules.map(({ key, en: enLabel, ar: arLabel }) => (
            <div key={key} style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
                <SelectField
                  label={en ? enLabel : arLabel}
                  value={rules[key].status}
                  options={["unknown", "known", "not_applicable"]}
                  onChange={(value) => setNumericRule(key, "status", value as RuleDraft["status"])}
                />
                {rules[key].status === "known" && (
                  <Field label={en ? "Value" : "القيمة"} type="number" step="any" value={rules[key].value} onChange={(value) => setNumericRule(key, "value", value)} />
                )}
                {rules[key].status !== "unknown" && (
                  <Field label={en ? "Rule source" : "مصدر القاعدة"} value={rules[key].source} onChange={(value) => setNumericRule(key, "source", value)} />
                )}
                {rules[key].status !== "known" && (
                  <Field label={en ? "Note" : "ملاحظة"} value={rules[key].note} onChange={(value) => setNumericRule(key, "note", value)} />
                )}
              </div>
            </div>
          ))}
          <SectionLabel lang={lang}>{en ? "RESTRICTIONS & ADDITIONAL TERMS" : "القيود والشروط الإضافية"}</SectionLabel>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <SelectField label={en ? "Drawdown type" : "نوع التراجع"} value={drawdownType || "unknown"} options={["unknown", "static", "floating", "trailing"]} onChange={(value) => setDrawdownType(value === "unknown" ? "" : value)} />
            {drawdownType && <Field label={en ? "Drawdown-type source" : "مصدر نوع التراجع"} value={drawdownTypeSource} onChange={setDrawdownTypeSource} />}
            <Field label={en ? "Consistency rule (%)" : "قاعدة الاتساق (%)"} type="number" step="any" value={consistencyRule} onChange={setConsistencyRule} />
            {consistencyRule && <Field label={en ? "Consistency source" : "مصدر الاتساق"} value={consistencyRuleSource} onChange={setConsistencyRuleSource} />}
            <Field label={en ? "Maximum lot" : "أقصى لوت"} type="number" step="any" value={maxLot} onChange={setMaxLot} />
            {maxLot && <Field label={en ? "Lot-limit source" : "مصدر حد اللوت"} value={maxLotSource} onChange={setMaxLotSource} />}
            <Field label={en ? "Margin stop-out (%)" : "إيقاف الهامش (%)"} type="number" step="any" value={stopOut} onChange={setStopOut} />
            {stopOut && <Field label={en ? "Stop-out source" : "مصدر الإيقاف"} value={stopOutSource} onChange={setStopOutSource} />}
            <Field label={en ? "Internal margin floor (%)" : "حد الهامش الداخلي (%)"} type="number" step="any" value={internalMarginFloor} onChange={setInternalMarginFloor} />
            {internalMarginFloor && <Field label={en ? "Internal-floor source" : "مصدر الحد الداخلي"} value={internalMarginFloorSource} onChange={setInternalMarginFloorSource} />}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <SelectField label={en ? "Default instrument rule" : "القاعدة الافتراضية للأدوات"} value={instrumentDefault} options={restrictionOptions} onChange={setInstrumentDefault} />
            <Field label={en ? "Instrument source" : "مصدر الأدوات"} value={instrumentSource} onChange={setInstrumentSource} />
            <Field label={en ? "Allowed symbols (comma-separated)" : "الرموز المسموحة (مفصولة بفواصل)"} value={allowedSymbols} onChange={setAllowedSymbols} />
            <Field label={en ? "Denied symbols (comma-separated)" : "الرموز الممنوعة (مفصولة بفواصل)"} value={deniedSymbols} onChange={setDeniedSymbols} />
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <SelectField label={en ? "News rule" : "قاعدة الأخبار"} value={newsMode} options={restrictionOptions} onChange={setNewsMode} />
            <Field label={en ? "News source" : "مصدر الأخبار"} value={newsSource} onChange={setNewsSource} />
            <Field label={en ? "Minutes before" : "دقائق قبل الخبر"} type="number" step="any" value={newsBefore} onChange={setNewsBefore} />
            <Field label={en ? "Minutes after" : "دقائق بعد الخبر"} type="number" step="any" value={newsAfter} onChange={setNewsAfter} />
            <SelectField label={en ? "Overnight" : "التبييت"} value={overnight} options={restrictionOptions} onChange={setOvernight} />
            <Field label={en ? "Overnight source" : "مصدر التبييت"} value={overnightSource} onChange={setOvernightSource} />
            <SelectField label={en ? "Weekend" : "نهاية الأسبوع"} value={weekend} options={restrictionOptions} onChange={setWeekend} />
            <Field label={en ? "Weekend source" : "مصدر نهاية الأسبوع"} value={weekendSource} onChange={setWeekendSource} />
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Field label={en ? "Weekend close lead (minutes)" : "مهلة إغلاق نهاية الأسبوع (دقائق)"} type="number" step="any" value={weekendLead} onChange={setWeekendLead} />
            {weekendLead && <Field label={en ? "Close-window source" : "مصدر نافذة الإغلاق"} value={weekendLeadSource} onChange={setWeekendLeadSource} />}
            <Field label={en ? "Weekend risk multiplier" : "مضاعف مخاطر نهاية الأسبوع"} type="number" step="any" value={weekendMultiplier} onChange={setWeekendMultiplier} />
            {weekendMultiplier && <Field label={en ? "Multiplier source" : "مصدر المضاعف"} value={weekendMultiplierSource} onChange={setWeekendMultiplierSource} />}
          </div>
          <TextArea
            label={en
              ? "Observed MT5 symbol schedules (JSON object)"
              : "جداول رموز MT5 المرصودة (كائن JSON)"}
            value={symbolSchedules}
            onChange={setSymbolSchedules}
          />
          <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
            {en
              ? "Optional terminal observations keyed by symbol; each entry needs observed_close and observed_at, with optional next_open and source."
              : "رصد اختياري من الطرفية بمفتاح الرمز؛ يحتاج كل سجل observed_close وobserved_at، مع next_open وsource اختياريين."}
          </div>
          <TextArea label={en ? "Notes" : "ملاحظات"} value={notes} onChange={setNotes} />
          <div>
            <Btn variant="primary" onClick={registerPolicy} disabled={busy}>
              {en ? "Register immutable policy version" : "تسجيل إصدار سياسة جديد"}
            </Btn>
          </div>
        </div>
      </Card>

      {(actionError || actionNote || actionWarning) && (
        <Card>
          {actionError && <div style={{ color: "#f87171" }}>{actionError}</div>}
          {actionWarning && <div style={{ color: "#f59e0b" }}>{actionWarning}</div>}
          {actionNote && <div style={{ color: "#22c55e" }}>{actionNote}</div>}
        </Card>
      )}
      {policies === null && accountsSource === "live" && !policyError && (
        <LoadingState lang={lang} label={en ? "Loading versioned policies…" : "جارٍ تحميل إصدارات السياسات…"} />
      )}
    </div>
  );
}
