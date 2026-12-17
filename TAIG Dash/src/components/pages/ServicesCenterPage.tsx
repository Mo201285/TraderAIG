import type { AccountRow, Language } from "../../types";
import { api, useData } from "../../lib/useData";
import {
  Card,
  EmptyState,
  LoadingState,
  PageHeader,
  SectionLabel,
  SourceBadge,
  StateChip,
  UnreachableState,
  ff,
} from "../ui/shared";

type DataSource = "live" | "mock" | "loading";

const PLAN_FEATURES_AR: Record<string, string> = {
  "Read-only governance view": "عرض الحوكمة للقراءة فقط",
  "Trading + risk control": "التداول والتحكم بالمخاطر",
  "Copy / multi-account": "النسخ وتعدد الحسابات",
  "Multi-account consolidation": "تجميع الحسابات المتعددة",
  "API access": "الوصول إلى الواجهة البرمجية",
  "Risk policy management": "إدارة سياسة المخاطر",
};

const STATUS_AR: Record<string, string> = {
  active: "نشط",
  cancelled: "ملغى",
  expired: "منتهي",
  failed: "فشل",
  grace_period: "فترة سماح",
  inactive: "غير نشط",
  pending: "قيد الانتظار",
  refunded: "مسترد",
  succeeded: "ناجح",
  suspended: "موقوف",
};

function statusColor(status: string): string {
  switch (status.toLowerCase()) {
    case "active":
      return "#22c55e";
    case "grace_period":
    case "pending":
      return "#f59e0b";
    case "succeeded":
      return "#22c55e";
    case "refunded":
      return "#60a5fa";
    case "failed":
    case "cancelled":
    case "expired":
    case "inactive":
    case "suspended":
      return "#ef4444";
    default:
      return "var(--muted-foreground)";
  }
}

function statusLabel(status: string, lang: Language): string {
  const key = status.toLowerCase();
  return lang === "ar"
    ? STATUS_AR[key] ?? status.replace(/_/g, " ")
    : status.replace(/_/g, " ").toUpperCase();
}

function SourceState({
  source,
  error,
  lang,
}: {
  source: DataSource;
  error?: string;
  lang: Language;
}) {
  const en = lang === "en";
  if (source === "loading") {
    return <LoadingState label={en ? "Loading from the API…" : "جارٍ التحميل من الواجهة البرمجية…"} lang={lang} />;
  }
  if (source === "live") return null;
  return (
    <div>
      <UnreachableState
        lang={lang}
        hint={en
          ? "Live data is unavailable. Fallback data is intentionally not shown here."
          : "البيانات الحية غير متاحة. لا نعرض بيانات بديلة تجريبية هنا."}
      />
      {error && (
        <div role="status" style={{ color: "var(--muted-foreground)", fontSize: "0.68rem", marginTop: 8, fontFamily: "var(--font-mono)", overflowWrap: "anywhere" }}>
          {error}
        </div>
      )}
    </div>
  );
}

function SourceStateBadge({ source, lang }: { source: DataSource; lang: Language }) {
  const state = source === "loading" ? "checking" : source === "live" ? "live" : "mock";
  return <SourceBadge state={state} lang={lang} />;
}

function AccountRowView({ account, lang }: { account: AccountRow; lang: Language }) {
  const label = account.display_name || account.venue;
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, padding: "10px 0", borderBottom: "1px solid var(--border)" }}>
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: "0.82rem", fontWeight: 500, fontFamily: ff(lang) }}>{label}</div>
        <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>{account.venue}</div>
      </div>
      <StateChip label={statusLabel(account.status, lang)} color={statusColor(account.status)} />
    </div>
  );
}

