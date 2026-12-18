import { lazy, Suspense, useEffect, useState } from "react";
import { translations } from "../i18n/translations";
import { useBackendStatus } from "../lib/useData";
import type { Language, User } from "../types";
import { SourceBadge, StatusBadge, SURFACE_STATUS, type SurfaceStatus } from "./ui/shared";
import NotificationCenter from "./NotificationCenter";
import Dashboard from "./Dashboard";
import AnalysisJourney from "./AnalysisJourney";
import { LoadingState } from "../design";

const ChartPage = lazy(() => import("./pages/ChartPage"));
const AlertsPage = lazy(() => import("./pages/AlertsPage"));
const RegisterPage = lazy(() => import("./pages/RegisterPage"));
const RecommendedResearchPage = lazy(() => import("./pages/RecommendedResearchPage"));
const ResearchPage = lazy(() => import("./pages/ResearchPage"));
const IntelligencePage = lazy(() => import("./pages/IntelligencePage"));
const StrategyLabPage = lazy(() => import("./pages/StrategyLabPage"));
const StrategiesPipelinePage = lazy(() => import("./pages/StrategiesPipelinePage"));
const StrategyBuilderPage = lazy(() => import("./pages/StrategyBuilderPage"));
const RiskGovernancePage = lazy(() => import("./pages/RiskGovernancePage"));
const RiskCenterPage = lazy(() => import("./pages/RiskCenterPage"));
const LearningPage = lazy(() => import("./pages/LearningPage"));
const SubscriberPage = lazy(() => import("./pages/SubscriberPage"));
const SystemHealthPage = lazy(() => import("./pages/SystemHealthPage"));
const DeveloperHubPage = lazy(() => import("./pages/DeveloperHubPage"));
const GovernancePage = lazy(() => import("./pages/GovernancePage"));
const GovernanceApprovalPage = lazy(() => import("./pages/GovernanceApprovalPage"));
const LiveOpsPage = lazy(() => import("./pages/LiveOpsPage"));
const EconomyPage = lazy(() => import("./pages/EconomyPage"));
const AccountsPage = lazy(() => import("./pages/AccountsPage"));
const ServicesCenterPage = lazy(() => import("./pages/ServicesCenterPage"));
const ServicesLaunchPage = lazy(() => import("./pages/ServicesLaunchPage"));
const OffersPage = lazy(() => import("./pages/OffersPage"));
const ReaPage = lazy(() => import("./pages/ReaPage"));
const ReferralsPage = lazy(() => import("./pages/ReferralsPage"));

interface Props {
  user: User;
  lang: Language;
  onLangToggle: () => void;
  onLogout: () => void;
}

type Page = "dashboard" | "chart" | "alerts" | "register" | "recommended-research" | "research" | "intelligence" | "strategies-pipeline" | "strategy-lab" | "builder" | "risk-governance" | "governance-approval" | "risk" | "learning" | "subscriber" | "governance" | "ops" | "system" | "developer" | "economy" | "accounts" | "services-launch" | "services" | "offers" | "referrals" | "rea";

const NAV_EN = [
  { id: "dashboard", label: "Executive Summary", icon: GridIcon },
  { id: "chart", label: "Chart, Analysis & Journey", icon: ChartIcon },
  { id: "alerts", label: "Recommendations", icon: BellIcon },
  { id: "register", label: "Recommendations Register", icon: FileIcon },
  { id: "recommended-research", label: "Recommended Research", icon: SearchIcon },
  { id: "research", label: "Research", icon: SearchIcon },
  { id: "intelligence", label: "Intelligence", icon: RadarIcon },
  { id: "strategies-pipeline", label: "Stage Pipeline", icon: FlaskIcon },
  { id: "strategy-lab", label: "Strategy Lab", icon: FlaskIcon },
  { id: "builder", label: "Strategy Builder", icon: WandIcon },
  { id: "risk-governance", label: "Unified Risk & Governance", icon: ShieldIcon },
  { id: "governance-approval", label: "Governance Approval Board", icon: LockIcon },
  { id: "risk", label: "Risk Center", icon: ShieldIcon },
  { id: "learning", label: "Learning Center", icon: BookIcon },
  { id: "subscriber", label: "Subscriber", icon: StarIcon },
  { id: "accounts", label: "My Accounts", icon: PlugIcon },
  { id: "services-launch", label: "Services — Launch Pending", icon: GridIcon },
  { id: "services", label: "Services Center", icon: GridIcon },
  { id: "offers", label: "Offers", icon: TagIcon },
  { id: "referrals", label: "Referrals", icon: SendIcon },
  { id: "rea", label: "Reverse Engineering", icon: BugIcon },
  { id: "economy", label: "XTAIG Economy", icon: CoinIcon },
  { id: "governance", label: "Governance Center", icon: LockIcon },
  { id: "ops", label: "Live Ops", icon: PulseIcon },
  { id: "system", label: "System Health", icon: ActivityIcon },
  { id: "developer", label: "Developer Hub", icon: CodeIcon },
] as const;

