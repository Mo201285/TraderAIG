// Site phase 2 — «حساباتي والمراقبة» (Mohamed approval 2027-01-01).
// Owner-only monitoring: masked login, count/status snapshot, missing
// renders «غير متاح» never zero. No execution/signals/prices; registration
// grants no clearance/consent. API verifies Cognito token + owner scope
// server-side per request, 404 to everyone else.
import { useEffect, useState } from "react";
import {
  deleteMyAccount,
  fetchMyAccounts,
  registerMyAccount,
  type MonitoringAccountView,
} from "../../lib/api";

export type { MonitoringAccountView };

const STATUS_AR: Record<MonitoringAccountView["status"], string> = {
  monitoring_only: "مراقبة فقط",
  identity_unverified: "هوية غير موثقة",
  unavailable: "غير متاح",
};

export default function MyAccountsMonitoringPage() {
  const [accounts, setAccounts] = useState<MonitoringAccountView[] | null>(null);
  const [alias, setAlias] = useState("");
  const [platform, setPlatform] = useState<"mt5" | "cex">("mt5");
  const [server, setServer] = useState("");
  const [login, setLogin] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = async () => {
    try {
      setAccounts(await fetchMyAccounts());
    } catch {
      setAccounts(null);
    }
  };
  useEffect(() => {
    void reload();
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await registerMyAccount({ alias, platform, server, login, secret: secret || undefined });
      setSecret("");
      setLogin("");
      await reload();
    } catch {
      setError("تعذّر التسجيل — تحقق من البيانات وحاول مجدداً.");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (accountRef: string) => {
    setBusy(true);
    try {
      await deleteMyAccount(accountRef);
      await reload();
    } catch {
      setError("تعذّر الحذف.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section dir="rtl" lang="ar" style={{ background: "#0c2d4d", color: "#fff" }}>
      <h1>حساباتي والمراقبة</h1>
      <p>قيد الإطلاق — التسجيل للمراقبة فقط ولا يمنح تصريحاً أو موافقة تداول.</p>
      {accounts === null ? (
        <p>غير متاح — سجّل الدخول لعرض حساباتك.</p>
      ) : accounts.length === 0 ? (
        <p>لا حسابات مراقبة مسجلة بعد.</p>
      ) : (
        accounts.map((a) => (
          <article key={a.account_ref}>
            <h2>{a.alias}</h2>
            <p>{a.platform.toUpperCase()} · {a.server} · {a.login_masked}</p>
            <p>الحالة: {STATUS_AR[a.status]}</p>
            {a.snapshot ? (
              <p>
                مراكز مفتوحة: {a.snapshot.open_positions_count} · أوامر معلقة:{" "}
                {a.snapshot.pending_orders_count} · آخر تحديث {a.snapshot.as_of} · المصدر {a.snapshot.source}
              </p>
            ) : (
              <p>لقطة المراقبة: غير متاح</p>
            )}
            <button type="button" disabled={busy} onClick={() => void remove(a.account_ref)}>
              إزالة من المراقبة
            </button>
          </article>
        ))
      )}
      <form onSubmit={(e) => void submit(e)}>
        <h2>إضافة حساب مراقبة</h2>
        <label>اسم مستعار<input value={alias} onChange={(e) => setAlias(e.target.value)} /></label>
        <label>
          المنصة
          <select value={platform} onChange={(e) => setPlatform(e.target.value as "mt5" | "cex")}>
            <option value="mt5">MT5</option>
            <option value="cex">CEX</option>
          </select>
        </label>
        <label>الخادم<input value={server} onChange={(e) => setServer(e.target.value)} /></label>
        <label>رقم الحساب<input value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="off" /></label>
        <label>
          سر/توكن (اختياري، يُرسل مرة واحدة ولا يُخزّن)
          <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="off" />
        </label>
        {error ? <p role="alert">{error}</p> : null}
        <button type="submit" disabled={busy}>تسجيل للمراقبة فقط</button>
      </form>
    </section>
  );
}