function BillingActivityCard({ lang, userId }: { lang: Language; userId: string }) {
  const en = lang === "en";
  const wallet = useData(() => api.getWallet(userId));
  const entries = [...(wallet.data?.entries ?? [])]
    .sort((a, b) => b.created_at - a.created_at)
    .slice(0, 5);

  return (
    <Card>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <SectionLabel lang={lang}>{en ? "BILLING ACTIVITY" : "نشاط الفوترة"}</SectionLabel>
        <SourceStateBadge source={wallet.source} lang={lang} />
      </div>
      <SourceState source={wallet.source} error={wallet.error} lang={lang} />
      {wallet.source === "live" && wallet.data && (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 8, fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
            <span>{en ? "Settled" : "مكتمل"}: {wallet.data.succeeded}</span>
            <span>{en ? "Pending" : "قيد الانتظار"}: {wallet.data.pending}</span>
            <span>{en ? "Refunded" : "مسترد"}: {wallet.data.refunded}</span>
          </div>
          {entries.length
            ? entries.map((entry) => (
              <div key={entry.entry_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, padding: "9px 0", borderBottom: "1px solid var(--border)" }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <StateChip label={statusLabel(entry.status, lang)} color={statusColor(entry.status)} />
                    <span style={{ fontSize: "0.75rem", fontWeight: 500, fontFamily: ff(lang), overflowWrap: "anywhere" }}>
                      {entry.description || entry.plan || (en ? "Payment entry" : "قيد دفع")}
                    </span>
                  </div>
                  <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginTop: 4 }}>
                    {new Date(entry.created_at * 1000).toLocaleString(en ? "en-US" : "ar")} · {entry.provider}
                  </div>
                </div>
                <span style={{ flexShrink: 0, fontSize: "0.75rem", fontFamily: "var(--font-mono)" }}>
                  ${entry.amount_usd.toFixed(2)}
                </span>
              </div>
            ))
            : <EmptyState title={en ? "No billing entries" : "لا توجد قيود فوترة"} hint={en ? "The API reports no wallet activity for this authenticated identity." : "لا تُظهر الواجهة نشاط فوترة لهذه الهوية المصادَق عليها."} />}
        </>
      )}
    </Card>
  );
}