const NAV_AR = [
  { id: "dashboard", label: "الملخّص التنفيذي" },
  { id: "chart", label: "الشارت والتحليل ورحلة الإشارة" },
  { id: "alerts", label: "التوصيات" },
  { id: "register", label: "سجل التوصيات" },
  { id: "recommended-research", label: "البحث الموصى به" },
  { id: "research", label: "البحث" },
  { id: "intelligence", label: "الذكاء" },
  { id: "strategies-pipeline", label: "خط المراحل" },
  { id: "strategy-lab", label: "مختبر الاستراتيجيات" },
  { id: "builder", label: "منشئ الاستراتيجيات" },
  { id: "risk-governance", label: "المخاطر والحوكمة الموحدة" },
  { id: "governance-approval", label: "لوحة موافقة الحوكمة" },
  { id: "risk", label: "مركز المخاطر" },
  { id: "learning", label: "مركز التعلم" },
  { id: "subscriber", label: "المشترك" },
  { id: "accounts", label: "حساباتي" },
  { id: "services-launch", label: "الخدمات — قيد الإطلاق" },
  { id: "services", label: "مركز الخدمات" },
  { id: "offers", label: "العروض" },
  { id: "referrals", label: "الإحالات" },
  { id: "rea", label: "الهندسة العكسية" },
  { id: "economy", label: "اقتصاد XTAIG" },
  { id: "governance", label: "مركز الحوكمة" },
  { id: "ops", label: "العمليات الحية" },
  { id: "system", label: "صحة النظام" },
  { id: "developer", label: "بوابة المطوّر" },
] as const;

// Site rearrangement (approved prototype, 2026-12-17): the 23
// destinations collapse into SIX sections -- القيادة | حساباتي |
// التوصيات | الاستراتيجيات | المخاطر والحوكمة | الخدمات. Each section
// opens on its first tab and expands its own tabs in the sidebar;
// every tab carries a unified status badge so a surface disabled by
// design never looks broken. "In development" destinations are hidden
// behind operator mode and never shown to a regular user. Routing ids
// and page components are untouched: this is presentation only.
const SECTIONS = [
  { id: "command", labelEn: "Command", labelAr: "القيادة",
    items: ["dashboard", "chart"] },
  { id: "my-accounts", labelEn: "My Accounts", labelAr: "حساباتي",
    items: ["accounts"] },
  { id: "recommendations", labelEn: "Recommendations", labelAr: "التوصيات",
    items: ["alerts", "register", "recommended-research"] },
  { id: "strategies", labelEn: "Strategies", labelAr: "الاستراتيجيات",
    items: ["strategies-pipeline", "strategy-lab", "builder", "research", "intelligence", "learning"] },
  { id: "risk-governance", labelEn: "Risk & Governance", labelAr: "المخاطر والحوكمة",
    items: ["risk-governance", "governance-approval", "risk", "governance", "system", "ops"] },
  { id: "services-section", labelEn: "Services", labelAr: "الخدمات",
    items: ["services-launch", "subscriber", "services"] },
] as const;

const IN_DEVELOPMENT_ITEMS = ["offers", "referrals", "rea", "economy", "developer"] as const;

