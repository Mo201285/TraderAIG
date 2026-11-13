import { useEffect, useState } from "react";
import type {
  AccountChallengeView,
  AccountRow,
  ChallengePolicyRecord,
  ChallengeRuleValue,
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
    return { value: rule?.note || "Unknown", source: rule?.source || "" };
  }
  if (rule.status === "not_applicable") {
    return { value: "Not applicable", source: rule.source || "" };
  }
  const raw = typeof rule.value === "number" ? rule.value : null;
  return {
    value: raw === null ? "Unknown" : `${percent ? `${raw * 100}%` : raw}`,
    source: rule.source || "",
  };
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
  const [accountStates, setAccountStates] = useState<AccountState[]>([]);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);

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
    await mutate(
      () => api.declareAccountChallengeBaseline({
        account_id: selected.account.account_id,
        start_equity: amount,
        source: baselineSource.trim(),
        verified: baselineVerified,
        replace_existing: replaceBaseline,
        reason: baselineReason.trim(),
      }),
      en ? "Challenge baseline saved." : "حُفظ خط أساس المسابقة.",
    );
  };

  const registerPolicy = async () => {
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
      const draft = rules[key];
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
        instrumentDefault !== "unknown" || allowedSymbols.trim() || deniedSymbols.trim()
          ? "known" : "unknown",
        instrumentSource],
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
    if ((drawdownType && !drawdownTypeSource.trim())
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
      policy_version: policyVersion.trim(),
      account_size: size,
      account_size_source: accountSizeSource.trim(),
      server: policyServer.trim(),
      server_source: policyServerSource.trim(),
      effective_from: effectiveFrom || undefined,
      effective_until: effectiveUntil || undefined,
      effective_window_source: effectiveWindowSource.trim() || undefined,
      ...numericPayload,
      drawdown_type: drawdownType || undefined,
      drawdown_type_source: drawdownTypeSource.trim() || undefined,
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
        default: instrumentDefault,
        source: instrumentSource.trim() || undefined,
        allowed_symbols: allowedSymbols.split(",").map((item) => item.trim()).filter(Boolean),
        denied_symbols: deniedSymbols.split(",").map((item) => item.trim()).filter(Boolean),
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
    return (
      <div key={`${policy.policy_version}:${policy.server || ""}`} style={{ borderTop: "1px solid var(--border)", paddingTop: 10, marginTop: 10 }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          <strong style={{ fontFamily: fd(lang) }}>
            {en ? "Version" : "الإصدار"} {policy.policy_version}
          </strong>
          <StateChip
            label={policy.is_fully_resolved
              ? (en ? "RESOLVED" : "مكتمل")
              : (en ? "INCOMPLETE · RESTRICTIVE" : "ناقص · مقيّد")}
            color={policy.is_fully_resolved ? "#22c55e" : "#f59e0b"}
          />
        </div>
        <div style={{ display: "grid", gap: 5, marginTop: 8 }}>
          <div>{en ? "Account size" : "حجم الحساب"}: {policy.account_size ?? "—"}</div>
          {sourceLine(en ? "Size source" : "مصدر الحجم", policy.account_size_source)}
          <div>{en ? "MT5 server" : "خادم MT5"}: {policy.server || (en ? "not specified" : "غير محدد")}</div>
          {sourceLine(en ? "Server source" : "مصدر الخادم", policy.server_source)}
          <div>{en ? "Effective window" : "فترة السريان"}: {policy.effective_from || "—"} → {policy.effective_until || "—"}</div>
          {sourceLine(en ? "Window source" : "مصدر الفترة", policy.effective_window_source)}
          <div>{en ? "Drawdown basis" : "طريقة قياس التراجع"}: {policy.drawdown_type || (en ? "unknown" : "غير معروف")}</div>
          {sourceLine(en ? "Drawdown source" : "مصدر التراجع", policy.drawdown_type_source)}
          {primaryRules.map((item) => (
            <div key={item.label}>
              <strong>{item.label}:</strong> {item.value}
              {item.source && <div style={{ marginInlineStart: 10 }}>{sourceLine(en ? "Source" : "المصدر", item.source)}</div>}
            </div>
          ))}
          <div>{en ? "Consistency rule" : "قاعدة الاتساق"}: {policy.consistency_rule == null ? (en ? "unknown" : "غير معروف") : `${policy.consistency_rule * 100}%`}</div>
          {sourceLine(en ? "Consistency source" : "مصدر الاتساق", policy.consistency_rule_source)}
          <div>{en ? "Instruments" : "الأدوات"}: {policy.instruments?.default || "unknown"} · {[
            ...(policy.instruments?.allowed_symbols || []).map((symbol) => `+${symbol}`),
            ...(policy.instruments?.denied_symbols || []).map((symbol) => `−${symbol}`),
          ].join(", ") || (en ? "no symbol list" : "لا توجد قائمة رموز")}</div>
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
                {selectedData?.binding && (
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
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Field label={en ? "Provider" : "المزوّد"} value={provider} onChange={setProvider} />
            <Field label={en ? "Competition / program" : "المسابقة / البرنامج"} value={program} onChange={setProgram} />
            <Field label={en ? "Immutable version label" : "معرّف الإصدار غير القابل للاستبدال"} value={policyVersion} onChange={setPolicyVersion} />
            <Field label={en ? "MT5 server" : "خادم MT5"} value={policyServer} onChange={setPolicyServer} />
            <Field label={en ? "Server source" : "مصدر الخادم"} value={policyServerSource} onChange={setPolicyServerSource} />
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

      {(actionError || actionNote) && (
        <Card>
          {actionError && <div style={{ color: "#f87171" }}>{actionError}</div>}
          {actionNote && <div style={{ color: "#22c55e" }}>{actionNote}</div>}
        </Card>
      )}
      {policies === null && accountsSource === "live" && !policyError && (
        <LoadingState lang={lang} label={en ? "Loading versioned policies…" : "جارٍ تحميل إصدارات السياسات…"} />
      )}
    </div>
  );
}