export default function ServicesCenterPage({ lang }: { lang: Language }) {
  const en = lang === "en";
  const session = useData(() => api.getAuthSession());
  const plan = useData(() => api.getSubscriberPlan());
  const accounts = useData(() => api.getAccounts());
  const products = useData(() => api.getProducts());
  const productStatus = products.data?.entitlements;
  const entitlementRows = productStatus?.entitlements ?? [];
  const ownerOverride =
    products.source === "live" && productStatus?.owner_override === true;
  const effectiveEntitlements = productStatus?.effective_entitlements ?? [];
  const productNames = new Map(
    (products.data?.catalog ?? []).map((product) => [product.product_id, product.name]),
  );
  const effectiveProductNames = new Map(
    (products.data?.catalog ?? []).map((product) => [product.entitlement, product.name]),
  );

  return (
    <div>
      <PageHeader
        title={en ? "Services Center" : "مركز الخدمات"}
        subtitle={en
          ? "Read-only view of the authenticated identity, plan, billing activity, trading accounts, and service entitlements."
          : "عرض للقراءة فقط للهوية المصادَق عليها وخطتها ونشاط الفوترة وحسابات التداول واستحقاقات الخدمات."}
        lang={lang}
      />
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "1rem", alignItems: "start" }}>
        <Card>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <SectionLabel lang={lang}>{en ? "IDENTITY & SESSION" : "الهوية والجلسة"}</SectionLabel>
            <SourceStateBadge source={session.source} lang={lang} />
          </div>
          <SourceState source={session.source} error={session.error} lang={lang} />
          {session.source === "live" && session.data && (
            session.data.authenticated ? (
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 12 }}>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: "0.86rem", fontWeight: 600, fontFamily: ff(lang), overflowWrap: "anywhere" }}>
                      {session.data.email ?? (en ? "Authenticated identity" : "هوية مصادَق عليها")}
                    </div>
                    <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginTop: 3 }}>
                      {session.data.user_id}
                    </div>
                  </div>
                  <StateChip label={en ? "AUTHENTICATED" : "مصادَق"} color="#22c55e" />
                </div>
                <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                  {en ? "Sign-in method" : "طريقة الدخول"}: {session.data.via ?? (en ? "session" : "جلسة")}
                </div>
                {session.data.session && (
                  <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginTop: 8 }}>
                    {en ? "Session expires" : "انتهاء الجلسة"}: {new Date(session.data.session.expires_at * 1000).toLocaleString(en ? "en-US" : "ar")}
                  </div>
                )}
              </div>
            ) : (
              <EmptyState
                title={en ? "No authenticated session" : "لا توجد جلسة مصادَق عليها"}
                hint={en
                  ? "The API did not identify this request as a signed-in user. No identity details are inferred."
                  : "لم تتعرف الواجهة على هذا الطلب كجلسة مستخدم مسجلة؛ لا نستنتج هوية بديلة."}
              />
            )
          )}
        </Card>
        <Card>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <SectionLabel lang={lang}>{en ? "SUBSCRIPTION PLAN" : "خطة الاشتراك"}</SectionLabel>
            <SourceStateBadge source={plan.source} lang={lang} />
          </div>
          <SourceState source={plan.source} error={plan.error} lang={lang} />
          {plan.source === "live" && plan.data && (
            <div>
              {plan.data.ownerOverride && (
                <div
                  role="status"
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    padding: 12,
                    marginBottom: 12,
                  }}
                >
                  <div style={{ fontSize: "0.78rem", fontWeight: 600, fontFamily: ff(lang) }}>
                    {en ? "PRIMARY OWNER — PERMANENT PLAN ACCESS" : "المالك الأساسي — وصول دائم لمزايا الخطة"}
                  </div>
                  <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", marginTop: 4, fontFamily: ff(lang) }}>
                    {en
                      ? "The configured primary owner keeps the Institutional feature set regardless of the recorded subscription state. Billing records are unchanged; risk, governance and execution gates still apply."
                      : "يحتفظ المالك الأساسي المهيّأ بمزايا الخطة المؤسسية بصرف النظر عن حالة الاشتراك المسجلة. لا يتغير سجل الفوترة؛ وتظل بوابات المخاطر والحوكمة والتنفيذ سارية."}
                  </div>
                </div>
              )}
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 14 }}>
                <div>
                  <div style={{ fontSize: "1rem", fontWeight: 600, fontFamily: ff(lang) }}>{plan.data.name}</div>
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                    {en ? "Launch pending — price unannounced, no payment or activation here" : "قيد الإطلاق — السعر غير معلن، ولا دفع ولا تفعيل هنا"}
                  </div>
                </div>
                {plan.data.status && <StateChip label={statusLabel(plan.data.status, lang)} color={statusColor(plan.data.status)} />}
              </div>
              {plan.data.expiresAt != null && plan.data.expiresAt > 0 && (
                <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginBottom: 12 }}>
                  {en ? "Subscription expires" : "انتهاء الاشتراك"}: {new Date(plan.data.expiresAt * 1000).toLocaleString(en ? "en-US" : "ar")}
                </div>
              )}
              <SectionLabel lang={lang}>{en ? "PLAN CAPABILITIES" : "قدرات الخطة"}</SectionLabel>
              {plan.data.featureSet.length ? plan.data.featureSet.map((feature) => (
                <div key={feature.label} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                  <span style={{ fontSize: "0.75rem", fontFamily: ff(lang) }}>
                    {lang === "ar" ? PLAN_FEATURES_AR[feature.label] ?? feature.label : feature.label}
                  </span>
                  <StateChip
                    label={feature.unlocked ? (en ? "ENABLED" : "مفعّل") : (en ? "LOCKED" : "مقفل")}
                    color={feature.unlocked ? "#22c55e" : "var(--muted-foreground)"}
                  />
                </div>
              )) : (
                <EmptyState title={en ? "No capabilities reported" : "لا توجد قدرات مسجلة"} hint={en ? "The API returned no plan capabilities." : "لم تُرجع الواجهة قدرات للخطة."} />
              )}
            </div>
          )}
        </Card>

        <Card>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <SectionLabel lang={lang}>{en ? "TRADING ACCOUNTS" : "حسابات التداول"}</SectionLabel>
            <SourceStateBadge source={accounts.source} lang={lang} />
          </div>
          <SourceState source={accounts.source} error={accounts.error} lang={lang} />
          {accounts.source === "live" && accounts.data && (
            accounts.data.length
              ? accounts.data.map((account) => <AccountRowView key={account.account_id} account={account} lang={lang} />)
              : <EmptyState title={en ? "No trading accounts" : "لا توجد حسابات تداول"} hint={en ? "Accounts registered to the acting identity will appear here." : "ستظهر هنا الحسابات المسجلة للهوية الحالية."} />
          )}
        </Card>

        <Card>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <SectionLabel lang={lang}>{en ? "SERVICE ENTITLEMENTS" : "استحقاقات الخدمات"}</SectionLabel>
            <SourceStateBadge source={products.source} lang={lang} />
          </div>
          <SourceState source={products.source} error={products.error} lang={lang} />
          {products.source === "live" && products.data && (
              <>
                {ownerOverride && (
                  <div
                    role="status"
                    style={{
                      border: "1px solid var(--border)",
                      borderRadius: 8,
                      padding: 12,
                      marginBottom: 12,
                    }}
                  >
                    <div style={{ fontSize: "0.78rem", fontWeight: 600, fontFamily: ff(lang) }}>
                      {en ? "PRIMARY OWNER — PERMANENT SERVICE ACCESS" : "المالك الأساسي — وصول دائم للخدمات"}
                    </div>
                    <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", marginTop: 4, fontFamily: ff(lang) }}>
                      {en
                        ? "All catalogued service products are available regardless of billing. The recorded payment ledger is unchanged. This does not grant trading permission."
                        : "جميع منتجات الخدمات في الكتالوج متاحة بصرف النظر عن الفوترة. لا يتغير سجل المدفوعات المسجل، ولا يمنح ذلك إذن تداول."}
                    </div>
                  </div>
                )}
                <SectionLabel lang={lang}>
                  {en ? "EFFECTIVE SERVICE ACCESS" : "الوصول الفعلي للخدمات"}
                </SectionLabel>
                {effectiveEntitlements.length
                  ? effectiveEntitlements.map((entitlement) => (
                    <div key={entitlement} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                      <span style={{ fontSize: "0.8rem", fontFamily: ff(lang) }}>
                        {effectiveProductNames.get(entitlement) ?? entitlement}
                      </span>
                      <StateChip label={en ? "AVAILABLE" : "متاح"} color="#22c55e" />
                    </div>
                  ))
                  : <EmptyState title={en ? "No effective service access" : "لا يوجد وصول فعلي للخدمات"} hint={en ? "The API reports no effective product entitlements." : "لا تُظهر الواجهة استحقاقات منتجات فعّالة."} />}
                <SectionLabel lang={lang}>
                  {en ? "RECORDED PRODUCT-ENTITLEMENT LEDGER" : "سجل استحقاقات المنتجات المسجلة"}
                </SectionLabel>
                {entitlementRows.length
                  ? entitlementRows.map((entitlement) => (
                    <div key={entitlement.entitlement_id} style={{ padding: "10px 0", borderBottom: "1px solid var(--border)" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontSize: "0.8rem", fontWeight: 500, fontFamily: ff(lang) }}>
                            {productNames.get(entitlement.product_id) ?? entitlement.product_id}
                          </div>
                          <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                            {entitlement.entitlement}
                          </div>
                        </div>
                        <StateChip label={statusLabel(entitlement.state, lang)} color={statusColor(entitlement.state)} />
                      </div>
                      {entitlement.expires_at > 0 && (
                        <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", marginTop: 5, fontFamily: "var(--font-mono)" }}>
                          {en ? "Recorded expiry" : "انتهاء السجل"}: {new Date(entitlement.expires_at * 1000).toLocaleString(en ? "en-US" : "ar")}
                        </div>
                      )}
                    </div>
                  ))
                  : <EmptyState title={en ? "No recorded product entitlements" : "لا توجد استحقاقات منتجات مسجلة"} hint={en ? "The payment ledger has no product-entitlement record." : "لا يحتوي سجل الفوترة على سجل استحقاق منتج."} />}
              </>
          )}
        </Card>
        {session.source === "live" && session.data?.authenticated && session.data.user_id && (
          <BillingActivityCard lang={lang} userId={session.data.user_id} />
        )}
      </div>
      <div style={{ color: "var(--muted-foreground)", fontSize: "0.7rem", marginTop: 14, fontFamily: ff(lang) }}>
        {en
          ? "This screen only reads existing API state. It does not activate, cancel, renew, or remove anything."
          : "تعرض هذه الشاشة حالة الواجهة الحالية فقط؛ ولا تفعّل أو تلغي أو تجدّد أو تحذف أي شيء."}
      </div>
    </div>
  );
}