// One declared state per destination (see ui/shared SurfaceStatus).
const PAGE_STATUS: Record<string, SurfaceStatus> = {
  dashboard: "working",
  chart: "working",
  accounts: "working",
  alerts: "working",
  register: "monitoring_only",
  "recommended-research": "propose_only",
  "strategies-pipeline": "propose_only",
  "strategy-lab": "propose_only",
  builder: "propose_only",
  research: "propose_only",
  intelligence: "propose_only",
  learning: "on_device",
  "risk-governance": "monitoring_only",
  "governance-approval": "propose_only",
  risk: "monitoring_only",
  governance: "propose_only",
  system: "monitoring_only",
  ops: "monitoring_only",
  "services-launch": "launch_pending",
  subscriber: "monitoring_only",
  services: "monitoring_only",
  offers: "in_development",
  referrals: "in_development",
  rea: "in_development",
  economy: "in_development",
  developer: "in_development",
};

const OPERATOR_MODE_KEY = "taig-operator-mode";

function BellIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M7.5 2a4.5 4.5 0 00-4.5 4.5c0 3-1 4-1 4h11s-1-1-1-4A4.5 4.5 0 007.5 2Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/><path d="M6 12.5a1.5 1.5 0 003 0" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function GridIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><rect x="1" y="1" width="5.5" height="5.5" rx="1" stroke="currentColor" strokeWidth="1.2"/><rect x="8.5" y="1" width="5.5" height="5.5" rx="1" stroke="currentColor" strokeWidth="1.2"/><rect x="1" y="8.5" width="5.5" height="5.5" rx="1" stroke="currentColor" strokeWidth="1.2"/><rect x="8.5" y="8.5" width="5.5" height="5.5" rx="1" stroke="currentColor" strokeWidth="1.2"/></svg>;
}
function SearchIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><circle cx="6.5" cy="6.5" r="4.5" stroke="currentColor" strokeWidth="1.2"/><path d="M10 10L13.5 13.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function RadarIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><circle cx="7.5" cy="7.5" r="6" stroke="currentColor" strokeWidth="1.2"/><circle cx="7.5" cy="7.5" r="3" stroke="currentColor" strokeWidth="1.2"/><circle cx="7.5" cy="7.5" r="1" fill="currentColor"/><path d="M7.5 7.5L12 3.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function FlaskIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M5 1H10M6 1V6L2 13H13L9 6V1" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/></svg>;
}
function WandIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M2 13L8 7" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/><path d="M9.5 2.5L10.5 4.5L12.5 5.5L10.5 6.5L9.5 8.5L8.5 6.5L6.5 5.5L8.5 4.5L9.5 2.5Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/></svg>;
}
function FileIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M3 2a1 1 0 011-1h6l3 3v9a1 1 0 01-1 1H4a1 1 0 01-1-1V2z" stroke="currentColor" strokeWidth="1.2"/><path d="M9 1v3h3" stroke="currentColor" strokeWidth="1.2"/><path d="M5 7h5M5 10h5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function ShieldIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M7.5 1L2 3.5V8C2 11 4.5 13.5 7.5 14C10.5 13.5 13 11 13 8V3.5L7.5 1Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/></svg>;
}
function SendIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M13 2L1.5 7L5.5 9L7.5 13L13 2Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/><path d="M13 2L5.5 9" stroke="currentColor" strokeWidth="1.2"/></svg>;
}
function BookIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M3 2a1 1 0 011-1h7a1 1 0 011 1v11l-4-2-4 2V2z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/></svg>;
}
function StarIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M7.5 1L9.2 5.5H14L10.5 8.3L11.8 13L7.5 10.3L3.2 13L4.5 8.3L1 5.5H5.8L7.5 1Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/></svg>;
}
function ChartIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M1 13H14" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/><path d="M3 10V7M6.5 10V4.5M10 10V6M13 10V2.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function ActivityIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M1 7.5H3.5L5.5 2.5L8.5 12.5L11 6L12.5 7.5H14" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/></svg>;
}
function LockIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><rect x="3.5" y="6.5" width="8" height="6.5" rx="1.2" stroke="currentColor" strokeWidth="1.2"/><path d="M5 6.5V4.5C5 3 6 2 7.5 2C9 2 10 3 10 4.5V6.5" stroke="currentColor" strokeWidth="1.2"/></svg>;
}
function PulseIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M1 7.5H4L6 3L9 12L11 6.5H14" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/></svg>;
}
function CodeIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M5.5 4L2 7.5L5.5 11" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/><path d="M9.5 4L13 7.5L9.5 11" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/></svg>;
}
function PlugIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M6 5.5V2M9 5.5V2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/><rect x="4" y="5.5" width="7" height="4.5" rx="1" stroke="currentColor" strokeWidth="1.2"/><path d="M7.5 10V13.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}
function TagIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><path d="M2 2H8L13 7L8 12L2 6.5V2Z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/><circle cx="5" cy="5" r="1" fill="currentColor"/></svg>;
}
function CoinIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><circle cx="7.5" cy="7.5" r="6" stroke="currentColor" strokeWidth="1.2"/><path d="M7.5 4.2V10.8M9.4 5.6C9.4 4.9 8.6 4.5 7.5 4.5C6.4 4.5 5.6 4.9 5.6 5.7C5.6 7.9 9.4 7 9.4 9.3C9.4 10.1 8.6 10.5 7.5 10.5C6.4 10.5 5.6 10.1 5.6 9.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round"/></svg>;
}
function BugIcon() {
  return <svg width="15" height="15" viewBox="0 0 15 15" fill="none"><rect x="4.5" y="4.5" width="6" height="7" rx="3" stroke="currentColor" strokeWidth="1.2"/><path d="M4.5 6.5H2M4.5 8H1.5M4.5 9.5H2M10.5 6.5H13M10.5 8H13.5M10.5 9.5H13" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/><path d="M5.5 4L4 2M9.5 4L11 2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/></svg>;
}

const PLAN_COLORS: Record<string, string> = {
  institutional: "var(--primary)",
  pro: "#3b82f6",
  free: "var(--muted-foreground)",
};

export default function AppShell({ user, lang, onLangToggle, onLogout }: Props) {
  const [page, setPage] = useState<Page>("dashboard");
  const isRtl = lang === "ar";
  const [collapsed, setCollapsed] = useState(
    () =>
      typeof window !== "undefined" &&
      window.matchMedia("(max-width: 760px)").matches,
  );
  const [operatorMode, setOperatorMode] = useState(
    () =>
      typeof window !== "undefined" &&
      window.localStorage.getItem(OPERATOR_MODE_KEY) === "1",
  );
  const toggleOperatorMode = () => {
    setOperatorMode((on) => {
      const next = !on;
      window.localStorage.setItem(OPERATOR_MODE_KEY, next ? "1" : "0");
      if (!next && (IN_DEVELOPMENT_ITEMS as readonly string[]).includes(page)) {
        setPage("dashboard");
      }
      return next;
    });
  };
  const activeSection =
    SECTIONS.find((section) =>
      (section.items as readonly string[]).includes(page),
    ) ?? null;
  const t = translations[lang];
  const backend = useBackendStatus();

  useEffect(() => {
    const viewport = window.matchMedia("(max-width: 760px)");
    const syncSidebar = (event: MediaQueryListEvent) =>
      setCollapsed(event.matches);
    viewport.addEventListener("change", syncSidebar);
    return () => viewport.removeEventListener("change", syncSidebar);
  }, []);

  const navItems = NAV_EN.map((item, i) => ({
    ...item,
    labelDisplay: isRtl ? NAV_AR[i].label : item.label,
  }));

  return (
    <div
      className="app-shell"
      dir={isRtl ? "rtl" : "ltr"}
      style={{
        display: "flex",
        height: "100%",
        backgroundColor: "var(--background)",
        color: "var(--foreground)",
        fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
        overflow: "hidden",
      }}
    >
      {/* Sidebar */}
      <aside
        className="app-sidebar"
        style={{
          width: collapsed ? 56 : 220,
          flexShrink: 0,
          borderInlineEnd: "1px solid var(--border)",
          display: "flex",
          flexDirection: "column",
          transition: "width 0.2s ease",
          overflow: "hidden",
          background: "var(--card)",
          position: "relative",
          zIndex: 10,
        }}
      >
        {/* Logo */}
        <div
          style={{
            padding: collapsed ? "18px 0" : "18px 16px",
            borderBottom: "1px solid var(--border)",
            display: "flex",
            alignItems: "center",
            gap: 10,
            justifyContent: collapsed ? "center" : "flex-start",
          }}
        >
          <div
            style={{
              width: 28,
              height: 28,
              background: "var(--primary)",
              borderRadius: 5,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              flexShrink: 0,
            }}
          >
            <svg width="16" height="16" viewBox="0 0 20 20" fill="none">
              <path d="M3 14L7 8L11 11L15 5L17 7" stroke="var(--primary-foreground)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </div>
          {!collapsed && (
            <span style={{ fontFamily: "var(--font-display)", fontWeight: 700, fontSize: "0.95rem", whiteSpace: "nowrap" }}>
              TraderAIG
            </span>
          )}
        </div>

        {/* Nav */}
        <nav
          className="app-sidebar__nav"
          aria-label={isRtl ? "التنقل الرئيسي" : "Primary navigation"}
          style={{ flex: 1, padding: "8px 0", overflowY: "auto" }}
        >
          {SECTIONS.map((section) => {
            const sectionItems = section.items
              .map((id) => navItems.find((n) => n.id === id))
              .filter((n): n is (typeof navItems)[number] => Boolean(n));
            const sectionActive = activeSection?.id === section.id;
            const first = sectionItems[0];
            if (!first) return null;
            const FirstIcon = first.icon;
            return (
              <div key={section.id} style={{ marginTop: 6 }}>
                <button
                  type="button"
                  data-section={section.id}
                  onClick={() => setPage(first.id as Page)}
                  title={collapsed ? (isRtl ? section.labelAr : section.labelEn) : undefined}
                  aria-label={isRtl ? section.labelAr : section.labelEn}
                  aria-expanded={sectionActive}
                  style={{
                    width: "100%",
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    padding: collapsed ? "10px 0" : "10px 16px",
                    justifyContent: collapsed ? "center" : "flex-start",
                    background: sectionActive ? "var(--muted)" : "transparent",
                    border: "none",
                    borderInlineEnd: sectionActive ? "2px solid var(--primary)" : "2px solid transparent",
                    cursor: "pointer",
                    color: sectionActive ? "var(--primary)" : "var(--foreground)",
                    fontSize: "0.88rem",
                    fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                    fontWeight: 600,
                    whiteSpace: "nowrap",
                    textAlign: isRtl ? "right" : "left",
                  }}
                >
                  <FirstIcon />
                  {!collapsed && (isRtl ? section.labelAr : section.labelEn)}
                </button>
                {sectionActive && !collapsed &&
                  sectionItems.map((item) => {
                    const Icon = item.icon;
                    const active = page === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setPage(item.id as Page)}
                        aria-label={item.labelDisplay}
                        aria-current={active ? "page" : undefined}
                        style={{
                          width: "100%",
                          display: "flex",
                          alignItems: "center",
                          gap: 8,
                          padding: "7px 16px",
                          paddingInlineStart: 34,
                          justifyContent: "flex-start",
                          background: active ? "var(--muted)" : "transparent",
                          border: "none",
                          cursor: "pointer",
                          color: active ? "var(--primary)" : "var(--muted-foreground)",
                          fontSize: "0.8rem",
                          fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                          fontWeight: active ? 500 : 400,
                          whiteSpace: "nowrap",
                          textAlign: isRtl ? "right" : "left",
                        }}
                      >
                        <Icon />
                        <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
                          {item.labelDisplay}
                        </span>
                        <StatusBadge status={PAGE_STATUS[item.id]} lang={lang} />
                      </button>
                    );
                  })}
              </div>
            );
          })}
          {operatorMode && (
            <div style={{ marginTop: 14, opacity: 0.75 }}>
              {!collapsed && (
                <div style={{ padding: "2px 16px 4px", fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)", fontWeight: 600, whiteSpace: "nowrap" }}>
                  {isRtl ? "قيد التطوير — وضع المشغّل" : "In development — operator mode"}
                </div>
              )}
              {IN_DEVELOPMENT_ITEMS.map((id) => {
                const item = navItems.find((n) => n.id === id);
                if (!item) return null;
                const Icon = item.icon;
                const active = page === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setPage(item.id as Page)}
                    title={collapsed ? item.labelDisplay : undefined}
                    aria-label={item.labelDisplay}
                    aria-current={active ? "page" : undefined}
                    style={{
                      width: "100%",
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                      padding: collapsed ? "10px 0" : "7px 16px",
                      paddingInlineStart: collapsed ? undefined : 34,
                      justifyContent: collapsed ? "center" : "flex-start",
                      background: active ? "var(--muted)" : "transparent",
                      border: "none",
                      cursor: "pointer",
                      color: active ? "var(--primary)" : "var(--muted-foreground)",
                      fontSize: "0.8rem",
                      fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                      whiteSpace: "nowrap",
                      textAlign: isRtl ? "right" : "left",
                    }}
                  >
                    <Icon />
                    {!collapsed && (
                      <>
                        <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
                          {item.labelDisplay}
                        </span>
                        <StatusBadge status="in_development" lang={lang} />
                      </>
                    )}
                  </button>
                );
              })}
            </div>
          )}
          {!collapsed && (
            <button
              type="button"
              onClick={toggleOperatorMode}
              aria-pressed={operatorMode}
              style={{
                margin: "14px 16px 4px",
                padding: "6px 10px",
                background: "transparent",
                border: "1px dashed var(--border)",
                borderRadius: 6,
                cursor: "pointer",
                color: "var(--muted-foreground)",
                fontSize: "0.72rem",
                fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                width: "calc(100% - 32px)",
              }}
            >
              {isRtl
                ? operatorMode ? "إيقاف وضع المشغّل" : "وضع المشغّل"
                : operatorMode ? "Exit operator mode" : "Operator mode"}
            </button>
          )}
        </nav>

        {/* Collapse toggle */}
        <button
          className="app-sidebar__collapse"
          type="button"
          onClick={() => setCollapsed(!collapsed)}
          aria-label={collapsed
            ? isRtl ? "توسيع القائمة" : "Expand navigation"
            : isRtl ? "طي القائمة" : "Collapse navigation"}
          aria-expanded={!collapsed}
          style={{
            margin: "8px",
            padding: "8px",
            background: "var(--muted)",
            border: "1px solid var(--border)",
            borderRadius: 5,
            cursor: "pointer",
            color: "var(--muted-foreground)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            transition: "all 0.12s",
          }}
          title={collapsed
            ? isRtl ? "توسيع القائمة" : "Expand"
            : isRtl ? "طي القائمة" : "Collapse"}
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 14 14"
            fill="none"
            style={{ transform: collapsed !== isRtl ? "rotate(180deg)" : "none", transition: "transform 0.2s" }}
          >
            <path d="M9 2L4 7L9 12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </button>
      </aside>

      {/* Main area */}
      <div className="app-shell__main" style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden" }}>
        {/* Top bar */}
        <header
          className="app-topbar"
          style={{
            borderBottom: "1px solid var(--border)",
            display: "flex",
            alignItems: "center",
            flexShrink: 0,
            background: "var(--card)",
          }}
        >
          {/* Search */}
          <div
            className="app-topbar__search"
            style={{
              maxWidth: 400,
              alignItems: "center",
              gap: 8,
              background: "var(--muted)",
              border: "1px solid var(--border)",
              borderRadius: 6,
              padding: "6px 12px",
            }}
          >
            <svg width="13" height="13" viewBox="0 0 15 15" fill="none" style={{ color: "var(--muted-foreground)", flexShrink: 0 }}>
              <circle cx="6.5" cy="6.5" r="4.5" stroke="currentColor" strokeWidth="1.2"/>
              <path d="M10 10L13.5 13.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
            </svg>
            <input
              placeholder={isRtl ? "بحث سريع... ⌘K" : "Quick search... ⌘K"}
              aria-label={isRtl ? "بحث سريع" : "Quick search"}
              style={{
                background: "none",
                border: "none",
                outline: "none",
                fontSize: "0.8rem",
                color: "var(--foreground)",
                fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                width: "100%",
              }}
            />
            <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", background: "var(--border)", padding: "1px 5px", borderRadius: 3 }}>
              ⌘K
            </span>
          </div>

          <div className="app-topbar__spacer" />

          {/* Provenance: is the backend actually answering? */}
          <div className="app-topbar__source">
            <SourceBadge
              reachable={backend.reachable}
              loading={backend.loading}
              lastSync={backend.lastSync}
              overall={backend.overall}
              lang={lang}
            />
          </div>

          {/* Live operational alerts (risk vetoes, drift, review, governance) */}
          <div className="app-topbar__notifications">
            <NotificationCenter lang={lang} onNavigate={(p) => setPage(p as Page)} />
          </div>

          {/* Mode chip — only claim PAPER once the backend confirms it is up */}
          {backend.reachable && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 5,
                padding: "4px 10px",
                borderRadius: 20,
                background: "rgba(59,130,246,0.08)",
                border: "1px solid rgba(59,130,246,0.2)",
              }}
              className="app-topbar__mode"
            >
              <div style={{ width: 5, height: 5, borderRadius: "50%", background: "#3b82f6" }} />
              <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "#3b82f6", letterSpacing: "0.05em" }}>
                {isRtl ? "وضع الورق" : "PAPER"}
              </span>
            </div>
          )}

          {/* Lang toggle */}
          <button
            className="app-topbar__language"
            type="button"
            onClick={onLangToggle}
            aria-label={isRtl ? "تغيير اللغة إلى الإنجليزية" : "Switch language to Arabic"}
            title={isRtl ? "تغيير اللغة" : "Change language"}
            style={{
              padding: "5px 10px",
              background: "var(--muted)",
              border: "1px solid var(--border)",
              borderRadius: 5,
              cursor: "pointer",
              color: "var(--muted-foreground)",
              fontSize: "0.75rem",
              fontFamily: "var(--font-mono)",
            }}
          >
            {lang === "en" ? "ع" : "EN"}
          </button>

          {/* Plan badge */}
          <div
            className="app-topbar__plan"
            style={{
              padding: "4px 10px",
              borderRadius: 20,
              background: "rgba(245,158,11,0.08)",
              border: "1px solid rgba(245,158,11,0.2)",
              fontSize: "0.68rem",
              fontFamily: "var(--font-mono)",
              color: PLAN_COLORS[user.plan],
              letterSpacing: "0.06em",
              textTransform: "uppercase",
            }}
          >
            {user.plan}
          </div>

          {/* Avatar */}
          <button
            className="app-topbar__account"
            type="button"
            onClick={onLogout}
            aria-label={isRtl ? "تسجيل الخروج" : "Sign out"}
            title={isRtl ? "تسجيل الخروج" : "Sign out"}
            style={{
              borderRadius: "50%",
              background: "var(--primary)",
              border: "none",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: "var(--primary-foreground)",
              fontWeight: 600,
              fontSize: "0.75rem",
              fontFamily: "var(--font-display)",
              flexShrink: 0,
            }}
          >
            {(isRtl ? user.nameAr : user.name).charAt(0)}
          </button>
        </header>

        {/* Content */}
        <main className="app-shell__content" style={{ flex: 1, overflow: "auto" }}>
          {/* Unified status strip: which section, which surface, and
              its declared state -- explained, never a bare blank. */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 10,
              flexWrap: "wrap",
              padding: "10px 20px",
              borderBottom: "1px solid var(--border)",
              fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
            }}
          >
            <span style={{ fontWeight: 700, fontSize: "0.9rem" }}>
              {activeSection
                ? isRtl ? activeSection.labelAr : activeSection.labelEn
                : isRtl ? "قيد التطوير" : "In development"}
            </span>
            <span style={{ color: "var(--muted-foreground)", fontSize: "0.82rem" }}>
              {navItems.find((n) => n.id === page)?.labelDisplay}
            </span>
            <StatusBadge status={PAGE_STATUS[page]} lang={lang} />
            {PAGE_STATUS[page] !== "working" && (
              <span style={{ color: "var(--muted-foreground)", fontSize: "0.75rem" }}>
                {isRtl
                  ? SURFACE_STATUS[PAGE_STATUS[page]].noteAr
                  : SURFACE_STATUS[PAGE_STATUS[page]].noteEn}
              </span>
            )}
            {page === "accounts" && (
              <span style={{ color: "var(--muted-foreground)", fontSize: "0.75rem" }}>
                {isRtl
                  ? "تسجيل الحسابات هنا: حساباتي ← ربط حساب جديد"
                  : "Account registration lives here: My Accounts → Link a new account"}
              </span>
            )}
          </div>
          <Suspense
            fallback={
              <LoadingState
                label={isRtl ? "جارٍ تحميل الصفحة…" : "Loading page…"}
                lang={lang}
              />
            }
          >
            {page === "dashboard" && (
              <Dashboard lang={lang} user={user} onOpenChart={() => setPage("chart")} />
            )}
            {page === "chart" && (
              <div style={{ padding: "0 20px 20px" }}>
                <button
                  type="button"
                  onClick={() => setPage("dashboard")}
                  style={{
                    margin: "14px 0 4px",
                    padding: "7px 14px",
                    background: "rgba(201,162,39,0.12)",
                    border: "1px solid rgba(201,162,39,0.45)",
                    borderRadius: 5,
                    color: "#c9a227",
                    fontSize: "0.78rem",
                    fontFamily: isRtl ? "var(--font-arabic)" : "var(--font-body)",
                    cursor: "pointer",
                    fontWeight: 600,
                  }}
                >
                  {isRtl ? "عودة إلى الملخّص التنفيذي" : "Back to the executive summary"}
                </button>
                <AnalysisJourney lang={lang} />
                <ChartPage lang={lang} />
              </div>
            )}
            {page === "alerts" && <AlertsPage lang={lang} />}
            {page === "register" && <RegisterPage lang={lang} />}
            {page === "recommended-research" && <RecommendedResearchPage lang={lang} />}
            {page === "research" && <ResearchPage lang={lang} />}
            {page === "intelligence" && <IntelligencePage lang={lang} />}
            {page === "strategies-pipeline" && (
              <StrategiesPipelinePage lang={lang} onNavigate={(p) => setPage(p as Page)} />
            )}
            {page === "strategy-lab" && <StrategyLabPage lang={lang} />}
            {page === "builder" && <StrategyBuilderPage lang={lang} />}
            {page === "risk-governance" && (
              <RiskGovernancePage lang={lang} onNavigate={(p) => setPage(p as Page)} />
            )}
            {page === "governance-approval" && <GovernanceApprovalPage lang={lang} />}
            {page === "risk" && <RiskCenterPage lang={lang} />}
            {page === "learning" && <LearningPage lang={lang} />}
            {page === "subscriber" && <SubscriberPage lang={lang} user={user} />}
            {page === "accounts" && (
              <AccountsPage
                lang={lang}
                onUpgrade={() => setPage("services-launch")}
              />
            )}
            {page === "services-launch" && (
              <ServicesLaunchPage lang={lang} onNavigate={(p) => setPage(p as Page)} />
            )}
            {page === "services" && <ServicesCenterPage lang={lang} />}
            {page === "offers" && <OffersPage lang={lang} />}
            {page === "referrals" && <ReferralsPage lang={lang} />}
            {page === "rea" && <ReaPage lang={lang} />}
            {page === "economy" && <EconomyPage lang={lang} user={user} />}
            {page === "governance" && <GovernancePage lang={lang} />}
            {page === "ops" && <LiveOpsPage lang={lang} />}
            {page === "system" && <SystemHealthPage lang={lang} />}
            {page === "developer" && <DeveloperHubPage lang={lang} />}
          </Suspense>
        </main>
      </div>
    </div>
  );
}
