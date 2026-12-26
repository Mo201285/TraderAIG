"""Source-fact guards for the dashboard's honesty invariants (28.4).

The credential screen shipped a login form that verified only that the email and
password boxes were non-empty, discarded both, and signed in as a hard-coded
"Alex Morgan <alex@institution.com>" — next to three invented institutional
figures ("12,400+ validated strategies", "98.3% audit trail coverage", "4.2x
avg learning improvement"), a hard-coded Institutional plan badge and a pulsing
"Paper Mode Active" dot.

These are source guards, not behaviour tests, on purpose: the defect was not a
wrong value in a rendered component but a value that was never sourced at all,
so no assertion on rendered output would have caught it. Reading the source is
the only way to see it, exactly like the MQL5 source-fact guard next to the
`MetaEditor64` compile test — and like that test, each guard here was confirmed
to fail when the construct is reintroduced.
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DASH = REPO / "TAIG Dash" / "src"

pytestmark = pytest.mark.skipif(not DASH.exists(),
                                reason="dashboard sources not present")


def test_dashboard_sources_are_present_so_the_guards_cannot_hide():
    """The guards below skip when the dashboard is absent.

    A skip is the right call for a checkout without the UI, but it is also how a
    guard suite goes quietly green while testing nothing — the same mistake the
    MQL5 compile test already made once. So the absence of the dashboard is
    itself asserted, outside the skip: if the sources are gone, this fails
    loudly instead of the guards skipping in silence.
    """
    assert (REPO / "TAIG Dash" / "src" / "components").is_dir(), (
        "TAIG Dash/src/components is missing — the dashboard honesty guards "
        "would skip, so this must fail instead")


def _sources() -> list[Path]:
    return sorted([*DASH.rglob("*.ts"), *DASH.rglob("*.tsx")])


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_no_hard_coded_operator_identity_in_the_dashboard():
    """The browser may not invent who is logged in.

    The acting identity is the server's to report (`/entitlements/status`
    `actor_email` / `actor`); the UI reflects it. A hard-coded user object is
    the exact thing that made the old screen lie about who was operating the
    control plane.
    """
    banned = re.compile(r"MOCK_USER|alex@institution\.com|Alex Morgan")
    offenders = [p for p in _sources() if banned.search(_read(p))
                 and not p.name == Path(__file__).name]
    # This file mentions the strings in its own docstring; ignore comments.
    offenders = [p for p in offenders
                 if not _strip_comments(_read(p)).strip()]
    assert not offenders, (
        "dashboard reintroduced a hard-coded operator identity: "
        f"{[p.name for p in offenders]}")


def _strip_comments(text: str) -> str:
    """Remove // and /* */ so a guard is not defeated by its own docstring."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    return text


def test_no_fabricated_institutional_metrics_in_the_translation_catalogue():
    """No unsourced number may live in the source as if it were system data.

    A translation catalogue is the one place a fabricated figure looks
    completely innocent: it is a string, not a component, and a reviewer
    scanning for hard-coded values in the UI will not look there. It is also the
    worst possible home for one, because a catalogue is copied across
    languages — the English fabrication and its Arabic twin looked like
    localisation work.

    The list is the exact set of claims that were invented, matched as whole
    tokens. An earlier, looser pattern (`98.3`) also matched inside the real
    price string `"$198.30"`, which is a good reminder that a guard which fires
    on innocent data trains people to ignore it.
    """
    fabricated = ("12,400", "98.3%", "4.2x", "4.2×")
    offenders = []
    for path in _sources():
        body = _strip_comments(_read(path))
        for token in fabricated:
            if token in body:
                offenders.append(f"{path.name}:{token}")
    assert not offenders, (
        "fabricated institutional metrics are back in: " + ", ".join(offenders))


def test_login_screen_authenticates_against_the_server():
    """A credential form is only honest if the server verifies it.

    This asserted the OPPOSITE until the session layer landed. On a build with
    no authentication a password field that verifies nothing is a false promise
    — worse than none, because it teaches the operator the deployment is
    authenticated when it is not — so the screen was deliberately form-free.

    The premise is gone: `TRADERAIG_AUTH=1` gates reads as well as writes, and
    `POST /auth/login` performs a real scrypt check. What must be pinned now is
    the thing this test always cared about, one layer out: the box on screen
    actually exchanges credentials with the server instead of collecting them.
    """
    login = DASH / "components" / "LoginPage.tsx"
    assert login.exists(), "LoginPage.tsx is missing"
    body = _strip_comments(_read(login))
    assert "type=\"password\"" in body, (
        "the login screen has no password field, but reads and writes are gated "
        "now — an operator could not obtain a session")
    assert "<form" in body, "the credential box must be a real form"
    assert "/auth/login" in body, (
        "the form must POST to the server's login endpoint; a form that never "
        "calls it authenticates nothing, which is the failure this test exists "
        "to prevent")


def test_onboarding_discloses_that_setup_choices_are_only_a_preview():
    body = _strip_comments(_read(
        DASH / "components" / "pages" / "OnboardingPage.tsx"))
    assert "These choices are a local preview only." in body
    assert "not saved to the server or applied to account risk policy" in body
    assert "هذه الخيارات معاينة محلية فقط" in body
    assert "لا تُحفظ في الخادم ولا تُطبَّق على سياسة مخاطر الحساب" in body
    assert "Preview complete." in body
    assert "Your workspace is ready." not in body


def test_login_screen_surfaces_its_own_auth_state():
    """The honest state must be visible, not merely true.

    A screen that is not authenticated has to say so on its front door, otherwise
    the operator reads "no error" as "secured".

    And the opposite direction is checked too: the old wording claimed the build
    had "no authentication layer", which was true when written and is now the
    reverse of the truth. A stale security claim is the same failure as a fabricated
    one — it is just a lie nobody updated.
    """
    body = _strip_comments(_read(DASH / "components" / "LoginPage.tsx"))
    assert "NOT AUTHENTICATED" in body, (
        "the login screen must state that this caller is not authenticated "
        "(§28.4/§28.18)")
    assert "no authentication layer" not in body, (
        "the login screen still claims this build has no authentication layer, "
        "but reads and writes are gated behind a session")


def test_login_controls_have_touch_targets_and_keyboard_focus():
    login = _strip_comments(_read(DASH / "components" / "LoginPage.tsx"))
    styles = _read(DASH / "index.css")

    assert 'className="login-page"' in login
    assert re.search(
        r"\.login-page :where\(button, input\)\s*\{\s*min-height:\s*44px;",
        styles,
    )
    assert re.search(
        r"\.login-page :where\(button, input\):focus-visible\s*\{"
        r"\s*outline:\s*2px solid var\(--ring\);",
        styles,
    )


def test_login_screen_keeps_auth_policy_unknown_until_health_confirms_it():
    body = _strip_comments(_read(DASH / "components" / "LoginPage.tsx"))
    assert "enforcementActive: boolean | null" in body
    assert "enforcementActive: null" in body
    assert "typeof authPolicy.enforcement_enabled === \"boolean\"" in body
    assert "ident.enforcementActive === null" in body
    assert "session enforcement" in body
    assert "فرض الجلسات" in body
    assert '"unknown"' in body


def test_system_health_reads_are_shared_and_polled_without_overlap():
    api = _strip_comments(_read(DASH / "lib" / "api.ts"))
    status = _strip_comments(_read(DASH / "lib" / "useData.ts"))

    assert "if (systemHealthRequest) return systemHealthRequest;" in api
    assert "if (systemHealthRequest === request) systemHealthRequest = null;" in api
    assert "timer = window.setTimeout(() => {" in status
    assert "setInterval(tick, pollMs)" not in status


def test_large_dashboard_and_auth_surfaces_are_loaded_on_demand():
    app = _strip_comments(_read(DASH / "App.tsx"))
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))

    assert 'lazy(() => import("./components/LoginPage"))' in app
    assert 'lazy(() => import("./components/pages/OnboardingPage"))' in app
    assert 'import("./lib/firebase")' not in app
    assert "./lib/firebase" not in app, (
        "the Firebase sign-in library is removed; the app entry must not "
        "reference it")
    assert "Suspense" in app and "LoadingState" in app
    assert 'lazy(() => import("./pages/ChartPage"))' in shell
    assert "Suspense" in shell and "LoadingState" in shell


def test_live_chart_keeps_ohlc_data_accessible_and_stacks_on_mobile():
    chart = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    styles = _read(DASH / "index.css")

    assert "api.getChartContext(symbol, timeframe, 300)" in chart
    assert "candles.map((c)" in chart
    assert "role=\"img\"" in chart and "aria-label={accessibleLabel}" in chart
    assert 'className="market-chart-layout"' in chart
    assert "ctx?.technical_indicators" in chart
    assert "t.indicatorsSub" in chart
    assert 'indicators: "Technical indicators"' in chart
    assert 'indicators: "المؤشرات الفنية"' in chart
    assert "upColor: toneColors.ok" in chart
    assert "downColor: toneColors.danger" in chart
    assert re.search(
        r"@media \(max-width: 920px\)\s*\{\s*\.market-chart-layout\s*\{"
        r"\s*grid-template-columns: minmax\(0, 1fr\);",
        styles,
    )


def test_chart_external_evidence_is_source_reported_bilingual_and_stateful():
    chart = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    backend = _strip_comments(_read(REPO / "operations" / "api.py"))

    assert "api.getChartExternalEvidence(symbol, 5)" in chart
    assert "row.headline" in chart and "row.note" in chart
    assert "row.created_at" in chart and "row.evidence_id" in chart
    assert "LoadingState" in chart and "ErrorState" in chart
    assert "EmptyState" in chart and "EvidenceGroup" in chart
    assert 'externalEvidence: "External market evidence"' in chart
    assert 'externalEvidence: "أدلة السوق الخارجية"' in chart
    assert "externalEvidenceSub" in chart
    assert (
        'evidenceRouteUnavailable: "Chart evidence is not available in the active API version."'
        in chart
    )
    assert (
        'evidenceRouteUnavailable: "مسار أدلة الشارت غير متاح في نسخة الـAPI النشطة."'
        in chart
    )
    assert 'externalEvidenceError.includes("HTTP 404")' in chart
    assert "evidenceRouteUnavailableHint" in chart
    assert 'routeUnavailable = error.includes("HTTP 404")' in chart
    assert "if (!routeUnavailable && !document.hidden)" in chart
    assert "Use Refresh after the update to retry." in chart
    assert "استخدم «تحديث» بعد ذلك لإعادة المحاولة." in chart
    assert "repeat(auto-fit, minmax(min(100%, 280px), 1fr))" in chart
    assert "chart/external-evidence?symbol=" in service
    assert '@app.get("/chart/external-evidence")' in backend


def test_backend_reports_its_own_tenancy_model():
    """The server must publish what it is, so no surface has to guess.

    `authenticated: False` is the load-bearing field: ownership is enforced
    against the principal the server names, which is not the same thing as
    verifying who is calling.
    """
    from operations.api import _tenancy_report
    report = _tenancy_report()
    assert report["model"] == "single-tenant"
    assert report["multi_tenant"] is False
    assert report["authenticated"] is False
    # Every route that takes a caller-supplied user_id must be listed, so the
    # report cannot quietly fall behind the code.
    for route in ("GET /users/{user_id}",
                  "POST /users/{user_id}/subscription/activate",
                  "GET|PUT /users/{user_id}/risk-policy",
                  "GET /payments/wallet/{user_id}"):
        assert route in report["ownership_enforced_on"], (
            f"{route} is not listed in the tenancy report")


def test_ownership_guard_covers_every_user_id_route():
    """Every `user_id` path parameter in the API must be ownership-checked.

    This is the guard that keeps the IDOR closed as routes are added: it reads
    the route decorators and requires a matching `_own(...)` call in the body,
    so a new `/users/{user_id}/...` endpoint cannot ship unchecked.
    """
    api = (REPO / "operations" / "api.py").read_text(encoding="utf-8")
    blocks = re.split(r"\n@app\.", api)
    offenders = []
    for block in blocks:
        head = block.split("\n", 1)[0]
        if "user_id}" not in head or "{entitlement}" in head:
            continue
        body = _strip_comments(block)
        # Admin ban/unban deliberately act on another user; their guard
        # is the allowlisted-admin check, which is stricter than _own.
        if "_own(" not in body and "_require_operator(" not in body:
            offenders.append(head)
    assert not offenders, (
        "user_id routes with no ownership check: " + ", ".join(offenders))


# -- Intelligence surface (row 751): the five RMI research surfaces ----------

INTELLIGENCE = DASH / "components" / "pages" / "IntelligencePage.tsx"

INTELLIGENCE_ROUTES = (
    "/research/sources",
    "/research/queue",
    "/research/queue/summary",
    "/evidence",
    "/research/trust",
    "/research/packages",
)


def test_intelligence_page_calls_only_routes_the_api_registers():
    """Every path the Intelligence page reads must be a registered route.

    The five surfaces (Research Sources / Research Queue / New Intelligence /
    Evidence / Active Research) are worthless if they point at an endpoint
    that does not exist -- the page would show a permanent empty state while
    looking wired, which is the same class of lie as a fabricated row. The
    guard pins both halves: the service layer mentions the path, and FastAPI
    registers it with a `GET`.
    """
    assert INTELLIGENCE.exists(), "IntelligencePage.tsx is missing"
    service = _read(DASH / "lib" / "api.ts")
    api = (REPO / "operations" / "api.py").read_text(encoding="utf-8")
    # The path must appear whole, not as a prefix of a longer one: a loader
    # edited to "/research/sourcess" would still contain the old substring.
    missing_service = [
        p for p in INTELLIGENCE_ROUTES
        if not re.search(re.escape(p) + r"(?![\w-])", service)
    ]
    assert not missing_service, (
        "api.ts does not load: " + ", ".join(missing_service))
    missing_route = [
        p for p in INTELLIGENCE_ROUTES
        if f'@app.get("{p}")' not in api
    ]
    assert not missing_route, (
        "operations/api.py does not register: " + ", ".join(missing_route))


def test_intelligence_page_carries_no_mock_rows_and_renders_empty_state():
    """The five surfaces read live rows or show EmptyState -- never invented rows.

    `ResearchPage` shipped an inline `const DATA` of fabricated evidence
    (E-01..E-05) and theses, so the page rendered a full evidence board with
    no backend at all. The Intelligence page must not repeat that: no import
    of the mock catalogue, no inline row literal, and the real `EmptyState`
    for the absent case, with `useData` as the only read path.
    """
    assert INTELLIGENCE.exists(), "IntelligencePage.tsx is missing"
    body = _strip_comments(_read(INTELLIGENCE))
    assert 'from "../../lib/mocks"' not in body, (
        "IntelligencePage imports the mock catalogue directly; pages read "
        "through lib/api.ts only")
    assert "const DATA" not in body, (
        "IntelligencePage hard-codes an inline DATA literal; every surface "
        "must load through useData and render EmptyState when empty")
    for fabricated in ("E-01", "T-01", "Alex Morgan", "12,400", "98.3%"):
        assert fabricated not in body, (
            f"fabricated dashboard value back in IntelligencePage: {fabricated}")
    assert "useData(" in body, "IntelligencePage does not read through useData"
    assert "EmptyState" in body, (
        "IntelligencePage has no EmptyState for the absent case")


def test_the_five_research_surfaces_are_registered_in_the_shell():
    """The operator must be able to reach all five surfaces from the nav.

    A page that exists but is unreachable is not shipped: the shell's `Page`
    union, both nav arrays (EN/AR) and the render branch must all carry the
    entry, and the page itself must expose the five named tabs.
    """
    shell = _read(DASH / "components" / "AppShell.tsx")
    # Page union + NAV_EN + NAV_AR each name the entry once; fewer than three
    # means one of the three (type, English nav, Arabic nav) dropped it.
    assert shell.count('"intelligence"') >= 3, (
        "AppShell must carry the intelligence entry in the Page union, "
        "NAV_EN and NAV_AR")
    assert "IntelligencePage" in shell, (
        "AppShell does not import IntelligencePage")
    assert '{page === "intelligence" && <IntelligencePage lang={lang} />}' \
        in shell, (
            "AppShell has no render branch for the intelligence page; the "
            "nav entry would switch to an empty screen")
    page = _read(INTELLIGENCE)
    for tab in ("Research Sources", "Research Queue", "New Intelligence",
                "Evidence", "Active Research"):
        assert tab in page, (
            f"IntelligencePage is missing the {tab!r} surface tab")


def test_fx_crypto_queue_context_is_rendered_from_the_api_item():
    """Market research metadata is shown only when the live row carries it."""
    page = _strip_comments(_read(INTELLIGENCE))
    types = _read(DASH / "types" / "index.ts")
    for field in ("market_type", "candidate_type", "symbol", "timeframe"):
        assert f"{field}?" in types, (
            f"ResearchQueueItem is missing optional {field} metadata")
        assert f"q.{field}" in page, (
            f"QueueRow does not render {field} from the live queue item")
    assert "q.market_type && q.candidate_type && q.symbol && q.timeframe" in page
    assert "price_context" in page and "event_driven" in page
    assert "volatility_shift" in page and "session_structure" in page


def test_market_evidence_queue_action_uses_the_registered_write_route():
    """Only stored market bars expose the explicit scored-queue action."""
    page = _strip_comments(_read(INTELLIGENCE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    types = _read(DASH / "types" / "index.ts")
    server = _read(REPO / "operations" / "api.py")
    route = "/research/queue/from-market-evidence/{evidence_id}"

    assert f'@app.post("{route}")' in server
    assert "async enqueueResearchFromMarketEvidence(" in service
    assert "`/research/queue/from-market-evidence/${encodeURIComponent(evidenceId)}`" \
        in service
    assert "return postJson(" in service
    assert "market_data_available?" in types
    assert "e.source_kind === \"market\" && e.market_data_available === true" \
        in page
    assert "api.enqueueResearchFromMarketEvidence(" in page
    assert "postJson(" not in page, "the page posts outside the service layer"
    assert "Read-only surface" not in page, (
        "the intelligence banner still claims the page is read-only")
    assert "Research-only actions; no trade authority." in page
    for field in ("problem", "candidate_type", "expected_value",
                  "data_availability", "research_cost", "risk", "novelty",
                  "reproducibility"):
        assert field in page, f"market queue form is missing {field}"
    assert "expected_value: \"\"" in page, (
        "the operator's priority dimension must not receive an invented default")
    assert "data_availability: \"\"" in page
    assert "research_cost: \"\"" in page
    assert "risk: \"\"" in page
    assert "novelty: \"\"" in page
    assert "reproducibility: \"\"" in page


def test_market_evidence_queue_form_is_bilingual_and_reports_outcomes():
    page = _strip_comments(_read(INTELLIGENCE))
    for key in ("queueMarketButton", "queueMarketHelp",
                "queueMarketQuestion", "queueMarketCandidateType",
                "queueMarketExpectedValue", "queueMarketDataAvailability",
                "queueMarketResearchCost", "queueMarketRisk",
                "queueMarketNovelty", "queueMarketReproducibility",
                "queueMarketSubmit", "queueMarketSuccess",
                "queueMarketFailed", "marketDataAvailable"):
        assert page.count(f"{key}:") >= 2, (
            f"market-evidence queue copy is not bilingual: {key}")
    assert "t[label]" in page, (
        "market-evidence score labels are not rendered from the bilingual copy")
    for key in ("queueMarketButton", "queueMarketHelp",
                "queueMarketQuestion", "queueMarketCandidateType",
                "queueMarketSubmit", "queueMarketSuccess",
                "queueMarketFailed", "marketDataAvailable"):
        assert f"t.{key}" in page, (
            f"market-evidence queue copy is not used by the interface: {key}")
    assert "role=\"alert\"" in page
    assert "role=\"status\"" in page
    assert "min={0}" in page and "max={1}" in page
    assert "required" in page


def test_market_evidence_analysis_uses_registered_read_only_summary():
    page = _strip_comments(_read(INTELLIGENCE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    types = _read(DASH / "types" / "index.ts")
    server = _read(REPO / "operations" / "api.py")
    route = "/research/market-data/{evidence_id}/analysis"

    assert f'@app.get("{route}")' in server
    assert "async getResearchMarketAnalysis(" in service
    assert "`/research/market-data/${encodeURIComponent(evidenceId)}/analysis`" \
        in service
    assert "e.source_kind === \"market\" && e.market_data_available === true" \
        in page
    assert "api.getResearchMarketAnalysis(evidenceId)" in page
    assert "ResearchMarketAnalysis" in types
    for metric in ("close_change_fraction", "mean_intrabar_range_fraction",
                   "sample_std_close_change_fraction",
                   "max_close_drawdown_fraction"):
        assert metric in types and metric in page, (
            f"the market analysis stopped exposing {metric}")
    assert "market_data.bars" not in page, (
        "the dashboard must not fetch or calculate from raw market bars")
    assert "marketAnalysisNote" in page
    assert "Descriptive only" in page
    assert "is not sent to research models" in page
    assert '"read_only": True' in server
    assert "is_authorisation: False" in server
    assert "risk/governor.py" in server


def test_market_evidence_analysis_has_bilingual_copy_and_visible_states():
    page = _strip_comments(_read(INTELLIGENCE))
    keys = (
        "marketAnalysisButton", "marketAnalysisClose", "marketAnalysisTitle",
        "marketAnalysisLoading", "marketAnalysisUnavailable",
        "marketAnalysisBars", "marketAnalysisCloseChange",
        "marketAnalysisMeanRange", "marketAnalysisMeanAbsMove",
        "marketAnalysisStdMove", "marketAnalysisDrawdown",
        "marketAnalysisMethod", "marketAnalysisHash",
        "marketAnalysisEvidenceHash", "marketAnalysisNote",
    )
    for key in keys:
        assert page.count(f"{key}:") >= 2, (
            f"market analysis copy is not bilingual: {key}")
        assert f"t.{key}" in page, (
            f"market analysis copy is not used by the interface: {key}")
    assert "role=\"status\"" in page
    assert "ErrorState" in page and "EmptyState" in page


# -- Public journey + user home (row 755): UX-02 / UX-03 ----------------------

LANDING = DASH / "components" / "pages" / "LandingPage.tsx"
HOME_BAND = DASH / "components" / "InvestmentIntelligence.tsx"
DASHBOARD = DASH / "components" / "Dashboard.tsx"

JOURNEY_EN = (
    ("01", "Observe"),
    ("02", "Understand"),
    ("03", "Verify"),
    ("04", "Decide"),
    ("05", "Govern"),
    ("06", "Execute"),
    ("07", "Learn"),
    ("08", "Improve"),
)

JOURNEY_AR = (
    ("01", "راقب"),
    ("02", "افهم"),
    ("03", "تحقق"),
    ("04", "قرّر"),
    ("05", "احكُم"),
    ("06", "نفّذ"),
    ("07", "تعلّم"),
    ("08", "حسّن"),
)

HOME_ROUTES = (
    "/regime/state",
    "/opportunities",
    "/risk/state",
    "/strategies",
    "/research/summary",
    "/learning/stats",
)


def test_public_journey_is_the_eight_step_core_loop_and_is_interactive():
    """The homepage journey is the ratified eight-step loop, in order, walked.

    Spec 6 pins the discovery surface to the loop that mirrors the Primary
    Decision Flow: 01 Observe through 08 Improve, *interactive*. The old four
    `how` steps were a static summary of a different loop, so a guard that
    merely grepped for one title would have passed on the old page too. Hence
    the exact (step, title) pairs per catalogue, both languages, and the state
    that makes a step selectable rather than printed.
    """
    assert LANDING.exists(), "LandingPage.tsx is missing"
    body = _strip_comments(_read(LANDING))
    blocks = re.findall(r"journey: \[(.*?)\],", body, flags=re.S)
    assert len(blocks) == 2, (
        "the journey must exist in both catalogues (EN + AR); "
        f"found {len(blocks)} block(s)")
    for block, expected in ((blocks[0], JOURNEY_EN), (blocks[1], JOURNEY_AR)):
        steps = re.findall(r'step: "(\d+)", title: "([^"]+)"', block)
        assert steps == list(expected), (
            "journey drifted from the ratified eight-step core loop: "
            f"{steps}")
    assert "setActiveStep(" in body and "activeStep" in body, (
        "the journey is not interactive; a static list cannot be walked step "
        "by step")
    assert "how: [" not in body, (
        "the old four-step `how` catalogue is back beside the eight-step loop")


def test_landing_visual_is_illustrative_not_live_metrics():
    """The public 3D scene is an illustration, never a fake live data view."""
    assert LANDING.exists(), "LandingPage.tsx is missing"
    body = _strip_comments(_read(LANDING))
    for fabricated in ("98.2%", "2.1σ", "2,417", "LIVE / EVIDENCE"):
        assert fabricated not in body, (
            f"fabricated or misleading landing visual content: {fabricated}")
    assert "t.visualCaption" in body, (
        "the visual must say that it is illustrative and not live account data")
    assert 'className="visual-pillars"' in body, (
        "the visual should describe product workflow, not show fabricated metrics")
    assert "useReducedMotion" in body, (
        "the landing scene does not check the reduced-motion preference")
    assert "useInView" in body and "sceneInView" in body, (
        "the scene should track whether its frame is visible")
    assert 'frameloop={reducedMotion || !sceneInView ? "demand" : "always"}' in body, (
        "the 3D scene should pause off-screen and honor reduced motion")
    assert "dpr={[1, 1.5]}" in body, (
        "the landing scene should cap GPU resolution on high-density displays")
    assert "VORTEX_CURVES" in body and "tubeGeometry" in body, (
        "the illustrative candles should sit within a glowing vortex")
    assert "pulseProgress = (state.clock.elapsedTime * 0.18) % 1" in body, (
        "the candle glow should travel sequentially along the vortex")
    assert "pulseLight.current.position.set(" in body, (
        "the sequential glow should move through the candle path")
    assert "pulseSpark.current?.position.copy(pulseLight.current.position)" in body, (
        "the visible glow should stay synchronized with the sequential light")
    assert (
        "function AnimatedVortex" in body
        and "group.current.rotation.y = state.clock.elapsedTime * 0.08" in body
    ), (
        "the vortex should turn gently around the candle path")
    for key in (
        "visualTitle",
        "visualCaption",
        "evidencePillar",
        "evidenceValue",
        "researchPillar",
        "researchValue",
        "governancePillar",
        "governanceValue",
    ):
        assert body.count(f"{key}:") == 2, (
            f"landing visual copy is not bilingual: {key}")
        assert f"t.{key}" in body, (
            f"landing visual copy is not rendered: {key}")


def test_home_band_reads_only_routes_the_api_registers():
    """Every section of "Your Investment Intelligence" reads a real route.

    Six sections (Market State, Opportunities, Risk, Strategies, Research,
    Learning) that point at nothing would render six empty cards while looking
    wired -- the same class of lie as a fabricated row. The guard pins both
    halves: the service layer mentions the path whole (not as a prefix of a
    longer one), and FastAPI registers it with a GET.
    """
    assert HOME_BAND.exists(), "InvestmentIntelligence.tsx is missing"
    service = _read(DASH / "lib" / "api.ts")
    api = (REPO / "operations" / "api.py").read_text(encoding="utf-8")
    missing_service = [
        p for p in HOME_ROUTES
        if not re.search(re.escape(p) + r"(?![\w-])", service)
    ]
    assert not missing_service, (
        "api.ts does not load: " + ", ".join(missing_service))
    missing_route = [
        p for p in HOME_ROUTES
        if f'@app.get("{p}")' not in api
    ]
    assert not missing_route, (
        "operations/api.py does not register: " + ", ".join(missing_route))


def test_home_band_renders_empty_state_and_carries_no_fabricated_rows():
    """The band shows live rows or EmptyState -- never an invented figure.

    The spec example ("12 qualified / 3 high conviction / 1 execution-ready")
    is explicitly allowed *only when real*, and zero-data must fall to
    EmptyState. So: no mock-catalogue import, no inline DATA literal, the
    `source !== "live"` gate that makes an absent source fall through to
    EmptyState instead of a mock row, and the bilingual heading itself.
    """
    assert HOME_BAND.exists(), "InvestmentIntelligence.tsx is missing"
    body = _strip_comments(_read(HOME_BAND))
    assert 'from "../lib/mocks"' not in body, (
        "the home band imports the mock catalogue directly; pages read "
        "through lib/api.ts only")
    assert "const DATA" not in body, (
        "the home band hard-codes an inline DATA literal")
    assert "useData(" in body, "the home band does not read through useData"
    assert "EmptyState" in body, (
        "the home band has no EmptyState for the absent case")
    assert 'source !== "live"' in body, (
        "the home band does not gate on the live source, so a mock or absent "
        "payload would render as if it were real data")
    assert "Your Investment Intelligence" in body, (
        "the home band lost its ratified heading")
    assert "ذكاؤك الاستثماري" in body, (
        "the home band lost its Arabic heading")
    for fabricated in ("OBS-221", "+2.4%", "Alex Morgan", "12,400"):
        assert fabricated not in body, (
            f"fabricated dashboard value in the home band: {fabricated}")


def test_dashboard_carries_no_fabricated_widget_fallbacks():
    """An absent source renders EmptyState on the home page, not invented rows.

    The widgets used to fall back to a hard-coded catalogue (AAPL theses,
    "OBS-221", "+2.4%" PnL) whenever the backend was unreachable -- honest
    only behind its MOCK PREVIEW badge, and exactly the "no fabricated rows"
    rule the interface programme ratified. The greeting is guarded in the same
    pass: it must be time-aware and built from the server identity, never a
    fixed time of day.
    """
    assert DASHBOARD.exists(), "Dashboard.tsx is missing"
    body = _strip_comments(_read(DASHBOARD))
    assert "WIDGETS_EN" not in body and "WIDGETS_AR" not in body, (
        "Dashboard reintroduced the fabricated widget catalogue")
    for fabricated in ("OBS-221", "AAPL Mean Revert", "+2.4%",
                       "Accumulation at demand zone"):
        assert fabricated not in body, (
            f"fabricated dashboard value back in Dashboard: {fabricated}")
    assert "EmptyState" in body, (
        "Dashboard has no EmptyState for an absent source")
    assert "InvestmentIntelligence" in body, (
        "Dashboard does not render the Your Investment Intelligence band")
    assert "user.name" in body and "Good evening" in body, (
        "the greeting must be time-aware (morning/afternoon/evening) and "
        "built from the server identity")


# -- Developer Hub (row 756): M11.3 route catalogue ---------------------------

DEV_PAGE = DASH / "components" / "pages" / "DeveloperHubPage.tsx"
SHELL = DASH / "components" / "AppShell.tsx"
ROUTES_PATH = "/system/routes"


def _routes_handler() -> str:
    """The `/system/routes` handler body, up to the next top-level def."""
    api = _read(REPO / "operations" / "api.py")
    start = api.index(f'@app.get("{ROUTES_PATH}")')
    end = api.index("def _tenancy_report", start)
    return api[start:end]


def test_developer_hub_reads_only_a_registered_route_and_is_wired():
    """The page's one source is a route FastAPI registers, end to end.

    The Developer Hub documents the API, so it may not point at a path the
    server does not serve -- the same registered-routes rule as every other
    surface (row 751), checked on both halves: the service layer mentions the
    path whole, the handler is registered with GET, and the shell actually
    wires the page into the nav and the render branches.
    """
    assert DEV_PAGE.exists(), "DeveloperHubPage.tsx is missing"
    service = _read(DASH / "lib" / "api.ts")
    api = _read(REPO / "operations" / "api.py")
    assert re.search(re.escape(ROUTES_PATH) + r"(?![\w-])", service), (
        "lib/api.ts does not load the route catalogue")
    assert f'@app.get("{ROUTES_PATH}")' in api, (
        "operations/api.py does not register the route catalogue")
    page = _strip_comments(_read(DEV_PAGE))
    assert "api.getSystemRoutes()" in page, (
        "the page bypasses the service layer")
    shell = _strip_comments(_read(SHELL))
    for needle in ('"developer"', "Developer Hub", "بوابة المطوّر",
                   "<DeveloperHubPage"):
        assert needle in shell, (
            f"the shell does not wire the developer surface: {needle!r}")


def test_route_catalogue_is_generated_from_the_registered_app_not_a_list():
    """The catalogue is derived from `app.openapi()`, never hand-maintained.

    Spec 8 asks for route catalogue + contract docs *generated from the
    registered API*. A literal list inside the handler would pass every
    membership check while drifting from the app the moment a route is added,
    so the guard pins the derivation (`app.openapi()`, which FastAPI builds
    from the route registrations themselves) and the absence of any embedded
    path catalogue -- on the server and in the page, which must render what
    the loader returns rather than a parallel hard-coded array.
    """
    handler = _routes_handler()
    assert "app.openapi()" in handler, (
        "the route catalogue is no longer generated from the registered app")
    for literal in ('"/system/health"', '"/research/summary"', "/market/",
                    "ROUTES =", "CATALOG ="):
        assert literal not in handler, (
            f"hand-maintained route list in the generator: {literal}")
    page = _strip_comments(_read(DEV_PAGE))
    assert "const ROUTES" not in page and "routes: [" not in page, (
        "the Developer Hub hard-codes a route catalogue instead of reading "
        "the loader")


def test_developer_hub_renders_states_and_bilingual_labels_no_invented_counts():
    """EN/AR complete, EMPTY/ERROR visible, and every figure is the server's.

    Section 12: EN/AR complete, EMPTY/ERROR first-class, zero fabricated
    numbers. The banner may only show the counts the catalogue itself
    generated (`counts.operations` / `counts.paths`), so a hard-coded total
    -- the easiest way to make a catalogue look healthy while lying -- fails
    here alongside a missing state or an untranslated heading.
    """
    body = _strip_comments(_read(DEV_PAGE))
    for label in ("Developer Hub", "بوابة المطوّر"):
        assert label in body, f"missing bilingual heading: {label}"
    for state in ("EmptyState", "LoadingState", "ErrorState"):
        assert state in body, f"the page never renders {state}"
    assert 'source !== "live"' in body, (
        "the page does not gate on the live source, so an absent catalogue "
        "would render as if it were real")
    assert "counts.operations" in body and "counts.paths" in body, (
        "the banner must show the counts the server generated")
    for invented in ("175", "177", "OBS-221", "+2.4%"):
        assert invented not in body, (
            f"invented figure in the Developer Hub: {invented}")


# -- M11.4 surface-wide honesty (row 757) --------------------------------------

RESEARCH = DASH / "components" / "pages" / "ResearchPage.tsx"


def test_every_service_layer_target_is_a_registered_route():
    """Every route literal in the service layer exists on the server.

    Row 751 pinned this for the five Intelligence routes and row 756 for the
    Developer Hub's one route; M11.4 extends the same rule to every
    root-relative literal in `lib/api.ts`. A loader aimed at a path FastAPI
    does not register renders a permanent empty state while the surface looks
    wired — the same class of lie as a fabricated row, but one no rendered
    output can expose. Template variables normalise to `{}` (a path segment),
    a trailing `{}` (a query built from a variable) matches its registered
    base, `${baseUrl}` unwraps, and the extraction is pinned to at least 30
    literals so the guard cannot pass vacuously.
    """
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    targets = set(re.findall(r"[\"'](/[^\"']+)[\"']", service))
    for lit in re.findall(r"`([^`]+)`", service):
        unwrapped = lit.replace("${baseUrl}", "", 1)
        if unwrapped.startswith("/"):
            targets.add(unwrapped)
    assert len(targets) >= 30, (
        f"only {len(targets)} route literals extracted from api.ts — the "
        "extraction is broken and the guard would pass vacuously")
    api = _read(REPO / "operations" / "api.py")
    registered = {
        re.sub(r"\{[^}]*\}", "{}", p).rstrip("/")
        for p in re.findall(
            r'@app\.(?:get|post|put|patch|delete)\("([^"]+)"', api)
    }
    missing = []
    for raw in sorted(targets):
        t = raw.split("?")[0]
        t = re.sub(r"\$\{[^}]*\}?", "{}", t)
        if "${" in t:
            t = t.split("${")[0]
        n = re.sub(r"\{[^}]*\}", "{}", t).rstrip("/")
        if n in registered or (n.endswith("{}") and n[:-2] in registered):
            continue
        missing.append(n)
    assert not missing, (
        "lib/api.ts targets routes FastAPI does not register: "
        + ", ".join(missing))


def test_research_workspace_reads_live_evidence_and_carries_no_fabricated_rows():
    """The Research Workspace stages nothing; it loads or shows EmptyState.

    `ResearchPage` shipped the original inline `const DATA` — fabricated
    evidence rows E-01..E-05 ("Fed held rates…", "Put/Call ratio elevated…"),
    theses T-01..T-03, three invented notes, 55/25/20 scenario percentages
    and a pre-written "system explanation" for a validation that never
    happened. The row-751 guard recorded it as shipped but only ever asserted
    over IntelligencePage, so the fabrication survived. This guard pins the
    fix: the board reads through `api.getEvidence()`, the theses still read
    through `api.getTheses()`, every fabricated literal is gone, and the
    absent cases render `EmptyState`/`LoadingState` rather than rows.
    """
    assert RESEARCH.exists(), "ResearchPage.tsx is missing"
    body = _strip_comments(_read(RESEARCH))
    assert 'from "../../lib/mocks"' not in body, (
        "ResearchPage imports the mock catalogue directly")
    assert "const DATA" not in body, (
        "ResearchPage re-acquired an inline DATA literal of staged rows")
    for fabricated in (
        "E-01", "E-05", "T-01", "T-03", "FOMC", "CBOE", "Dark Pool",
        "Put/Call", "Accumulation at demand", "168.50",
        "d.evidence.map", "d.notes.map", "d.scenarios.map",
        "d.aiExplain.question",
    ):
        assert fabricated not in body, (
            f"fabricated Research Workspace value is back: {fabricated!r}")
    assert "api.getEvidence()" in body, (
        "the Evidence Board no longer reads through the service layer")
    assert "api.getTheses()" in body, (
        "the Thesis Builder no longer reads through the service layer")
    for state in ("EmptyState", "LoadingState"):
        assert state in body, (
            f"the Research Workspace never renders {state}")


def test_every_shell_surface_reads_through_the_service_layer():
    """No surface reaches past `lib/api.ts` or stages its own catalogue.

    The row-751 rules (no mock import, no inline rows, an explicit absent
    case) were asserted on one page at a time; M11.4 extends them to every
    file in `components/pages` plus the Dashboard: the mock catalogue is
    imported only by the service layer (where mocks render under the
    live/mock banner), the network is touched only through the service
    layer's helpers, no page defines an inline `const DATA` row catalogue,
    and every page that reads declares its absent case — `EmptyState` or a
    `.length === 0` / `!data` branch — so an empty store is visible rather
    than invented.
    """
    pages = sorted((DASH / "components" / "pages").glob("*.tsx"))
    pages.append(DASH / "components" / "Dashboard.tsx")
    assert len(pages) >= 10, (
        f"only {len(pages)} dashboard pages found — the guard would pass "
        "vacuously")
    offenders = []
    for p in pages:
        body = _strip_comments(_read(p))
        if 'from "../../lib/mocks"' in body:
            offenders.append(f"{p.name}: direct mock import")
        if "const DATA" in body:
            offenders.append(f"{p.name}: inline DATA catalogue")
        if re.search(r"(?<![\w.])fetch\(", body):
            offenders.append(
                f"{p.name}: bare fetch bypassing the service layer")
        if "authorizedFetch(" in body:
            offenders.append(f"{p.name}: direct authorizedFetch")
        if ("useData(" in body
                and not any(m in body for m in
                            ("EmptyState", "length === 0", "!data"))):
            offenders.append(f"{p.name}: reads with no absent-state")
    assert not offenders, "; ".join(offenders)


def test_every_page_union_member_is_wired_in_the_shell():
    """A page that exists but cannot be reached is not shipped.

    The intelligence (row 751) and developer (row 756) surfaces each got a
    one-off wiring assertion; M11.4 generalises it to the whole `Page`
    union: every id carries both nav entries (EN and AR) and a render branch,
    so the next page added to the type but forgotten in the nav fails here
    instead of shipping as an unreachable screen.
    """
    shell = _strip_comments(_read(SHELL))
    union = re.search(r"type Page =\s*([^;]+);", shell)
    assert union, "AppShell no longer declares a Page union"
    ids = re.findall(r'"(\w+)"', union.group(1))
    assert len(ids) >= 10, (
        f"only {len(ids)} Page ids parsed from the union — the extraction "
        "is broken and the guard would pass vacuously")
    unwired = []
    for pid in ids:
        if shell.count('{ id: "' + pid + '",') < 2:
            unwired.append(f"{pid}: missing EN/AR nav entries")
        if '{page === "' + pid + '" &&' not in shell:
            unwired.append(f"{pid}: missing render branch")
    assert not unwired, "; ".join(unwired)


# -- UX-04 Command Center (row 758) ---------------------------------------------

COMMAND_ROUTES = (
    "/system/health",
    "/research/summary",
    "/research/gates",
    "/research/promotions",
    "/monitoring/drift",
    "/monitoring/quality",
    "/monitoring/review",
)
COMMAND_LOADERS = (
    "getSystemHealth",
    "getResearchSummary",
    "getResearchGates",
    "getResearchPromotions",
    "getMonitoringDrift",
    "getMonitoringQuality",
    "getMonitoringReview",
)


def test_command_center_reads_only_registered_operational_routes():
    """The Command Center's seven reads are registered routes, end to end.

    Row 757 pinned service-layer literals to FastAPI registrations; the
    UX-04 surface (Dashboard's "What requires attention now?" section) adds
    five operational loaders on top of health and research summary, so this
    guard walks the whole chain for the section: every route the section
    names is a literal in `lib/api.ts`, every route is decorated with
    `@app.get` on the server, and the Dashboard actually calls the loader
    for each — a loader defined but never wired, or wired to a route the
    server does not mount, fails here.
    """
    dash = _strip_comments(_read(DASHBOARD))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert "What requires attention now?" in dash, (
        "the Command Center section is missing from the Dashboard")
    for route in COMMAND_ROUTES:
        assert f'"{route}"' in service, (
            f"the service layer does not target {route}")
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in COMMAND_LOADERS:
        assert f"api.{loader}(" in dash, (
            f"the Dashboard skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")


def test_attention_queue_counts_come_from_payloads_not_the_illustration():
    """Every attention count is read from a payload field, never illustrated.

    Spec §7 sketches the queue as "3 research items / 2 strategy reviews /
    1 drift / 0 violations" — a shape illustration, never a literal. Each
    card's number must be reachable from a registered route's payload field
    (`count`, `alerts`, `watch`, `passed`, `registered`, `validated`,
    `bottlenecks`, `by_stage`, `quarantine_proposals`,
    `promotion_candidates`), every card keeps its route as the absent-state
    hint so an unreachable server shows EmptyState instead of zeros, and
    the section ships in both languages.
    """
    body = _strip_comments(_read(DASHBOARD))
    for token in ('"0 violations"', '"3 research', '"2 strategy', '"1 drift'):
        assert token not in body, (
            f"spec illustration leaked into the Command Center: {token}")
    for field in (".count", ".alerts", ".watch", ".passed",
                  "bottlenecks", "by_stage", "quarantine_proposals",
                  "promotion_candidates", "registered", "validated"):
        assert field in body, (
            f"an attention count stopped deriving from the payload: {field}")
    for route in COMMAND_ROUTES:
        assert f'"{route}"' in body, (
            f"the {route} card lost its absent-state route hint")
    assert "What requires attention now?" in body, "section title missing (EN)"
    assert "ما الذي يستحق انتباهك الآن؟" in body, (
        "section title missing (AR)")


def test_system_status_renders_the_servers_components_with_states():
    """System Status is the server's component dict, not a hard-coded list.

    `/system/health` owns which components exist — the dict is built by
    `_comp()` calls and can grow or shrink without a frontend deploy. The
    Command Center must iterate `Object.entries(...components)`, render the
    server's own `overall` verdict and `generated_at` timestamp, and keep
    the loading/unreachable/empty states visible, so a component added on
    the server appears here and a removed one cannot linger as a stale
    tile: any hard-coded domain tile in the section fails this guard.
    """
    body = _strip_comments(_read(DASHBOARD))
    assert "Object.entries(health.data.components)" in body, (
        "System Status stopped iterating the server component dict")
    assert "label={health.data.overall}" in body, (
        "the server's overall verdict is not rendered")
    assert "generated_at" in body, "the server's timestamp is not rendered"
    for stale_tile in ('"market_data"', '"reconciliation"',
                       '"Market Data"', '"Reconciliation"'):
        assert stale_tile not in body, f"hard-coded status tile: {stale_tile}"
    for state in ("loading", "unreachable(", "empty("):
        assert state in body, f"the Command Center lost the {state} state"


# -- UX-05 Governance Center (row 759) --------------------------------------------

GOVERNANCE = DASH / "components" / "pages" / "GovernancePage.tsx"

GOV_ROUTES = (
    "/governance/change-requests",
    "/audit",
    "/research/gates",
    "/research/promotions",
)
GOV_LOADERS = (
    "getChangeRequests",
    "getAudit",
    "getResearchGates",
    "getResearchPromotions",
)


def test_governance_center_reads_its_four_registered_routes_end_to_end():
    """The Governance Center's reads are registered routes, end to end.

    UX-05 turns the change-request tracker into the Governance Center by
    adding the audit, gates and promotions read surfaces (spec §7 + §11).
    The guard walks the whole chain per route: the service layer targets
    it, FastAPI registers it, and the page calls the loader — a read
    surface wired to a route the server does not mount, or a loader
    defined but never used by the page, fails here.
    """
    page = _strip_comments(_read(GOVERNANCE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert "Governance Center" in page, (
        "the page no longer presents itself as the Governance Center")
    for route in GOV_ROUTES:
        assert route in service, f"the service layer does not target {route}"
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in GOV_LOADERS:
        assert f"api.{loader}(" in page, f"the page skips the {loader} loader"
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")


def test_governance_read_surfaces_render_payload_rows_with_absent_states():
    """The Governance Center's rows come from payloads; absence stays visible.

    UX-05's spec line is "Audit + gates + promotions read surfaces" — read,
    never authored. Every rendered row must be reachable from a payload
    field (`entry.actor`/`entry.category`, `row.passed`/`row.gates`,
    `.by_stage`, `.timeline`, `.events`), each surface keeps its route as
    the absent-state hint so an empty store shows EmptyState instead of
    invented entries, and none of the demo literals a fabricated row would
    carry may appear — the §7 authority chain strip ships as contract copy.
    """
    body = _strip_comments(_read(GOVERNANCE))
    for literal in ('"AUD-01"', '"AUD-2026"', '"cr-1001"', '"sample row"'):
        assert literal not in body, (
            f"fabricated row literal in the Governance Center: {literal}")
    for field in (".actor", ".category", ".passed", ".gates",
                  ".by_stage", ".timeline", ".events"):
        assert field in body, (
            f"a governance row stopped deriving from the payload: {field}")
    for route in GOV_ROUTES:
        assert route in body, (
            f"the {route} surface lost its absent-state route hint")
    assert "SYSTEM AUTHORITY" in body, (
        "the §7 SYSTEM AUTHORITY chain strip is missing")


def test_governance_center_tabs_are_bilingual_with_visible_states():
    """Every Governance Center tab ships EN + AR copy and visible states.

    The four tabs are four surfaces, so spec §12's DoD applies to each: a
    label and an empty-state title/hint in both languages, each key
    referenced from the render (a key defined but never shown is dead
    copy), and the loading card plus EmptyState still on the page so an
    unanswered server is visible rather than rendered as nothing.
    """
    body = _strip_comments(_read(GOVERNANCE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "chain", "tabRequests", "tabAudit", "tabGates", "tabPromotions",
        "auditEmpty", "auditEmptyHint", "actor", "detail",
        "refusalExpander", "refusalCode", "refusalReason",
        "refusalMessage", "refusalFields",
        "gatesEmpty", "gatesEmptyHint", "samples", "expected", "failing",
        "promosEmpty", "promosEmptyHint", "byStage", "noEvents",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ('source === "loading"', "EmptyState"):
        assert state in body, (
            f"the Governance Center lost the {state} state")


def test_governance_audit_renders_structured_refusals_without_inventing_them():
    """Audit rows expose a backend refusal's code/reason/fields, verbatim.

    `/audit` rows carry a `details` object that frequently holds a structured
    refusal (`code`, `reason`, `message`/`detail`, `fields`). The adapter used to
    drop it, so a refused action read the same as a successful one in the audit
    trail. The expander must derive every value from that payload, render only
    when such a refusal exists, and never fall back to an `[object Object]` or
    a fabricated code/field.
    """
    body = _strip_comments(_read(GOVERNANCE))
    adapter = _strip_comments(_read(DASH / "lib" / "adapters.ts"))
    types = _strip_comments(_read(DASH / "types" / "index.ts"))
    # The view type carries the optional, payload-derived refusal.
    assert "interface AuditEntryRefusal" in types, (
        "the audit view type lost the structured refusal shape")
    assert "refusal?: AuditEntryRefusal" in types, (
        "AuditEntry stopped carrying a structured refusal")
    # The adapter copies the recognised fields out of `details` and populates
    # the view only when at least one is present.
    for token in ("function auditRefusal", "details.code", "details.reason",
                  "details.fields", "refusal: auditRefusal(e.details)"):
        assert token in adapter, f"audit adapter stopped deriving refusal: {token}"
    assert "Object.keys(refusal).length" in adapter, (
        "an empty details object would render an empty expander")
    # The page renders the expander only for rows with a refusal, and shows the
    # code and fields from that payload -- not an invented placeholder.
    assert "entry.refusal && (" in body, (
        "the audit expander is not gated on a real structured refusal")
    for token in ("<details", "<summary", "entry.refusal.code",
                  "entry.refusal.reason", "entry.refusal.fields",
                  "Object.entries(entry.refusal.fields)", "t.refusalExpander"):
        assert token in body, f"audit expander lost a truthful line: {token}"
    assert "[object Object]" not in body, (
        "a structured refusal could still render as [object Object]")


# -- UX-06 Research Experience (row 760) -------------------------------------------

RESEARCH_PAGE = DASH / "components" / "pages" / "IntelligencePage.tsx"

MISSION_ROUTES = (
    "/research/missions",
    "/research/missions/summary",
    "/research/intelligence",
)
MISSION_LOADERS = (
    "getResearchMissions",
    "getResearchMissionsSummary",
    "getResearchIntelligence",
)


def test_research_experience_reads_the_mission_routes_end_to_end():
    """The RMI-03 widget reads registered routes, end to end.

    UX-06's research experience lives over `/research/*` incl. missions
    (spec §6's Research Mission widget and §11's UX-06 start state). The
    guard walks the whole chain per route: the service layer targets it,
    FastAPI registers it, and the research page calls the loader — a
    mission surface wired to a route the server does not mount, or a
    loader defined but never used, fails here.
    """
    page = _strip_comments(_read(RESEARCH_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert '"missions"' in page, "the research page lost the missions tab"
    for route in MISSION_ROUTES:
        assert f'"{route}"' in service, (
            f"the service layer does not target {route}")
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in MISSION_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the research page skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")


def test_research_mission_widget_derives_every_step_from_the_payloads():
    """Every step of the §6 mission widget comes from the payload.

    Spec §6's widget is Question -> Data Required -> Status -> AI
    Workforce -> Evidence count -> Experiments -> Next step, and it READS
    `/research/missions` + `/research/intelligence`. Each step must be
    reachable from a payload field (brief, crew seats, queue problem,
    status, the delivered package's evidence, the router's routes/probe),
    each absent state keeps its route as the hint, and none of the demo
    literals a fabricated mission would carry may appear — Experiments
    has no field in the ledger, so it stays the honest em dash.
    """
    body = _strip_comments(_read(RESEARCH_PAGE))
    for literal in ('"M-001"', '"MISSION-01"', '"Experiments: 12"',
                    '"does bitcoin follow equities?"'):
        assert literal not in body, (
            f"fabricated mission literal in the research page: {literal}")
    for field in (".brief", ".crew", ".task_class", ".queue_item",
                  "output_package_id", ".evidence_ids", ".routes",
                  ".probe", "configured_model"):
        assert field in body, (
            f"a mission widget step stopped deriving from the payload: "
            f"{field}")
    for hint in ("/research/missions", "/research/intelligence"):
        assert hint in body, (
            f"the {hint} absent state lost its route hint")
    assert "—" in body, "absent widget fields no longer render the em dash"


def test_research_missions_widget_is_bilingual_with_visible_states():
    """The missions tab ships EN + AR copy and visible states (spec §12).

    The mission widget is a surface, so the DoD applies: its tab label,
    section labels and next-step copy in both languages, each key
    referenced from the render (a key defined but never shown is dead
    copy), and the loading card plus EmptyState still on the page so an
    unanswered server is visible rather than rendered as nothing.
    """
    body = _strip_comments(_read(RESEARCH_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "missionsTab", "missionsTitle", "msTotal", "msOpen",
        "missionsEmpty", "missionsEmptyHint", "question", "queueProblem",
        "dataRequired", "workforce", "modelLabel", "evidenceCount",
        "experiments", "nextStep", "stepAssigned", "stepRunning",
        "stepDelivered", "stepFailed", "routerTitle", "routerProbe",
        "routerConfigured", "routerTiers", "routerRoutes",
        "cloudFallback", "routerEmpty", "runMission", "runConfirm",
        "runnerDisabled", "runnerChecking", "runnerStatusLabel",
        "runnerRunning", "runnerEnabledNotRunning", "runnerStatusUnavailable",
        "modelRequired", "runStatus",
        "inputUnavailable", "sourceContentUnavailable",
        "runError", "runDraft", "runDraftOnly", "runSubmitting",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ('source === "loading"', "EmptyState"):
        assert state in body, (
            f"the missions tab lost the {state} state")
    assert "inputReadiness?.ready !== true" in body, (
        "the mission run action is not gated on live input readiness")
    assert "inputReadiness.reason === \"source_content_unavailable\"" in body, (
        "unsupported market-only evidence has no explicit UI explanation")


def test_research_mission_runner_uses_confirmed_registered_routes():
    page = _strip_comments(_read(RESEARCH_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert "api.getResearchMissionRun(m.mission_id)" in page
    assert "api.runResearchMission(m.mission_id)" in page
    assert "window.confirm(t.runConfirm)" in page
    assert "run.result.draft" in page
    assert "confirm_model_processing: true" in service
    assert '@app.get("/research/missions/{mission_id}/run")' in server
    assert '@app.post("/research/missions/{mission_id}/run")' in server


# -- UX-07 Strategy Builder (row 761) -------------------------------------------

BUILDER_PAGE = DASH / "components" / "pages" / "StrategyBuilderPage.tsx"

INTAKE_ROUTES = (
    "/strategies/intake",
)
INTAKE_LOADERS = (
    "getIntakeBoard",
    "proposeIntake",
)


def test_strategy_builder_reads_the_registered_intake_route_end_to_end():
    """The builder reads the one registered intake route, end to end.

    UX-07 (spec section 6 Strategy Builder, section 11 row 168) lives over
    the existing /strategies/intake vetted path - natural-language intent in,
    canonical Specification + Ambiguities out, never a word-to-Live shortcut.
    The guard walks the whole chain: the service layer targets the route,
    FastAPI registers BOTH its GET (board) and POST (propose), the page calls
    the loaders, and the shell wires the builder nav entry and render branch.
    A page that bypasses the service layer fails here too.
    """
    page = _strip_comments(_read(BUILDER_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    for route in INTAKE_ROUTES:
        assert f'"{route}"' in service, (
            f"the service layer does not target {route}")
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI GET route")
        assert re.search(
            r'@app\.post\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI POST route")
    for loader in INTAKE_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the strategy builder skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")
    assert "postJson(" not in page, (
        "the strategy builder posts outside the service layer")
    assert '"builder"' in shell, "the shell lost the builder nav entry"
    assert 'page === "builder"' in shell, (
        "the shell lost the builder render branch")


def test_strategy_builder_derives_every_board_field_from_the_payload():
    """Every intake board field comes from the server's entry payload.

    An IntakeEntry carries id/status/created_at/spec/vet/test/
    registry_strategy_id (research/strategy_lab/user_intake.py), and the
    builder must render those fields rather than a demo proposal: none of
    the fabricated entry literals may appear, each payload accessor stays
    on the page, the empty board keeps its route hint, and absent fields
    keep the em dash.
    """
    body = _strip_comments(_read(BUILDER_PAGE))
    for literal in ('"usr-00000001"', '"STR-FAKE"',
                    '"72% win rate"', '"PASS (demo)"'):
        assert literal not in body, (
            f"fabricated intake literal in the strategy builder: {literal}")
    for field in (".description", ".verdict", ".ambiguities",
                  ".assumptions", ".registry_strategy_id",
                  ".created_at"):
        assert field in body, (
            f"a board row stopped deriving from the payload: {field}")
    assert "/strategies/intake" in body, (
        "the empty board lost its route hint")
    assert "—" in body, "absent board fields no longer render the em dash"


def test_strategy_builder_is_bilingual_with_visible_states():
    """The builder ships EN + AR copy and visible states (spec section 12).

    The Strategy Builder is a surface, so the DoD applies: every catalogue
    key in both languages, each key referenced from the render (a key
    defined but never shown is dead copy), and the loading card plus
    EmptyState still on the page so an unanswered server is visible rather
    than rendered as nothing.
    """
    body = _strip_comments(_read(BUILDER_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "page", "subtitle", "refresh", "loading", "source", "live",
        "mock", "authority", "buildTab", "boardTab", "formTitle",
        "describe", "describeHint", "assetLabel", "familyLabel",
        "submit", "submitting", "describeFirst", "submitFailed",
        "proposed", "verdict", "ambiguities", "noAmbiguities",
        "assumptions", "reasons", "warnings", "requiredData",
        "requiredFeatures", "trades", "stage", "registryId",
        "created", "boardTitle", "boardEmpty", "boardEmptyHint",
        "ladder", "noShortcut", "loadError",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ('source === "loading"', "EmptyState"):
        assert state in body, (
            f"the strategy builder lost the {state} state")


# -- UX-08 Strategy Lab UI (row 762) --------------------------------------------

LAB_PAGE = DASH / "components" / "pages" / "StrategyLabPage.tsx"

DSPY_ROUTES = (
    "/research/dspy/status",
    "/research/dspy/models",
    "/research/dspy/registry",
)
DSPY_LOADERS = (
    "getDspyStatus",
    "getDspyModels",
    "getDspyRegistry",
)


def test_strategy_lab_reads_the_registered_dspy_routes_end_to_end():
    """The lab's AI segment reads the registered DSPy routes, end to end.

    UX-08 (spec section 7 RESEARCH LAB rail: Strategy Lab ... DSPy / Model
    Registry; section 11 row 169 over lab routes) joins the existing lab
    page as an AI Programs tab over /research/dspy/status, /models and
    /registry. The guard walks the whole chain: the service layer targets
    each route, FastAPI registers it, the page calls the loader, and the
    shell keeps the lab wired - a tab whose loader is defined but never
    used, or wired to an unregistered route, fails here. The lab mutates
    only through api.* helpers, never a raw postJson in the page.
    """
    page = _strip_comments(_read(LAB_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert '"ai"' in page, "the lab lost the AI Programs tab"
    for route in DSPY_ROUTES:
        assert f'"{route}"' in service, (
            f"the service layer does not target {route}")
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in DSPY_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the lab skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")
    assert "postJson(" not in page, (
        "the strategy lab posts outside the service layer")


def test_strategy_lab_ai_tab_derives_every_field_from_the_payloads():
    """Every AI Programs field comes from the three DSPy payloads.

    /research/dspy/status carries enabled/reason/dspy_version/governance/
    programs (program_id, school, modules)/metric_weights/sources,
    /models carries providers/local_reachable/configured/models, and
    /registry carries count/versions (program, version, status, optimizer,
    validation, created_at). Each accessor must stay on the page, none of
    the fabricated registry claims a demo tab would print may appear, all
    three routes keep their absent-state hints, and absent fields render
    the em dash.
    """
    body = _strip_comments(_read(LAB_PAGE))
    for literal in ('"ict_scalping-v99"', '"compiled_score 0.99"',
                    '"optimizer: MIPRO (demo)"', '"model: gpt-9"'):
        assert literal not in body, (
            f"fabricated DSPy literal in the lab page: {literal}")
    for field in (".program_id", ".school", ".optimizer", ".created_at",
                  ".metric_weights", ".governance", ".dspy_version",
                  ".local_reachable", ".providers", ".observations",
                  ".enabled", ".count"):
        assert field in body, (
            f"the AI Programs tab stopped deriving from the payload: "
            f"{field}")
    for hint in DSPY_ROUTES:
        assert hint in body, (
            f"the {hint} absent state lost its route hint")
    assert "—" in body, "absent AI fields no longer render the em dash"


def test_strategy_lab_ai_tab_is_bilingual_with_visible_states():
    """The AI Programs tab ships EN + AR copy and visible states (spec §12).

    The lab's AI segment is a surface, so the DoD applies: its tab label,
    section labels and chip copy in both languages, each key referenced
    from the render (a key defined but never shown is dead copy), and the
    loading card plus EmptyState still on the page so an unanswered server
    is visible rather than rendered as nothing.
    """
    body = _strip_comments(_read(LAB_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "aiTab", "loading", "source", "live", "mock", "statusTitle",
        "enabled", "disabled", "dspyVersion", "installed", "configuredLm",
        "reason", "gateEnv", "governance", "programs", "modules",
        "inputForm", "outputForm", "metricWeights", "corpus",
        "observations", "statusEmpty", "statusEmptyHint", "providersTitle",
        "reachable", "unreachable", "keyPresent", "modelsTitle",
        "configuredTitle", "adapterNote", "modelsEmpty", "modelsEmptyHint",
        "registryTitle", "optimizer", "validation", "created",
        "registryEmpty", "registryEmptyHint",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ('source === "loading"', "EmptyState"):
        assert state in body, (
            f"the AI Programs tab lost the {state} state")


# -- UX-09 XTAIG Economy (row 763) ----------------------------------------------

ECON_PAGE = DASH / "components" / "pages" / "EconomyPage.tsx"

PAYMENT_ROUTES = (
    "/payments/status",
    "/payments/providers",
    "/payments/wallet/{user_id}",
    "/payments/products",
)
PAYMENT_LOADERS = (
    "getPaymentsStatus",
    "getPaymentProviders",
    "getWallet",
    "getProducts",
)
PAYMENT_SERVICE = (
    'authorizedFetch("/payments/status")',
    'authorizedFetch("/payments/providers")',
    "`/payments/wallet/${encodeURIComponent(userId)}`",
    "`/payments/products${query}`",
)


def test_economy_reads_the_registered_payment_routes_end_to_end():
    """The XTAIG Economy surface reads the registered economy routes.

    UX-09 (spec section 6 XTAIG Economy; section 11 row 170 "Reads economy
    routes") is a new page over /payments/status, /payments/providers,
    /payments/wallet/{user_id} and /payments/products. The guard walks the
    whole chain: the service layer targets each route, FastAPI registers
    it, the page calls the loader, and the shell wires the page - a loader
    defined but never used, or wired to an unregistered route, fails here.
    The page mutates nothing: it carries no raw postJson.
    """
    page = _strip_comments(_read(ECON_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert "EconomyPage" in shell and '"economy"' in shell, (
        "the shell no longer wires the XTAIG Economy page")
    for literal in PAYMENT_SERVICE:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    for route in PAYMENT_ROUTES:
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in PAYMENT_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the economy page skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")
    assert "postJson(" not in page, (
        "the economy page posts outside the service layer")


def test_economy_derives_every_field_from_the_payloads():
    """Every XTAIG Economy field comes from the four payment payloads.

    /payments/status carries mode/provider/webhook_configured/
    gate_live_allowed/provider_configured/ledger_succeeded/ledger_total,
    /payments/providers carries available/selected, /payments/wallet
    carries user_id/balance_usd/entries (amount_usd, status, created_at),
    and /payments/products carries catalog (product_id, price_usd,
    entitlement, duration_days, grace_days, grants_trade_permission,
    description) plus the actor's entitlements (product_id, state). Each
    accessor must stay on the page, none of the fabricated economy claims
    a demo screen would print may appear, all four routes keep their
    absent-state hints, and absent fields render the em dash.
    """
    body = _strip_comments(_read(ECON_PAGE))
    for literal in ('"$1,240.00"', '"XTAIG-0001"', '"72.4"',
                    '"10,000 users"'):
        assert literal not in body, (
            f"fabricated economy literal in the page: {literal}")
    for field in (".balance_usd", ".provider_configured",
                  ".ledger_succeeded", ".ledger_total", ".available",
                  ".selected", ".catalog", ".entitlements",
                  ".owner_override", ".effective_entitlements",
                  ".grants_trade_permission", ".state", ".price_usd",
                  ".user_id", ".entries", ".amount_usd",
                  ".webhook_configured", ".gate_live_allowed",
                  ".duration_days", ".grace_days", ".created_at",
                  ".description"):
        assert field in body, (
            f"the economy page stopped deriving from the payload: {field}")
    for hint in ("/payments/status", "/payments/providers",
                 "/payments/wallet", "/payments/products"):
        assert hint in body, (
            f"the {hint} absent state lost its route hint")
    assert "—" in body, "absent economy fields no longer render the em dash"


def test_economy_is_bilingual_with_visible_states():
    """The XTAIG Economy surface ships EN + AR copy and visible states.

    The page is a surface, so the DoD applies: its labels and copy in both
    languages, each catalogue key referenced from the render (a key
    defined but never shown is dead copy), and the loading card plus
    EmptyState still on the page so an unanswered server is visible rather
    than rendered as nothing.
    """
    body = _strip_comments(_read(ECON_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "page", "subtitle", "refresh", "live", "mock", "source",
        "authority", "loading", "loadError", "guardTitle", "guardBody",
        "gridTitle", "statusHint", "balance", "balanceSub", "succeeded",
        "mode", "provider", "utilityTitle", "utilityHint", "avail",
        "utilityResearch", "utilityBacktest", "utilityLab", "utilityData",
        "utilityNft", "utilityMarket", "utilityDev", "providersTitle",
        "providersEmpty", "providersEmptyHint", "configured",
        "notConfigured", "webhook", "gate", "selected", "productsTitle",
        "productsEmpty", "productsEmptyHint", "price", "duration",
        "grace", "entitlement", "tradePerm", "tradePermYes",
        "tradePermNo", "holdingsTitle", "holdingsEmpty",
        "holdingsEmptyHint", "ownerAccessTitle", "ownerAccessBody",
        "effectiveAccessTitle", "effectiveAccessEmpty", "accessAvailable",
        "state", "expires", "verbsTitle", "verbsHint",
        "verbEarn", "verbUse", "verbBuild", "verbPublish", "verbLicense",
        "verbResearch", "verbReward", "walletTitle", "walletEmpty",
        "walletEmptyHint", "amount", "when", "ledger",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ('source === "loading"', "EmptyState"):
        assert state in body, (
            f"the XTAIG Economy page lost the {state} state")


def test_owner_service_access_is_separate_from_the_payment_ledger():
    economy = _strip_comments(_read(ECON_PAGE))
    services = _strip_comments(_read(SERVICES_PAGE))
    for label, page in (("economy", economy), ("services center", services)):
        assert "owner_override" in page, (
            f"{label} does not expose the configured-owner override")
        assert "effective_entitlements" in page, (
            f"{label} does not render server-reported effective access")
    assert "holdings.map" in economy, (
        "the economy page must preserve actual product-entitlement records")
    assert "entitlementRows.map" in services, (
        "the services center must preserve actual product-entitlement records")
    assert "Recorded product-entitlement ledger" in economy
    assert "RECORDED PRODUCT-ENTITLEMENT LEDGER" in services


# -- UX-10 Developer Home (row 764): version / health / measured verification --

VERIFY_PATH = "/system/verification"
HEALTH_PATH = "/health"
DEV_HOME_HINTS = ("/system/verification", "/system/health", "/health")
DEV_HOME_SERVICE = (
    'authorizedFetch("/health")',
    'authorizedFetch("/system/verification")',
)
DEV_HOME_LOADERS = ("getHealth", "getSystemHealth", "getVerification")


def test_developer_home_reads_the_registered_verification_routes_end_to_end():
    """Developer Home reads the registered health + verification routes.

    UX-10 (spec section 8 Developer Home: System Version + Repository Health +
    Build PASS + the measured test count) wires three reads through the service
    layer: /health (version), /system/health (repository health) and
    /system/verification (the measured gate run). The guard walks the whole
    chain -- service literal, FastAPI registration, page loader call -- so a
    loader defined but never used, or aimed at an unregistered path, fails. The
    developer surface mutates nothing: no raw postJson on the page.
    """
    page = _strip_comments(_read(DEV_PAGE))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for literal in DEV_HOME_SERVICE:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    for route in (HEALTH_PATH, VERIFY_PATH):
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in DEV_HOME_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the Developer Home skips the {loader} loader")
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")
    assert "postJson(" not in page, (
        "the Developer Home posts outside the service layer")


def test_developer_home_derives_every_field_from_the_payloads():
    """Every Developer Home figure comes from a payload, not the page.

    /health carries `version`; /system/health carries `overall` + a
    `components` dict; /system/verification carries `present`, `gates` (each
    with `ok`, optional `detail` and the pytest `passed`), `summary`
    (`passed` / `gates_total`) and `generated_at`. Each accessor must stay on
    the page, the version/test figures the surface could hard-code must not
    appear as literals, and the three reads keep their route hints.
    """
    body = _strip_comments(_read(DEV_PAGE))
    for literal in ('"1.0.0"', '"1969"', '"1970"', '"175"', '"OBS-221"'):
        assert literal not in body, (
            f"fabricated developer-home literal in the page: {literal}")
    for field in (".version", ".overall", ".components", ".present",
                  ".gates", ".summary", ".passed", ".generated_at",
                  ".ok", ".detail", ".gates_total"):
        assert field in body, (
            f"the Developer Home stopped deriving from the payload: {field}")
    for hint in DEV_HOME_HINTS:
        assert hint in body, (
            f"the {hint} absent state lost its route hint")
    assert "—" in body, "absent fields no longer render the em dash"


def test_developer_home_is_bilingual_with_visible_states():
    """Developer Home ships EN + AR copy and visible states.

    The DoD applies to this surface too: its labels in both languages, each
    catalogue key referenced from the render (a key defined but never shown is
    dead copy), and the loading card plus EmptyState still on the page so an
    unanswered server or an unrecorded run is visible rather than rendered as
    a fake green.
    """
    body = _strip_comments(_read(DEV_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the UI catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the UI catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "homeTitle", "homeHint", "version", "repoTitle", "overall",
        "components", "verifyTitle", "loadingVerify", "verifyEmpty",
        "verifyEmptyHint", "verifyAt", "gatesLabel", "passedLabel",
        "failedLabel", "pass", "fail", "notRun", "gateRuff", "gateCompile",
        "gatePytest", "gateTsc", "gateVite", "gateSmoke", "sotTitle",
        "sotHint", "sot1", "sot2", "sot3", "sot4", "sot5", "sot6", "sot7",
        "sot8", "routeCatalogue",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("EmptyState", 'source === "loading"'):
        assert state in body, (
            f"the Developer Home page lost the {state} state")


ARCH_REGISTRY = DASH / "lib" / "architecture.ts"
ARCH_EXPLORER = DASH / "components" / "pages" / "ArchitectureExplorer.tsx"
ARCH_PLANES = ("data", "research", "decision", "governance", "execution")


def _registered_paths() -> set[str]:
    api = _read(REPO / "operations" / "api.py")
    return set(re.findall(
        r'@app\.(?:get|post|put|patch|delete)\("([^"]+)"', api))


def _architecture_planes_body() -> str:
    registry = _strip_comments(_read(ARCH_REGISTRY))
    anchor = "ARCHITECTURE_PLANES: ArchitecturePlane[] = ["
    assert anchor in registry, (
        "the architecture registry lost its ARCHITECTURE_PLANES array")
    return registry[registry.index(anchor):]


def test_architecture_explorer_cites_only_registered_routes_and_real_tests():
    """The static registry may cite only routes the server serves and real tests.

    UX-11 (spec section 11: "Static registry from PROJECT_MAP/MAST") renders an
    index of the five planes. A static index is the easiest place to let a route
    or a test path rot, so both halves are checked against the live repo: every
    `api` entry must be a path FastAPI registers, every `tests` entry must be a
    file or directory that exists, the plane order must be the canonical five,
    and the Developer Hub must actually render the explorer.
    """
    assert ARCH_REGISTRY.exists(), "lib/architecture.ts is missing"
    body = _architecture_planes_body()

    order_match = re.search(
        r'ARCHITECTURE_PLANE_ORDER\s*=\s*\[(.*?)\]',
        _strip_comments(_read(ARCH_REGISTRY)), re.S)
    assert order_match, "the canonical plane order is gone"
    order = tuple(re.findall(r'"([^"]+)"', order_match.group(1)))
    assert order == ARCH_PLANES, (
        f"the plane order drifted from DATA/RESEARCH/DECISION/GOVERNANCE/"
        f"EXECUTION: {order}")

    cited = []
    for block in re.findall(r'api:\s*\[(.*?)\]', body, re.S):
        cited += re.findall(r'"([^"]+)"', block)
    assert cited, "the registry cites no API routes"
    registered = _registered_paths()
    missing = sorted({p for p in cited if p not in registered})
    assert not missing, (
        f"the registry cites routes the server does not register: {missing}")

    test_cited = []
    for block in re.findall(r'tests:\s*\[(.*?)\]', body, re.S):
        test_cited += re.findall(r'"([^"]+)"', block)
    assert test_cited, "the registry cites no test paths"
    missing_tests = sorted({p for p in test_cited if not (REPO / p).exists()})
    assert not missing_tests, (
        f"the registry cites test paths that do not exist: {missing_tests}")

    page = _strip_comments(_read(DEV_PAGE))
    assert 'import ArchitectureExplorer' in page, (
        "the Developer Hub no longer imports the Architecture Explorer")
    assert "<ArchitectureExplorer" in page, (
        "the Architecture Explorer is imported but never rendered")


def test_architecture_registry_gives_every_node_all_nine_fields():
    """Every node carries the nine spec fields, and its provenance is real.

    Spec section 8 requires each node to expose Purpose / Authority / Inputs /
    Outputs / Dependencies / API / Tests / Security / Change History. A node
    missing a field, an array (not a string) for API or Tests, a duplicate node
    id, or a Change History token that names a milestone or decision row absent
    from PROJECT_MAP.md all fail -- so the index cannot cite provenance that was
    never recorded.
    """
    body = _architecture_planes_body()
    node_ids = re.findall(r'nodeId:\s*"([^"]+)"', body)
    assert node_ids, "the registry has no nodes"
    assert len(node_ids) == len(set(node_ids)), (
        f"duplicate node ids: {[i for i in node_ids if node_ids.count(i) > 1]}")

    count = len(node_ids)
    for field in ("purpose", "authority", "inputs", "outputs",
                  "dependencies", "security"):
        found = len(re.findall(rf"^\s*{field}:", body, re.M))
        assert found == count, (
            f"{found} nodes carry `{field}:`, expected {count}")
    assert len(re.findall(r'api:\s*\[', body)) == count, (
        "every node must carry exactly one api array")
    assert len(re.findall(r'tests:\s*\[', body)) == count, (
        "every node must carry exactly one tests array")

    histories = re.findall(r'changeHistory:\s*"([^"]+)"', body)
    assert len(histories) == count, (
        "every node must carry exactly one changeHistory")
    project_map = _read(REPO / "PROJECT_MAP.md")
    offenders = []
    for history in histories:
        tokens = re.findall(r"M\d+\.\d+|row \d+", history)
        if not tokens:
            offenders.append(f"{history!r}: no milestone/row token")
            continue
        for token in tokens:
            if token.startswith("M"):
                present = token in project_map
            else:
                number = token.split()[1]
                present = (f"row {number}" in project_map
                           or f"| {number} |" in project_map)
            if not present:
                offenders.append(f"{token} (in {history!r})")
    assert not offenders, (
        f"the registry cites provenance absent from PROJECT_MAP.md: {offenders}")


def test_architecture_explorer_is_bilingual_with_visible_states():
    """The explorer ships EN + AR copy and visible states.

    The DoD applies to the static index too: every catalogue key present in both
    languages and referenced from the render, and the two visible states that
    keep a static tree honest -- a select-a-node hint while nothing is open and
    an empty-plane branch -- still on the page.
    """
    body = _strip_comments(_read(ARCH_EXPLORER))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, "the explorer catalogue no longer has en/ar blocks"
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the explorer catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "archTitle", "archHint", "staticNote", "nodesLabel", "nodeHint",
        "emptyPlane", "noApi", "noTests", "fieldPurpose", "fieldAuthority",
        "fieldInputs", "fieldOutputs", "fieldDependencies", "fieldApi",
        "fieldTests", "fieldSecurity", "fieldChangeHistory",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("openNode === null", "plane.nodes.length === 0"):
        assert state in body, (
            f"the explorer lost the {state} visible state")


ROADMAP_PAGE = DASH / "components" / "pages" / "RoadmapExplorer.tsx"
ROADMAP_PATH = "/roadmap/status"
ROADMAP_SERVICE = ('authorizedFetch("/roadmap/status")',)


def test_roadmap_explorer_reads_the_registered_route_end_to_end():
    """The Roadmap Explorer reads only a route FastAPI registers, end to end.

    UX-12 (spec section 11: "Live from PROJECT_MAP") wires one read through the
    service layer: /roadmap/status, the live parse of PROJECT_MAP.md. The guard
    walks the whole chain -- service literal, FastAPI registration, page loader
    call -- and confirms the Developer Hub renders the explorer. The surface
    mutates nothing: no raw postJson on the page.
    """
    assert ROADMAP_PAGE.exists(), "RoadmapExplorer.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for literal in ROADMAP_SERVICE:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    assert re.search(
        r'@app\.get\("' + re.escape(ROADMAP_PATH) + r'"\)', server), (
        f"{ROADMAP_PATH} is not a registered FastAPI route")
    assert "async getRoadmap(" in service, (
        "the service layer no longer defines getRoadmap")
    page = _strip_comments(_read(ROADMAP_PAGE))
    assert "api.getRoadmap(" in page, (
        "the Roadmap Explorer skips the getRoadmap loader")
    assert "postJson(" not in page, (
        "the Roadmap Explorer posts outside the service layer")
    hub = _strip_comments(_read(DEV_PAGE))
    assert "import RoadmapExplorer" in hub, (
        "the Developer Hub no longer imports the Roadmap Explorer")
    assert "<RoadmapExplorer" in hub, (
        "the Roadmap Explorer is imported but never rendered")


def test_roadmap_explorer_derives_every_field_from_the_payload():
    """Every Roadmap figure comes from the payload, not the page.

    /roadmap/status carries `present`, `source`, `generated_at`, `counts`
    (phases / milestones_done / milestones_total / open_work / decision_rows),
    `phases` (each with `total`, `done` and `items` of `ref` / `goal` /
    `status` / `done`), `decision_log` (`row` / `date` / `summary`) and
    `open_work` (`title`). Each accessor must stay on the page, and the counts a
    surface could hard-code must not appear as literals.
    """
    body = _strip_comments(_read(ROADMAP_PAGE))
    for literal in ('"70"', '"36"', '"11"', '"Phase 1"', '"M1.1"',
                    '"Control Plane"', '"2026-10-09"'):
        assert literal not in body, (
            f"fabricated roadmap literal in the page: {literal}")
    for field in (".present", ".counts", ".phases", ".decision_log",
                  ".open_work", ".done", ".total", ".items", ".ref", ".goal",
                  ".status", ".row", ".date", ".summary", ".title",
                  ".generated_at", ".milestones_done", ".milestones_total",
                  ".decision_rows"):
        assert field in body, (
            f"the Roadmap Explorer stopped deriving from the payload: {field}")
    for state in ("EmptyState", 'source === "loading"'):
        assert state in body, (
            f"the Roadmap Explorer lost the {state} state")


def test_roadmap_explorer_is_bilingual_with_visible_states():
    """The Roadmap Explorer ships EN + AR copy and visible states.

    The DoD applies to this live surface too: its labels in both languages,
    each catalogue key referenced from the render, and the loading + EmptyState
    states still on the page so a missing or unreadable map is visible rather
    than rendered as an invented roadmap.
    """
    body = _strip_comments(_read(ROADMAP_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the Roadmap Explorer catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "roadmapTitle", "roadmapHint", "loadingRoadmap", "emptyTitle",
        "emptyHint", "errorTitle", "errorHint", "countsPhases",
        "countsMilestones", "countsOpen", "countsDecisions", "phasesLabel",
        "milestonesLabel", "openWorkLabel", "decisionLogLabel",
        "openWorkEmpty", "decisionEmpty", "done", "open", "updatedLabel",
        "phaseHint", "sourceLabel", "authority",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", 'source === "loading"'):
        assert state in body, (
            f"the Roadmap Explorer lost the {state} state")


WORKFORCE_REGISTRY = DASH / "lib" / "workforce.ts"
WORKFORCE_PAGE = DASH / "components" / "pages" / "AIWorkforceExplorer.tsx"
WORKFORCE_ROUTES = (
    'authorizedFetch("/research/missions")',
    'authorizedFetch("/research/missions/summary")',
    'authorizedFetch("/research/intelligence")',
)
WORKFORCE_ROLES = (
    "CEO", "CTO", "Research Director", "Research Engineer", "Backend Engineer",
    "Frontend Engineer", "Quant Engineer", "Paper Researcher",
    "Data Researcher", "Strategy Researcher",
)


def test_ai_workforce_reads_the_registered_routes_end_to_end():
    """The AI Workforce reads only routes FastAPI registers, end to end.

    UX-13 (spec section 11: "Over /research/intelligence + missions") wires the
    live half of the surface through the service layer: the mission ledger, its
    summary and the Ollama router report. The guard walks the whole chain --
    service literals, FastAPI registrations, page loader calls -- and confirms
    the Developer Hub renders the explorer. The surface mutates nothing: no raw
    postJson on the page.
    """
    assert WORKFORCE_PAGE.exists(), "AIWorkforceExplorer.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for literal in WORKFORCE_ROUTES:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    for path in ("/research/missions", "/research/missions/summary",
                 "/research/intelligence"):
        assert re.search(
            r'@app\.get\("' + re.escape(path) + r'"\)', server), (
            f"{path} is not a registered FastAPI route")
    page = _strip_comments(_read(WORKFORCE_PAGE))
    for loader in ("api.getResearchMissions(", "api.getResearchMissionsSummary(",
                   "api.getResearchIntelligence("):
        assert loader in page, (
            f"the AI Workforce skips the {loader} loader")
    assert "postJson(" not in page, (
        "the AI Workforce posts outside the service layer")
    hub = _strip_comments(_read(DEV_PAGE))
    assert "import AIWorkforceExplorer" in hub, (
        "the Developer Hub no longer imports the AI Workforce")
    assert "<AIWorkforceExplorer" in hub, (
        "the AI Workforce is imported but never rendered")


def test_ai_workforce_registry_cites_only_registered_routes_and_the_gateway():
    """The static roster may cite only routes the server serves, and keeps the gateway.

    The roster is reference copy (spec section 8): every `observes` entry must be
    a path FastAPI registers, the org chart must cover the ten named seats, each
    seat must name a known runtime layer, and the AI Action Gateway must still
    forbid the four actions -- so the roster cannot cite a route that was never
    built or quietly drop a guardrail.
    """
    assert WORKFORCE_REGISTRY.exists(), "lib/workforce.ts is missing"
    registry = _strip_comments(_read(WORKFORCE_REGISTRY))

    cited = []
    for block in re.findall(r"observes:\s*\[(.*?)\]", registry, re.S):
        cited += re.findall(r'"([^"]+)"', block)
    assert cited, "the roster cites no observed routes"
    registered = _registered_paths()
    missing = sorted({p for p in cited if p not in registered})
    assert not missing, (
        f"the roster cites routes the server does not register: {missing}")

    missing_roles = [r for r in WORKFORCE_ROLES if f'"{r}"' not in registry]
    assert not missing_roles, (
        f"the org chart dropped seats: {missing_roles}")
    agent_ids = re.findall(r'agentId:\s*"([^"]+)"', registry)
    assert len(agent_ids) == len(WORKFORCE_ROLES), (
        f"the roster has {len(agent_ids)} seats, expected {len(WORKFORCE_ROLES)}")
    assert len(agent_ids) == len(set(agent_ids)), "duplicate agent ids"

    order_match = re.search(
        r"WORKFORCE_LAYER_ORDER\s*=\s*\[(.*?)\]", registry, re.S)
    assert order_match, "the workforce layer order is gone"
    order = tuple(re.findall(r'"([^"]+)"', order_match.group(1)))
    assert order == ("paperclip", "crewai", "ollama", "engineering"), (
        f"the runtime layer order drifted: {order}")

    gateway = registry[registry.index("AI_GATEWAY_FORBIDDEN"):]
    gateway = gateway[:gateway.index("];")]
    actions = re.findall(r"en:\s*\"([^\"]+)\"", gateway)
    assert len(actions) == 4, (
        f"the AI Action Gateway must forbid four actions, found {actions}")
    for action in ("Promote Live", "Change Risk", "Execute a Trade",
                   "Modify Production"):
        assert f'"{action}"' in gateway, (
            f"the gateway dropped the forbidden action {action!r}")

    histories = re.findall(r'changeHistory:\s*"([^"]+)"', registry)
    assert len(histories) == len(agent_ids), (
        "every seat must carry exactly one changeHistory")
    project_map = _read(REPO / "PROJECT_MAP.md")
    for history in histories:
        tokens = re.findall(r"M\d+\.\d+|row \d+", history)
        assert tokens, f"{history!r}: no milestone/row token"
        for token in tokens:
            if token.startswith("M"):
                assert token in project_map, (
                    f"{history!r}: milestone {token} absent from PROJECT_MAP")
            else:
                number = token.split()[1]
                assert (f"row {number}" in project_map
                        or f"| {number} |" in project_map), (
                    f"{history!r}: decision row {number} absent from PROJECT_MAP")


def test_ai_workforce_explorer_is_bilingual_with_visible_states_and_payload_fields():
    """The AI Workforce derives every live field from the payloads, in both languages.

    The DoD applies to this live surface too: the payload fields it renders must
    stay on the page, the counts a surface could hard-code must not appear as
    literals, its labels must exist in both catalogues and be referenced from the
    render, and the loading + EmptyState states must stay so an empty store is
    visible rather than invented.
    """
    body = _strip_comments(_read(WORKFORCE_PAGE))
    for literal in ('"70"', '"98"', '"99"', '"100"'):
        assert literal not in body, (
            f"fabricated workforce literal in the page: {literal}")
    for field in (".routes", ".tiers", ".task_classes", ".probe", ".reachable",
                  ".configured_model", ".cloud_fallback", ".per_status",
                  ".open", ".total", ".crew", ".task_class", ".role",
                  ".queue_item", ".package", ".priority_score", ".backed_trust",
                  ".brief", ".status", ".model", ".problem", ".title"):
        assert field in body, (
            f"the AI Workforce stopped deriving from the payload: {field}")
    for registry_name in ("WORKFORCE_AGENTS", "WORKFORCE_LAYERS",
                          "AI_GATEWAY_FORBIDDEN", "AI_GATEWAY_RULE"):
        assert registry_name in body, (
            f"the AI Workforce stopped rendering the registry: {registry_name}")

    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the AI Workforce catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "workforceTitle", "workforceHint", "loadingWorkforce", "emptyTitle",
        "emptyHint", "errorTitle", "errorHint", "gatewayLabel",
        "gatewayNoAgent", "rosterLabel", "reportsToLabel", "layerLabel",
        "taskClassLabel", "observesLabel", "missionLabel", "departmentExec",
        "departmentEng", "departmentResearch", "routerLabel", "routerHint",
        "tiersLabel", "taskClassesLabel", "configuredModel", "probeLabel",
        "reachableLabel", "unreachableLabel", "modelsLabel", "cloudLabel",
        "cloudWired", "cloudNotWired", "noModel", "missionsLabel",
        "missionsHint", "missionsTotal", "missionsOpen", "noMissions",
        "runnerDisabled", "runnerStatusLabel", "runnerRunning",
        "runnerEnabledNotRunning", "runnerStatusUnavailable",
        "missionModel", "crewLabel", "queueItemLabel", "priorityLabel",
        "packageLabel", "backedTrustLabel", "updatedLabel", "sourceLabel",
        "authority",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", 'router.source !== "live"',
                  "missionRows.length === 0"):
        assert state in body, (
            f"the AI Workforce lost the {state} state")


FACTORY_REGISTRY = DASH / "lib" / "researchFactory.ts"
FACTORY_PAGE = DASH / "components" / "pages" / "ResearchFactoryExplorer.tsx"
FACTORY_PATH = "/research/factory"
FACTORY_SERVICE = ('authorizedFetch("/research/factory")',)
FACTORY_STAGES = (
    "external_world",
    "n8n",
    "normalization",
    "deduplication",
    "ollama",
    "evidence",
    "research_queue",
    "paperclip_crewai",
    "research_mission",
    "strategy_lab",
    "validation",
    "governance",
)


def test_research_factory_reads_the_registered_factory_route_end_to_end():
    """The Research Factory reads only a route FastAPI registers, end to end.

    UX-14 (spec section 11: "over the whole research surface") wires one live
    read through the service layer: /research/factory, the aggregate pipeline
    count. The guard walks the whole chain -- service literal, FastAPI
    registration, page loader call -- and confirms the Developer Hub renders
    the explorer. The surface mutates nothing: no raw postJson on the page.
    """
    assert FACTORY_PAGE.exists(), "ResearchFactoryExplorer.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for literal in FACTORY_SERVICE:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    assert re.search(
        r'@app\.get\("' + re.escape(FACTORY_PATH) + r'"\)', server), (
        f"{FACTORY_PATH} is not a registered FastAPI route")
    assert "async getResearchFactory(" in service, (
        "the service layer no longer defines getResearchFactory")
    page = _strip_comments(_read(FACTORY_PAGE))
    assert "api.getResearchFactory(" in page, (
        "the Research Factory skips the getResearchFactory loader")
    assert "postJson(" not in page, (
        "the Research Factory posts outside the service layer")
    hub = _strip_comments(_read(DEV_PAGE))
    assert "import ResearchFactoryExplorer" in hub, (
        "the Developer Hub no longer imports the Research Factory")
    assert "<ResearchFactoryExplorer" in hub, (
        "the Research Factory is imported but never rendered")


def test_research_factory_pipeline_derives_every_stage_from_the_payload():
    """The pipeline registry is a faithful mirror of the spec's twelve stages.

    The static catalogue is reference copy (spec section 8, line 140): the
    twelve stages must appear in spec order, every stage must cite one route
    FastAPI actually registers, and every stage must carry bilingual name +
    note. The page must dip live counts from the /research/factory payload --
    no fabricated numeric literal may appear on the page.
    """
    assert FACTORY_REGISTRY.exists(), "lib/researchFactory.ts is missing"
    registry = _strip_comments(_read(FACTORY_REGISTRY))
    ids = re.findall(r'id:\s*"([^"]+)"', registry)
    assert tuple(ids) == FACTORY_STAGES, (
        "the pipeline stages drifted from the spec's order")

    reads = re.findall(r'reads:\s*"([^"]+)"', registry)
    assert len(reads) == len(FACTORY_STAGES), (
        "every stage must cite exactly one read")
    registered = _registered_paths()
    missing = sorted({p for p in reads if p not in registered})
    assert not missing, (
        f"the pipeline cites routes the server does not register: {missing}")

    names = re.findall(
        r'name:\s*\{\s*en:\s*"[^"]*",\s*ar:\s*"[^"]*",?\s*\}', registry)
    notes = re.findall(
        r'note:\s*\{\s*en:\s*"[^"]*",\s*ar:\s*"[^"]*",?\s*\}', registry)
    assert len(names) == len(FACTORY_STAGES), (
        "a stage lost its bilingual name")
    assert len(notes) == len(FACTORY_STAGES), (
        "a stage lost its bilingual note")

    body = _strip_comments(_read(FACTORY_PAGE))
    assert not re.findall(r'"[0-9]{2,}"', body), (
        "fabricated numeric literal in the Research Factory page")
    assert "RESEARCH_FACTORY_PIPELINE" in body, (
        "the Research Factory stopped rendering the pipeline registry")
    for field in (".stages", ".stage", ".count", ".reads"):
        assert field in body, (
            f"the Research Factory stopped deriving from the payload: {field}")
    for state in ("EmptyState", 'factory.source === "loading"'):
        assert state in body, (
            f"the Research Factory lost the {state} state")


def test_research_factory_is_bilingual_with_visible_states_and_payload_fields():
    """The Research Factory ships EN + AR copy and visible states.

    The DoD applies to this live surface too: the payload and registry fields
    it renders must stay on the page, its labels must exist in both catalogues
    and be referenced from the render, and the loading + EmptyState states must
    stay so an empty or unreachable pipeline is visible rather than invented.
    """
    body = _strip_comments(_read(FACTORY_PAGE))
    for field in (".name", ".note", ".reads", ".stage", ".count"):
        assert field in body, (
            f"the Research Factory stopped deriving from the payload: {field}")
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the Research Factory catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "factoryTitle", "factoryHint", "loadingFactory", "emptyTitle",
        "emptyHint", "errorTitle", "errorHint", "pipelineLabel", "stageCount",
        "readsLabel", "countUnavailable", "updatedLabel", "sourceLabel",
        "authority",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", 'factory.source === "loading"',
                  'factory.source !== "live"', "stages.length === 0"):
        assert state in body, (
            f"the Research Factory lost the {state} state")


RISK_PAGE = DASH / "components" / "pages" / "RiskCenterPage.tsx"
RISK_SHELL = DASH / "components" / "AppShell.tsx"
RISK_SERVICE = (
    'authorizedFetch("/portfolio/state")',
    'authorizedFetch("/challenge/status")',
)
RISK_PATHS = ("/portfolio/state", "/challenge/status")


def test_risk_center_reads_the_registered_risk_routes_end_to_end():
    """The Risk Center reads only routes FastAPI registers, end to end.

    UX-15 (spec section 7: the Risk Center's "Risk Status LOW + Daily Loss /
    Max Drawdown / Exposure / Concentration / Challenge / Governor") extends the
    surface with two more live reads through the service layer: /portfolio/state
    and /challenge/status. The guard walks the whole chain -- service literal,
    FastAPI registration, page loader call -- and confirms the shell still wires
    the page. The surface mutates nothing: no raw postJson on the page.
    """
    assert RISK_PAGE.exists(), "RiskCenterPage.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for literal in RISK_SERVICE:
        assert literal in service, (
            f"the service layer no longer targets {literal}")
    for path in RISK_PATHS:
        assert re.search(r'@app\.get\("' + re.escape(path) + r'"\)', server), (
            f"{path} is not a registered FastAPI route")
    for loader in ("async getPortfolioState(", "async getChallengeStatus("):
        assert loader in service, (
            f"the service layer no longer defines {loader}")
    page = _strip_comments(_read(RISK_PAGE))
    for call in ("api.getPortfolioState(", "api.getChallengeStatus("):
        assert call in page, f"the Risk Center skips the {call} loader"
    assert "postJson(" not in page, (
        "the Risk Center posts outside the service layer")
    shell = _strip_comments(_read(RISK_SHELL))
    assert 'lazy(() => import("./pages/RiskCenterPage"))' in shell, (
        "the shell no longer lazy-loads the Risk Center")
    assert 'page === "risk" && <RiskCenterPage' in shell, (
        "the Risk Center is imported but never rendered")


def test_risk_center_status_band_derives_from_payloads_and_blocks_honestly():
    """The section-7 band derives from the payloads and blocks honestly.

    Every tile must dip a live field -- daily loss, drawdown, exposure,
    concentration, challenge permission, governor policy -- and a blocked trade
    must render the spec-7 affordance (Reason / Source / Action) rather than a
    fabricated row. The page must not carry the vendor mock literals it used to
    fall back to, and the loading + Error + EmptyState states must stay.
    """
    body = _strip_comments(_read(RISK_PAGE))
    for field in (".daily_pnl", ".current_drawdown", ".gross_exposure",
                  ".concentration", ".can_open_new_position",
                  ".refusal_reason", ".policy_source", ".headroom"):
        assert field in body, (
            f"the Risk Center stopped deriving from the payload: {field}")
    assert '"TRADE BLOCKED"' in body, (
        "the Risk Center lost the TRADE BLOCKED affordance")
    assert "t.governorSource" in body and "t.noOverride" in body, (
        "the TRADE BLOCKED affordance lost its Source/Action lines")
    for literal in ('"8.8"', '"7.2"', "VTO-012", "TKT-035",
                    "≤10% per symbol", "ATR × 1.5 max risk/trade"):
        assert literal not in body, (
            f"fabricated risk literal in the page: {literal}")
    for state in ("LoadingState", "ErrorState", "EmptyState"):
        assert state in body, f"the Risk Center lost the {state} state"


def test_risk_center_clock_unknown_is_not_attributed_to_the_governor():
    """An unknowable tournament clock/window is a distinct, fail-closed state.

    `window_clock_unknown` (and `policy_unknown`) mean truth could not be
    established, so no rule was evaluated. The Risk Center must show a separate
    "not gradeable" tile sourced to the challenge window / broker clock -- not
    the red "TRADE BLOCKED / Risk Governor / no override" tile, which falsely
    claims a governor veto that never happened. A real veto or a knowable closed
    window still uses the spec-7 blocked affordance, with honest attribution.
    """
    body = _strip_comments(_read(RISK_PAGE))
    # Derived from the authoritative challenge fields, not invented locally.
    for token in (".clock_known", '"window_clock_unknown"', '"policy_unknown"',
                  "challengeUnverifiable"):
        assert token in body, f"clock-unknown state stopped deriving truth: {token}"
    # The distinct amber state exists, is gated on the unverifiable condition,
    # and is sourced to the challenge status rather than the governor.
    unknown_at = body.find("challengeUnverifiable && (")
    blocked_at = body.find("blockedNow && !challengeUnverifiable")
    assert 0 < unknown_at < blocked_at, (
        "clock-unknown tile is not rendered before / distinct from the blocked tile")
    amber = body[unknown_at:blocked_at]
    for token in ("t.entryNotGradeable", "t.challengeSource",
                  "t.clockUnknownAction", "t.blockedDetail"):
        assert token in amber, f"clock-unknown tile lost an honest line: {token}"
    assert "t.governorSource" not in amber and "t.noOverride" not in amber, (
        "clock-unknown tile falsely claims a governor veto / no override")
    # The generic blocked tile no longer hard-codes the governor as its source;
    # it attributes vetoes to the governor and window closures to the challenge.
    assert "blockedByGovernor ? t.governorSource : t.challengeSource" in body, (
        "blocked tile still misattributes every block to the Risk Governor")
    assert "blockedByGovernor ? t.noOverride : t.windowClosedAction" in body, (
        "blocked tile lost truthful action attribution")


def test_risk_center_is_bilingual_with_visible_states_and_mocks_retired():
    """The Risk Center ships EN + AR copy and retires its inline mocks.

    The DoD applies to this live surface too: the payload fields it renders must
    stay on the page, its labels must exist in both catalogues and be referenced
    from the render, and the loading + Error + EmptyState states must stay so an
    empty store is visible rather than invented. The four inline mock arrays the
    surface used to render when the API was down must stay gone.
    """
    body = _strip_comments(_read(RISK_PAGE))
    for mock_name in ("mockWarnings", "mockExposures", "mockConstraints",
                      "vetoesFallback"):
        assert mock_name not in body, (
            f"the Risk Center reintroduced fabricated rows: {mock_name}")
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the Risk Center catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "statusBandLabel", "riskStatusLabel", "riskStatusLow",
        "riskStatusElevated", "dailyLossLabel", "maxDrawdownLabel",
        "exposureLabel", "concentrationLabel", "challengeLabel",
        "governorLabel", "gatesSuffix", "challengeOpen", "challengeBlockedVal",
        "notManaged", "topLabel", "tradeBlocked", "blockedReason",
        "blockedSource", "blockedAction", "governorSource", "noOverride",
        "challengeClockUnknownVal", "entryNotGradeable", "challengeSource",
        "clockUnknownAction", "windowClosedAction", "blockedDetail",
        "loadingRisk", "emptyTitle", "emptyHint", "errorTitle", "errorHint",
        "updatedLabel", "sourceLabel", "authority",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState",
                  'riskSource === "loading"'):
        assert state in body, f"the Risk Center lost the {state} state"


EXEC_PAGE = DASH / "components" / "pages" / "ExecutionCenterPage.tsx"
EXEC_SHELL = DASH / "components" / "AppShell.tsx"
EXEC_SERVICE = 'authorizedFetch("/execution/truth")'
EXEC_PATHS = ("/execution/truth",)


def test_execution_center_reads_the_registered_execution_truth_route_end_to_end():
    """The Execution Center reads only routes FastAPI registers, end to end.

    UX-16 (spec section 7 line 118, the Execution Truth Plane: intent -> order
    -> acknowledgement -> fill -> position -> close -> real PnL) is a new
    read-only aggregate surface. The guard walks the whole chain -- service
    literal, FastAPI registration, page loader call -- and confirms the shell
    still wires the page. The surface mutates nothing: no raw postJson on the
    page.
    """
    assert EXEC_PAGE.exists(), "ExecutionCenterPage.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert EXEC_SERVICE in service, (
        "the service layer no longer targets /execution/truth")
    for path in EXEC_PATHS:
        assert re.search(r'@app\.get\("' + re.escape(path) + r'"\)', server), (
            f"{path} is not a registered FastAPI route")
    assert "async getExecutionTruth(" in service, (
        "the service layer no longer defines getExecutionTruth")
    page = _strip_comments(_read(EXEC_PAGE))
    assert "api.getExecutionTruth(" in page, (
        "the Execution Center skips the getExecutionTruth loader")
    assert "postJson(" not in page, (
        "the Execution Center posts outside the service layer")
    # Site completion: execution lives inside the account page
    # (trades tab, scoped to the selected account), not a nav tab.
    shell = _strip_comments(_read(EXEC_SHELL))
    assert 'items: ["accounts"]' in shell
    assert 'page === "execution"' not in shell
    accounts = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert 'lazy(() => import("./ExecutionCenterPage"))' in accounts
    assert "<ExecutionCenterPage lang={lang} embedded" in accounts


def test_execution_center_pipeline_derives_every_stage_from_the_payload():
    """The section-7 pipeline and truth metrics derive from the payload.

    Every lifecycle stage (intent / order / acknowledgement / fill / position /
    close / real pnl) must dip a live field of /execution/truth, the fill ratio
    and rejection counts must come from the payload, and the venue / broker
    ticket / strategy / decision attribution must be rendered from order fields
    -- nothing the spec illustrates may be hard-coded. The absent value shows
    "—" rather than an invented zero.
    """
    body = _strip_comments(_read(EXEC_PAGE))
    for field in (".intents", ".pending", ".submitted", ".filled",
                  ".positions_open", ".positions_closed", ".realized_pnl",
                  ".fill_ratio", ".rejections", ".avg_slippage",
                  ".avg_latency_ms", ".fees", ".unrealized_pnl",
                  ".total_volume", ".venues", ".venue_order_ref",
                  ".risk_decision_id", ".strategy_id", ".slippage"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the Execution Center stopped deriving from the payload: {field}")
    for literal in ('"Executed Instantly"', '"0 ms"', "SLIP-0", "100.0%",
                    '"Instant Fill"', "VERTEX-N"):
        assert literal not in body, (
            f"fabricated execution literal in the page: {literal}")
    for state in ("LoadingState", "ErrorState", "EmptyState"):
        assert state in body, f"the Execution Center lost the {state} state"


def test_execution_center_is_bilingual_with_visible_states_and_no_inline_mocks():
    """The Execution Center ships EN + AR copy and carries no inline mocks.

    The DoD applies to this live surface too: the payload fields it renders
    must stay on the page, its labels must exist in both catalogues and be
    referenced from the render, and the loading + Error + EmptyState states
    must stay so an empty store is visible rather than invented. There must be
    no inline mock arrays behind the live/read fallback.
    """
    body = _strip_comments(_read(EXEC_PAGE))
    for mock_name in ("mockOrders", "mockPositions", "mockLifecycle",
                      "execFallback"):
        assert mock_name not in body, (
            f"the Execution Center reintroduced fabricated rows: {mock_name}")
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the Execution Center catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "pipelineLabel", "lifecycleLabel", "fillRatioLabel", "rejectionsLabel",
        "pipelineIntent", "pipelineOrder", "pipelineAck", "pipelineFill",
        "pipelinePosition", "pipelineClose", "pipelinePnl",
        "avgSlippageLabel", "avgLatencyLabel", "feesLabel",
        "realizedPnlLabel", "unrealizedPnlLabel", "totalVolumeLabel",
        "accountLabel", "brokerLabel", "serverLabel", "loginLabel",
        "currencyLabel", "balanceLabel", "equityLabel", "venuesLabel",
        "metricsTitle", "ordersTitle", "positionsTitle", "learningTitle",
        "ticketLabel", "strategyLabel", "decisionLabel", "slippageLabel",
        "loadingExec", "emptyTitle", "emptyHint", "errorTitle", "errorHint",
        "updatedLabel", "sourceLabel", "authority", "readOnlyTag",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState",
                  'source === "loading"'):
        assert state in body, f"the Execution Center lost the {state} state"


LEARN_PAGE = DASH / "components" / "pages" / "LearningPage.tsx"
LEARN_SHELL = DASH / "components" / "AppShell.tsx"
LEARN_ROUTES = (
    "/learning/split",
    "/monitoring/drift",
    "/ops/autonomous/status",
)
LEARN_LOADERS = (
    "getLearningSplit",
    "getMonitoringDrift",
    "getAutonomousOpsStatus",
)


def test_learning_center_reads_only_registered_routes_end_to_end():
    """The Learning Center reads are registered routes, end to end.

    UX-17 (spec section 7 line 120) surfaces what the system learned -- the
    research/execution split, market drift register, and
    autonomous-review status (the recommended-research queue moved to
    the one Recommendations section, 2026-12-17) -- all through the service layer.
    Every route the page reads is a literal in `lib/api.ts`, is decorated with
    `@app.get` on the server, and the page actually calls the loader; the shell
    still wires the page, and nothing posts outside the service layer.
    """
    assert LEARN_PAGE.exists(), "LearningPage.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    for route in LEARN_ROUTES:
        assert f'"{route}"' in service, (
            f"the service layer no longer targets {route}")
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'"\)', server), (
            f"{route} is not a registered FastAPI route")
    for loader in LEARN_LOADERS:
        assert f"async {loader}(" in service, (
            f"the service layer no longer defines {loader}")
    page = _strip_comments(_read(LEARN_PAGE))
    for loader in LEARN_LOADERS:
        assert f"api.{loader}(" in page, (
            f"the Learning Center skips the {loader} loader")
    assert "postJson(" not in page, (
        "the Learning Center posts outside the service layer")
    shell = _strip_comments(_read(LEARN_SHELL))
    assert 'lazy(() => import("./pages/LearningPage"))' in shell, (
        "the shell no longer lazy-loads the Learning Center")
    assert 'page === "learning" && <LearningPage' in shell, (
        "the Learning Center is imported but never rendered")


def test_learning_center_derives_every_metric_from_the_payload():
    """Every Learning Center metric dips a live payload field.

    The split (research + execution tracks), the strategy rows, the drift
    register and the quarantine proposals must all
    derive from registered-route payload fields -- nothing the spec or the
    earlier surface illustrated may be hard-coded. The recommendation rail
    must explain the ReviewLoop path and the opt-in autonomous loop, without
    suggesting that this page triggers changes.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    for field in (".by_regime_edge", ".by_session_edge", ".profit_factor",
                  ".strategies", ".passed", ".expected_value",
                  "research.count", "execution.count",
                  "research.win_rate", "execution.win_rate", ".wins",
                  ".losses", ".net_pnl", ".avg_slippage", ".avg_delay_ms",
                  ".avg_fees", ".error_counts", ".fill_count", ".watched",
                  ".alerts", ".watch", ".signals", ".status", ".reasons",
                  ".quarantine_proposals", ".contract", ".current", ".id",
                  ".note"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the Learning Center stopped deriving from the payload: {field}")
    for field in (".enabled_by_env", ".running", ".interval_seconds",
                  ".cycles", ".applied_total", ".last", ".queued",
                  ".applied", ".deferred", ".refused", ".errors",
                  ".error", ".at"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the Learning Center stopped deriving autonomous status: {field}")
    for literal in ('"Open MT5"', '"Place Order"', '"Instantly Applied"',
                    '"AUTO-APPLIED"'):
        assert literal not in body, (
            f"fabricated learning literal in the page: {literal}")
    for token in ("RESEARCH", "VALIDATION", "GOVERNANCE"):
        assert token in body, (
            f"the recommendation rail lost the {token} flow marker")
    assert "≠" in body, "the recommended-not-applied banner disappeared"


def test_learning_center_is_bilingual_with_states_and_no_inline_mocks():
    """The Learning Center ships EN + AR copy, states, and no inline mocks.

    The live surface keeps its catalogue in both languages with every key
    referenced from the render, keeps the loading + Error + EmptyState
    absent-states so an empty store is visible rather than invented, and
    carries no inline mock arrays -- the fabricated record rows of the
    earlier page (LRN-…, +$1,740) must not return.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    for mock_name in ("mockLearn", "mockDrift", "mockRecom", "learnFallback"):
        assert mock_name not in body, (
            f"the Learning Center reintroduced fabricated rows: {mock_name}")
    for leftover in ("LRN-0", "+$1,740", "TKT-0", '"4/6"'):
        assert leftover not in body, (
            f"the old page's fabricated data leaked into the Learning Center: {leftover}")
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    assert 0 < en_at < ar_at, (
        "the Learning Center catalogue no longer has en/ar blocks")
    ar_end = body.find("\n};", ar_at)
    assert ar_end > ar_at, "the catalogue no longer closes with };"
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "recordsTab", "splitTab", "driftTab", "autonomousTab",
        "recordsCount", "researchCount", "executionCount", "driftWatch",
        "researchTrack", "executionTrack", "strategiesLabel",
        "byRegimeLabel", "bySessionLabel", "winRateLabel",
        "expectedValueLabel", "profitFactorLabel", "storageLabel",
        "noteLabel", "winsLabel", "lossesLabel", "netPnlLabel",
        "avgPnlLabel", "avgSlippageLabel", "avgDelayLabel", "avgFeesLabel",
        "fillCountLabel", "errorCountsLabel", "observedLabel",
        "baselineLabel", "currentLabel", "reasonsLabel", "watchedLabel",
        "alertsLabel", "watchLabel", "quarantineLabel", "contractLabel",
        "signalsLabel", "bannerTitle", "bannerBody", "splitTitle",
        "driftTitle", "splitHint", "loadingSplit",
        "loadingDrift", "emptySplitTitle",
        "emptySplitHint", "emptyDriftTitle", "emptyDriftHint",
        "errorSplitTitle",
        "errorSplitHint", "errorDriftTitle", "errorDriftHint",
        "errorRecordsTitle",
        "errorRecordsHint", "emptyRecordsTitle", "emptyRecordsHint",
        "autonomousTitle", "autonomousHint", "loadingAutonomous",
        "errorAutonomousTitle", "errorAutonomousHint", "enabledLabel",
        "enabledState", "disabledState", "intervalLabel", "cyclesLabel",
        "appliedTotalLabel", "lastCycleLabel", "noCycleTitle", "noCycleHint",
        "lastErrorLabel", "reportedErrorsLabel", "noReportedErrors",
        "appliedLabel", "deferredLabel", "refusedLabel", "queueCountLabel",
        "authority", "accountsLabel",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body and f'"{key}"' not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState",
                  'source === "loading"'):
        assert state in body, f"the Learning Center lost the {state} state"


def test_recommendations_live_in_one_section_only():
    """Recommendations unification (2026-12-17): one source section.

    The recommended-research queue used to be a duplicate tab inside the
    Learning Center. It now lives only in the التوصيات section beside the
    live recommendations and their register; learning reads outcomes
    only and must not re-grow a recommendations surface or loader.
    """
    shell = _strip_comments(_read(LEARN_SHELL))
    assert 'items: ["alerts", "register", "recommended-research"]' in shell, (
        "the Recommendations section lost its three unified tabs")
    assert 'lazy(() => import("./pages/RecommendedResearchPage"))' in shell
    assert 'page === "recommended-research" && <RecommendedResearchPage' in shell
    assert '"recommended-research": "propose_only"' in shell
    page_path = DASH / "components" / "pages" / "RecommendedResearchPage.tsx"
    assert page_path.exists(), "RecommendedResearchPage.tsx is missing"
    page = _strip_comments(_read(page_path))
    assert "api.getRecommendations(" in page, (
        "the unified queue no longer reads /recommendations")
    for state in ("LoadingState", "EmptyState", "ErrorState"):
        assert state in page, f"the unified queue lost the {state} state"
    assert "البحث الموصى به" in page and "Recommended Research" in page
    learn = _strip_comments(_read(LEARN_PAGE))
    assert "getRecommendations" not in learn, (
        "Learning re-grew a recommendations loader")
    assert '{ id: "recommendations"' not in learn, (
        "Learning re-grew the duplicate recommendations tab")
    assert "recommendationsTab" not in learn


def test_scorecard_surface_reads_registered_route_end_to_end():
    """The scorecard tab reads one registered read-only route.

    Per-execution design §2-§3: the operator surface is a read of
    GET /device/accounts/{id}/scorecards through the service layer,
    per selected account, with no postJson anywhere on the page.
    """
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    page = _strip_comments(_read(LEARN_PAGE))
    assert "`/device/accounts/${encodeURIComponent(accountId)}" \
        "/scorecards${qs}`" in service
    assert '@app.get("/device/accounts/{account_id}/scorecards")' \
        in server
    assert "async getDeviceScorecards(" in service
    assert "api.getDeviceScorecards(" in page
    assert "api.getAccounts(" in page
    assert '{ id: "scorecards", label: t.scorecardsTab }' in page
    assert "postJson(" not in page


def test_scorecard_surface_derives_from_payload_per_account():
    """Every scorecard figure dips the payload; nothing is combined.

    Cards, safety alerts and pattern alerts render from payload
    fields for the one selected account; the December monitor-only
    and visibility-only declarations come from the payload too.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    for field in (".scorecards", ".safety_alerts", ".pattern",
                  ".december_monitor_only", ".scorecard_keys",
                  ".trade_ref", ".strategy_id", ".symbol", ".mode",
                  ".stages", ".deviations", ".unmeasurable",
                  ".sample_state", ".trades_in_window",
                  ".deviation_count", ".alerts_suppressed_by_cap",
                  ".enabled", ".state"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the scorecard surface stopped deriving: {field}")
    for stage in ("signal", "gates", "order", "fill", "management",
                  "exit", "settlement"):
        assert f'"{stage}"' in body, (
            f"the scorecard surface lost the {stage} stage")
    for verdict in ("as_designed", "deviation_named",
                    "unmeasurable_named"):
        assert verdict in body, (
            f"the scorecard surface lost the {verdict} verdict")
    assert "#c9a227" in body and "#0c2d4d" in body, (
        "the scorecard surface lost the navy/gold identity")


def test_scorecard_surface_is_bilingual_with_named_states():
    """EN + AR copy, and disabled/empty/unreachable stay distinct.

    A disabled flag is a named state, never zero cards; an empty
    account and an unreachable device render their own states.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    ar_end = body.find("\n};", ar_at)
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "scorecardsTab", "scorecardsTitle", "scorecardsHint",
        "scorecardAccountLabel", "loadingScorecards",
        "emptyScorecardsTitle", "emptyScorecardsHint",
        "errorScorecardsTitle", "errorScorecardsHint",
        "disabledScorecardsTitle", "disabledScorecardsHint",
        "decemberMonitorLabel", "visibilityOnlyLabel",
        "safetyAlertsTitle", "noSafetyAlerts", "patternAlertsTitle",
        "insufficientSampleLabel", "tradesInWindowLabel",
        "deviationsLabel", "unmeasurableLabel", "modeLabel",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState"):
        assert state in body



def test_agentic_shadow_surface_reads_registered_route_end_to_end():
    """The agentic tab reads one registered shadow route.

    Agentic design sections 4-6: display/manage only inside the
    Learning Center -- GET /ops/agentic/shadow through the service
    layer, no postJson anywhere on the page, no browser trading.
    """
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    page = _strip_comments(_read(LEARN_PAGE))
    assert '"/ops/agentic/shadow"' in service
    assert '@app.get("/ops/agentic/shadow")' in server
    assert "async getAgenticShadow(" in service
    assert "api.getAgenticShadow(" in page
    assert '{ id: "agentic", label: t.agenticTab }' in page
    assert "postJson(" not in page


def test_agentic_shadow_surface_derives_from_payload():
    """Every team/log figure dips the payload; nothing invented.

    Bounded authority (owns/never/output), the named gap, the
    waiting queue, the audit log and the resource guard render
    from payload fields; shadow and December monitor-only are
    declared, never a live claim.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    for field in (".teams", ".messages", ".waiting_queue",
                  ".resource_guard", ".team_id", ".name_en",
                  ".name_ar", ".owns", ".never", ".output",
                  ".departments", ".live_components", ".named_gap",
                  ".messages_in_window", ".kind", ".status",
                  ".goal", ".account_id", ".evidence_ref",
                  ".requested_action", ".summary", ".mode",
                  ".enabled", ".state", ".authority",
                  ".live_effect", ".min_free_mb",
                  ".max_concurrent_shadow_agents",
                  ".priority_teams"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the agentic surface stopped deriving: {field}")
    assert "#c9a227" in body and "#0c2d4d" in body, (
        "the agentic surface lost the navy/gold identity")


def test_agentic_shadow_surface_is_bilingual_with_named_states():
    """EN + AR copy, and disabled/empty/unreachable stay distinct.

    A disabled flag is a named state, never zero teams acting; an
    empty log and an unreachable route render their own states.
    """
    body = _strip_comments(_read(LEARN_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    ar_end = body.find("\n};", ar_at)
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "agenticTab", "agenticTitle", "agenticHint",
        "loadingAgentic", "emptyAgenticTitle", "emptyAgenticHint",
        "errorAgenticTitle", "errorAgenticHint",
        "disabledAgenticTitle", "disabledAgenticHint",
        "agenticShadowLabel", "agenticOwnsLabel",
        "agenticNeverLabel", "agenticOutputLabel",
        "agenticGapLabel", "agenticLiveLabel",
        "agenticDepartmentsLabel", "agenticWaitingTitle",
        "agenticNoWaiting", "agenticLogTitle",
        "agenticEvidenceLabel", "agenticResourceLabel",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState"):
        assert state in body

SERVICES_PAGE = DASH / "components" / "pages" / "ServicesCenterPage.tsx"


def test_services_center_is_a_bilingual_read_only_live_view():
    assert SERVICES_PAGE.exists(), "ServicesCenterPage.tsx is missing"
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    page = _strip_comments(_read(SERVICES_PAGE))
    for route in ("/auth/session", "/users/current/plan", "/accounts"):
        assert f'"{route}"' in service, (
            f"the service layer no longer reads {route}")
    assert "`/payments/products${query}`" in service
    assert "`/payments/wallet/${encodeURIComponent(userId)}`" in service
    for route in ("/auth/session", "/users/current/plan", "/accounts",
                  "/payments/products"):
        assert re.search(
            r'@app\.get\("' + re.escape(route) + r'(?:"|\?)', server), (
            f"{route} is not a registered FastAPI read")
    assert '@app.get("/payments/wallet/{user_id}")' in server
    for loader in ("getAuthSession", "getSubscriberPlan", "getAccounts",
                   "getProducts", "getWallet"):
        assert f"api.{loader}(" in page, (
            f"the Services Center skips the {loader} loader")
    assert "session.data.authenticated" in page
    assert "session.data.user_id" in page
    assert "BillingActivityCard" in page
    assert "No authenticated session" in page
    assert "plan.data.expiresAt" in page, (
        "the Services Center must show recorded subscription expiry")
    assert "ownerOverride" in page
    assert "PRIMARY OWNER — PERMANENT PLAN ACCESS" in page
    assert "owner_override" in page
    assert "effective_entitlements" in page
    assert "PRIMARY OWNER — PERMANENT SERVICE ACCESS" in page
    assert "postJson(" not in page and "api.delete" not in page, (
        "the Services Center must not mutate account or service state")
    for state in ('source === "live"', 'source === "loading"', "SourceBadge",
                  "UnreachableState", "EmptyState"):
        assert state in page, f"the Services Center lost {state}"
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert shell.count('{ id: "services",') == 2, (
        "the Services Center needs both EN and AR navigation labels")
    assert '{page === "services" &&' in shell


def test_dashboard_api_service_uses_the_configured_deployment_origin():
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    # The canonical build-time variable is VITE_API_URL. A local `.env` may also
    # spell it VITE_API_BASE_URL, so that alias is allowed as an intermediate
    # term -- but the localhost origin must remain the *last* fallback and must
    # never precede the environment lookup.
    assert re.search(
        r"let baseUrl\s*=\s*\(\s*import\.meta\.env\.VITE_API_URL\s+as\s+"
        r"string\s*\|\s*undefined\s*\)\s*\|\|\s*"
        r"(?:\(\s*import\.meta\.env\.VITE_API_BASE_URL\s+as\s+string\s*"
        r"\|\s*undefined\s*\)\s*\|\|\s*)?"
        r'"http://127\.0\.0\.1:8000"',
        service,
    ), (
        "all service-layer reads must use the build-time API URL on hosted "
        "deployments, retaining localhost only as the development fallback")


def test_direct_account_registration_sends_no_credentials_and_is_gated():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    direct = re.search(
        r"const runDirectRegister = async \(\) => \{(?P<body>.*?)"
        r"\n  \};\s*\n\s*const vaultPayload",
        page,
        flags=re.S,
    )
    assert direct, "AccountsPage is missing the direct-registration path"
    body = direct.group("body")
    assert "if (!canRegister)" in body
    assert "prepareChallengeProgram" not in body, (
        "direct registration must use existing challenge policy/bindings, "
        "not create or update them")
    request = re.search(
        r"api\.registerAccount\(\{(?P<payload>.*?)\}\);", body, flags=re.S)
    assert request, "the direct path must use the account API service"
    payload = request.group("payload")
    for field in ("venue:", "venue_login:", "venue_server:",
                  "account_kind:", "provider:", "provider_product_type:",
                  "display_name:"):
        assert field in payload, f"direct registration omits {field}"
    for secret in ("password", "api_key", "api_secret", "passphrase",
                   "credentials", "secrets"):
        assert secret not in payload, (
            f"direct registration must not send {secret}")
    assert 'authorizedFetch("/entitlements/status")' in service
    assert 'res.data?.owner_override === true' in page
    assert 'res.data?.subscription_status === "active"' in page
    assert 'res.data?.entitlements?.can_trade === true' in page
    assert "uses its existing binding and policy" in page
    assert "it will not create or change them" in page


def test_fortraders_account_type_channel_is_curated_unverified_and_mt5_only():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    backend = _strip_comments(_read(REPO / "operations" / "api.py"))

    assert "FORTRADERS · MT5 PRODUCT CHANNEL" in page
    assert 'source === "mt5"' in page
    assert "disabled={!item.selection_enabled}" in page
    assert "not a live offer or price feed" in page
    assert "does not prove purchase, enrollment, event fee, account kind, policy, or trading permission" in page
    assert "provider_product_type: forTradersProductType" in page
    assert "ForTraders type · unverified" in page
    assert "report.identity.provider_product_type" in page
    assert "forTradersTypes={forTradersCatalog.data?.account_types ?? []}" in page
    assert 'report.identity.provider_basis === "probe"' in page
    assert 'report.verification.status === "verified"' in page
    assert "autoRegisterForTraders" not in page  # step 4: MT5 scan never registers
    assert "await api.onboardingApprove({" in page
    assert "api.setAccountCredentials(" in page
    assert "api.startAccountRuntime(" not in page, (
        "worker lifecycle is Host-only; the page must not start a worker")
    assert "the Host starts the account worker" in page
    assert "decision desk" in page
    assert "async getForTradersAccountCatalog()" in service
    assert "/challenge/providers/fortraders/account-catalog" in service
    assert '@app.get("/challenge/providers/fortraders/account-catalog")' in backend


def test_direct_challenge_registration_shows_read_only_registered_policy_options():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert re.search(
        r'\{source === "mt5" && accountKind === "challenge" && \(\s*'
        r'<div.*?REGISTERED COMPETITION POLICY',
        page,
        flags=re.S,
    ), "direct MT5 challenge registration must show existing policy options"
    assert "Choose only a policy already recorded for this provider/program." in page
    assert "it does not create, change, or prove either." in page


def test_owner_account_registration_defaults_to_direct_without_subscription_renewal():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert 'setRegistrationMode(owner ? "direct" : "verify")' in page
    assert 'setRegistrationMode(ownerOverride ? "direct" : "verify")' in page
    assert "Permanent owner service access: no subscription renewal is required" in page
    assert "CAN_TRADE is still required" in page
    assert "Register without verification" in page
    assert "Read-only verification" in page


def test_account_cards_separate_governance_period_from_record_status():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert 'api.getChallengePolicies("", "")' in page
    assert 'api.getChallengePrograms()' in page
    assert 'if (venueKey(row.venue) !== "mt5") return null;' in page
    assert 'if (!(binding?.program ?? row.program ?? "").trim()) return null;' in page
    assert "policy.effective_until?.slice(0, 10)" in page
    assert "const versionCandidates = covering.length ? covering : serverCandidates;" in page
    assert 'label={`${en ? "RECORD" : "السجل"} · ${(row.status || "—").toUpperCase()}`}' in page
    assert "GOVERNANCE PROGRAM PERIOD" in page
    assert "program timing only; this does not grant service or trading permission" in page


def test_account_learning_panel_uses_owner_scoped_live_history():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert "api.getAccountLearning(accountId)" in page
    assert "ACCOUNT LEARNING" in page
    assert "history_sync_error" in page
    assert "No account experiences yet" in page
    assert '`/accounts/${encodeURIComponent(accountId)}/learning?limit=50`' in service
    assert '@app.get("/accounts/{account_id}/learning")' in server
    assert 'record.metadata.get("account_id") == account_id' in _read(
        REPO / "accounts" / "desk.py")


def test_account_strategy_and_desk_controls_use_registered_owner_scoped_routes():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    assert "AccountDecisionDeskPanel" in page
    for loader in ("getAccountDecisionDesk", "getStrategies"):
        assert f"api.{loader}(" in page
        assert f"async {loader}(" in service
    for action in (
        "bindAccountStrategy",
        "unbindAccountStrategy",
        "startAccountDecisionDesk",
        "stopAccountDecisionDesk",
    ):
        assert f"api.{action}(" in page
        assert f"async {action}(" in service
    assert "authorizedFetch(" not in page and "postJson(" not in page, (
        "account controls must go through the typed API service")
    assert "Only registry strategies at validated, paper, or production stage" in page
    assert "Risk Governor remains authoritative" in page
    assert "window.confirm(" in page
    assert "process_alive" in page and "hasEnabledBinding" in page
    assert "execution_readiness" in page
    assert "MT5 LIVE READINESS" in page
    assert "blockers" in page

    for method, route in (
        ("get", "/accounts/{account_id}/decision-desk"),
        ("post", "/accounts/{account_id}/decision-desk/start"),
        ("post", "/accounts/{account_id}/decision-desk/stop"),
        ("get", "/accounts/{account_id}/bindings"),
        ("put", "/accounts/{account_id}/bindings/{strategy_id}"),
        ("delete", "/accounts/{account_id}/bindings/{strategy_id}"),
        ("get", "/strategies"),
    ):
        assert f'@app.{method}("{route}")' in server, (
            f"{method.upper()} {route} is not registered")


def test_account_decision_desk_start_is_confirmed_and_never_closes_positions():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    start = re.search(
        r"async function startDesk\(\) \{(?P<body>.*?)\n  \}",
        page,
        flags=re.S,
    )
    stop = re.search(
        r"async function stopDesk\(\) \{(?P<body>.*?)\n  \}",
        page,
        flags=re.S,
    )
    assert start and stop, "the account decision-desk actions are missing"
    assert start.group("body").index("window.confirm(") < start.group(
        "body"
    ).index("api.startAccountDecisionDesk("), (
        "starting a desk can reach governed execution and needs confirmation")
    assert "may reach governed live execution" in start.group("body")
    assert stop.group("body").index("window.confirm(") < stop.group(
        "body"
    ).index("api.stopAccountDecisionDesk(")
    assert "Open positions are not closed by this action" in stop.group("body")


def test_account_worker_start_is_confirmed_and_uses_the_runtime_route():
    """Worker lifecycle is Host-only in the unified surface.

    The pre-unification page carried a confirmed start-worker action; the
    Host supervises workers now and the runtime start route refuses
    host_only, so the honest surface reports worker status read-only and
    never offers the start. The service loader and its registered route
    remain pinned so the rail itself cannot silently rot.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    assert "async startAccountRuntime(" in service
    assert "`/accounts/${encodeURIComponent(accountId)}/runtime/start`" in service
    assert '@app.post("/accounts/{account_id}/runtime/start")' in server
    assert "api.startAccountRuntime(" not in page, (
        "worker lifecycle is Host-only; the page must not start a worker")
    assert "async function startWorker()" not in page
    assert "The account worker is started by the Host" in page
    assert "worker lifecycle is not controlled from here" in page
    assert "strategy.id.slice(0, 8)" in page
    assert "strategy.variantHash?.slice(0, 12)" in page


def test_competition_manager_uses_owned_account_routes_and_no_policy_defaults():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    manager = _strip_comments(
        _read(DASH / "components" / "pages" / "ChallengeManager.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    assert "<ChallengeManager" in page
    assert "Competition Management" in page
    assert 'useState("")' in page
    for guessed_default in (
        'useState("November Clash")',
        'setChallengeWindowOffset("0")',
        'setChallengeServerOffset("1")',
        'news_mode: "allowed"',
    ):
        assert guessed_default not in page

    for action in (
        "getAccountChallenge",
        "bindAccountChallenge",
        "unbindAccountChallenge",
        "declareAccountChallengeBaseline",
        "registerChallengePolicy",
        "getForTradersPublicReference",
    ):
        assert f"api.{action}(" in manager
        assert f"async {action}(" in service
    assert "status: \"unknown\"" in manager
    assert "status: \"not_applicable\"" in manager
    assert "source not recorded" in manager
    assert 'selectedData?.binding_conflict' in manager
    assert 'selectedData.binding.source !== bindingSource.trim()' in manager
    assert 'sourceLine(en ? "Source" : "المصدر", item.source)' in manager
    assert "window.confirm(" in manager
    for method, route in (
        ("get", "/accounts/{account_id}/challenge"),
        ("post", "/accounts/{account_id}/challenge-binding"),
        ("post", "/accounts/{account_id}/challenge-binding/unbind"),
        ("post", "/accounts/{account_id}/challenge-baseline"),
    ):
        assert f'@app.{method}("{route}")' in server
    assert "ChallengePolicyRegistration" in service


def test_fortraders_public_reference_never_becomes_account_policy():
    manager = _strip_comments(
        _read(DASH / "components" / "pages" / "ChallengeManager.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    fetcher = _read(REPO / "providers" / "fortraders_reference.py")

    route = "/challenge/providers/fortraders/public-reference"
    assert f'@app.get("{route}")' in server
    assert route in service
    assert "policy_imported" in fetcher
    assert 'href="https://fortraders.com/tournaments-terms-conditions"' in manager
    assert "Open Tournament Terms & Conditions" in manager
    assert "never imports this text into an account policy" in manager
    assert "setReferenceVersion" in manager
    assert "fetched_at" in manager
    assert "signed-in details" in manager
    assert "is_authorisation" in fetcher
    assert "_TrustedHostRedirectHandler" in fetcher


def test_mt5_contest_probe_auto_selects_challenge_without_claiming_enrollment():
    """Step 4: the wizard scan no longer classifies MT5 at all --
    contest-mode handling lives in the unified entry, and the page
    refuses MT5 wizard scans with the unified-entry message."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert 'res.data.report.kind_basis === "probe:trade_mode=1"' not in page
    assert "MT5 accounts link only through the unified entry above." in page
    assert "ForTraders says challenges can be customized" in _strip_comments(
        _read(DASH / "components" / "pages" / "ChallengeManager.tsx"))
def test_mt5_challenge_registration_options_come_from_live_policy_registry():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))

    assert "challengePolicies.source !== \"live\"" in page
    assert "challengePolicies.data.detail" in page
    assert "challengePolicyOptions" in page
    assert "policy.provider.trim()" in page
    assert "policy.program.trim()" in page
    assert "serverText(policy.server)" in page
    assert "policy.policy_version" in page
    assert "policy.account_size_source" in page
    assert "drawdown?.source" in page
    assert "policy.effective_window_source" in page
    assert "policy.missing_rules" in page
    assert "setHint(option.provider)" in page
    assert "setChallengeProgram(option.program)" in page
    assert "setChallengeSetupConfirmed(false)" in page
    assert "November Clash" not in page, (
        "event terms must come from the sourced registry, not a hard-coded preset")
    assert "api.registerChallengePolicy(" not in page, (
        "account onboarding may select existing policy, not create/replace it")


def test_offers_page_disables_status_actions_for_unknown_catalogue_status():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "OffersPage.tsx"))

    assert "const status = STATUSES.find((candidate) => candidate === o.status);" in page
    assert "o.status.toUpperCase()" not in page
    assert 'statusLabel("ERROR", lang)' in page
    assert "Offer status is unavailable or invalid; status actions are disabled." in page
    assert "حالة العرض غير متاحة أو غير صالحة؛ إجراءات الحالة معطّلة." in page


def test_okx_daily_preview_is_structural_nonproduction_and_capture_is_explicit():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "OKXEquityResearchPanel.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    assert "api.getOkxEquityDailyValidation(marketId, 60)" in page
    assert "STRUCTURALLY VALID · NOT A STRATEGY TEST" in page
    assert "سليم بنيوياً · ليس اختباراً لاستراتيجية" in page
    assert "production_asset_eligibility" in service or "production_asset_eligibility" in _read(
        DASH / "types" / "index.ts")
    assert "strategy_performance_validated: false" in _read(
        DASH / "types" / "index.ts")
    assert "This preview marks tokenized equity as not production eligible." in page
    assert "تصنّف هذه المعاينة الأصل المرمّز بأنه غير مؤهل للإنتاج." in page
    assert "UTC date gaps are observations only" in page
    assert "فجوات تواريخ UTC ملاحظات فقط" in page
    assert '`/research/equities/okx/daily-validation?${query.toString()}`' in service
    assert '@app.get("/research/equities/okx/daily-validation")' in server
    assert '`/research/equities/okx/daily-capture?${query.toString()}`' in service
    assert '@app.post("/research/equities/okx/daily-capture")' in server
    assert "api.captureOkxEquityDaily(marketId, 60)" in page
    assert "okx-xstocks-public registered as tokenized_equity" in page
    assert "المصدر okx-xstocks-public نشطاً ومسجلاً بنوع tokenized_equity" in page
    assert "authorizedFetch(" in service
    assert "postJson(" not in page


def test_rea_observation_review_uses_registered_route_and_keeps_findings_unverified():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ReaPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    route = (
        "/rea/jobs/{job_id}/observations/"
        "{observation_id}/review"
    )
    assert f'@app.post("{route}")' in server
    assert "api.getReaJob(jobId)" in page
    assert "api.reviewReaObservation(" in page
    assert "observation.review_history" in page
    assert "needs_verification" in page and "needs_external_research" in page
    assert "/observations/${encodeURIComponent(observationId)}/review" in service
    assert "not verified facts" in page and "ليست حقائق متحققة" in page
    assert "لا يؤدي ذلك إلى إرسال المحتوى خارجيًا" in page
    assert "Record review" in page and "سجّل المراجعة" in page


def test_rea_observation_queue_admission_is_explicit_and_uses_registered_route():
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ReaPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    route = (
        "/research/queue/from-rea-observation/"
        "{job_id}/{observation_id}"
    )
    assert f'@app.post("{route}")' in server
    assert "api.enqueueReaObservation(" in page
    assert "async enqueueReaObservation(" in service
    assert (
        "/research/queue/from-rea-observation/"
        "${encodeURIComponent(jobId)}/${encodeURIComponent(observationId)}"
    ) in service
    assert "latestReview?.disposition === \"needs_external_research\"" in page
    assert "feed_evidence" in page
    for field in (
        "expected_value", "data_availability", "research_cost",
        "risk", "novelty", "reproducibility",
    ):
        assert f"{field}:" in page
    assert "none are inferred or prefilled" in page
    assert "لا تُستنتج الدرجات ولا تُملأ مسبقاً" in page
    assert "does not create a mission or authorize a trade" in page
    assert "لا ينشئ مهمة ولا يجيز تداولاً" in page
    assert "postJson(" not in page


def test_chart_connection_flags_are_not_set_from_an_offline_response():
    """A failed chart fetch must not claim to know MT5/CEX status.

    `getChartContext()`'s catch branch carries `connected:false` and
    `engine_running:false` placeholders. Reading those into local state used to
    render a definitive red "MT5 · off" and a fabricated "CEX · binance · paper
    · off" chip when nothing had been observed at all. Those flags are
    authority, so only a live envelope may set them: an offline first load
    reads unknown (null), and a failed silent refresh keeps the last live
    reading while `error`/`provenance` mark the feed stale.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))

    # The offline fallback really does carry false placeholders -- that is why
    # consuming it as truth was a lie rather than a harmless default.
    assert "mt5_status: { connected: false" in service
    assert "engine_running: false" in service

    gated = re.search(
        r'const statusLive = cr\.ok && cr\.source === "live";'
        r'(?P<body>.*?)const fresh = cr\.ok && cr\.data\.ok;',
        page,
        flags=re.S,
    )
    assert gated, "chart status flags are no longer gated on a live envelope"
    body = gated.group("body")
    for live_set in ("setMt5Connected(cr.data.mt5_status.connected)",
                     "applyCex(cr.data.cex_status)"):
        assert live_set in body, f"live status setter left the live gate: {live_set}"
    for unknown_set in ("setMt5Connected(null)", "setCexStatus(null)"):
        assert unknown_set in body, f"offline load no longer reads unknown: {unknown_set}"

    # No second, unconditional set of either flag anywhere on the page.
    assert page.count("setMt5Connected(") == 2
    assert page.count("setCexStatus(") == 2
    assert page.count("applyCex(") == 1

    # Unknown renders as a neutral "MT5 …" chip, not the definitive red "off".
    assert 'mt5Connected === null ? "MT5 …"' in page
    assert 'mt5Connected === null ? "#64748b" : mt5Connected ?' in page
    assert "{cexStatus ? (" in page


def test_operator_unverified_marker_is_a_shared_ui_backend_contract():
    """The marker the UI uses to demote manual choices is the one the API refuses.

    `ChallengeManager` forces operator-prefilled fields back to `unknown` using
    a machine marker; `POST /challenge/policies` refuses that same marker as a
    source so a direct API call cannot launder it into a known provider rule.
    If either side changes its literal alone, the honesty check silently stops
    working on one side, so the shared literal is pinned here.
    """
    manager = _strip_comments(
        _read(DASH / "components" / "pages" / "ChallengeManager.tsx"))
    server = _read(REPO / "operations" / "api.py")
    matched = re.search(r'const OPERATOR_MANUAL_MARKER = "([^"]+)";', manager)
    assert matched, "the dashboard's operator-unverified marker is missing"
    marker = matched.group(1)
    assert f'OPERATOR_UNVERIFIED_SOURCE_MARKER = "{marker}"' in server
    assert "isOperatorManualSource(" in manager
    assert "_reject_operator_unverified_sources(payload)" in server
    # The binding is the per-account claim that decides which policy governs;
    # it must refuse the same self-declared unverified source.
    assert "OPERATOR_UNVERIFIED_SOURCE_MARKER.lower() in source.lower()" in server
    assert '"code": "operator_unverified_binding_source"' in server


def test_mt5_unified_form_ordinary_type_and_plan_gate_are_honest():
    """MT5 entry unification step 1: one form, three account types.

    Monthly/Wednesday keep the server-derived server; ordinary
    chooses a known or free-text server that the backend verifies.
    A free/inactive plan is told to activate first, before the form,
    with the upgrade path -- not after a failed submit. Provider,
    program, policy and size stay server-derived for every type.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    shell = _strip_comments(
        _read(DASH / "components" / "AppShell.tsx"))
    server = _read(REPO / "operations" / "api.py")

    # The three account types in the one form.
    assert '["monthly", "wednesday", "ordinary"]' in page
    assert "حساب MT5 عادي" in page
    assert "account_type: accountType" in page
    # Ordinary server: known-servers list from the service layer,
    # free text allowed, verified server-side -- said in the form.
    assert "api.getMt5KnownServers()" in page
    assert 'list="mt5-known-servers"' in page
    assert "verified server-side before anything is stored" in page
    assert "async getMt5KnownServers(" in service
    assert '"/accounts/mt5/servers"' in service
    assert '@app.get("/accounts/mt5/servers")' in server
    assert '@app.post("/accounts/mt5/register")' in server
    # The plan gate: explicit, before the form, with upgrade.
    assert "يلزم خطة نشطة لربط حساب MT5 — الخطط قيد الإطلاق" in page
    assert "An active plan is required to link an MT5 account — plans are launch pending" in page
    assert "const planInactive =" in page
    assert "step === 1 && !planInactive" in page
    assert "onUpgrade" in page
    assert 'onUpgrade={() => setPage("services-launch")}' in shell
    # Monitoring-only result, consent separate, Host-only worker:
    # the form starts nothing and grants nothing.
    assert "monitoring only" in page
    assert "api.startAccountRuntime(" not in page


def test_mt5_side_paths_are_closed_and_unified_entry_is_sole():
    """Step 4: one registry, one path, one entry for MT5.

    The page offers no MT5 wizard/direct/bind side path (the details
    and scan steps are CEX-only, the wizard functions refuse MT5),
    the service layer carries no independent program-bind call, and
    the backend refuses each retired path with a named code.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    onboarding = _read(REPO / "accounts" / "onboarding.py")

    assert 'step === 1 && !planInactive && source === "cex"' in page
    assert "MT5 accounts link only through the unified entry above." in page
    assert "حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه." in page
    assert "bindChallengeProgram" not in page
    assert "bindChallengeProgram" not in service
    assert "/challenge/programs/bind" not in service
    # Competition Management governance binding remains.
    assert "bindAccountChallenge" in service
    assert "/challenge-binding" in service
    for code in ("mt5_direct_registration_closed",
                 "mt5_onboarding_device_operator_only",
                 "mt5_credentials_rotation_only",
                 "challenge_program_bind_closed"):
        assert code in server, f"backend closure {code} missing"
    assert "mt5_onboarding_approve_closed" in onboarding
    assert "mt5_direct_registration_closed" in onboarding


def test_mt5_link_sync_surface_is_declared_and_device_only():
    """Step 5: cloud links queue for device verification, honestly.

    The page badges pending/refused device verification from the
    server-attached sync row (never inferred), the register result
    says the cloud credential is erased on device confirmation, and
    the queue routes are device-authenticated bridge routes -- the
    browser service layer carries no link-sync call at all.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")

    assert "DEVICE VERIFICATION PENDING" in page
    assert "بانتظار تحقق الجهاز" in page
    assert "DEVICE VERIFICATION REFUSED" in page
    assert "رفض الجهاز التحقق" in page
    assert "row.link_sync?.status" in page
    assert "pending_device_verification" in page
    assert "تُمحى بيانات السحابة بعد تأكيد الجهاز" in page
    # Device-only bridge: no browser call into the queue.
    assert "/live-state/link-sync" not in service
    assert '@app.get("/live-state/link-sync/pending")' in server
    assert '@app.post("/live-state/link-sync/{request_id}/resolve")' in server


def test_operator_surface_reads_registered_routes_end_to_end():
    """Breadth + identity tabs read registered read-only routes."""
    service = _strip_comments(_read(DASH / "lib" / "api.ts"))
    server = _read(REPO / "operations" / "api.py")
    page = _strip_comments(_read(LEARN_PAGE))
    assert '"/ops/edge-breadth"' in service
    assert '"/ops/device-identity"' in service
    assert '@app.get("/ops/edge-breadth")' in server
    assert '@app.get("/ops/device-identity")' in server
    assert "async getEdgeBreadth(" in service
    assert "async getDeviceIdentity(" in service
    assert "api.getEdgeBreadth(" in page
    assert "api.getDeviceIdentity(" in page
    assert '{ id: "breadth", label: t.breadthTab }' in page
    assert '{ id: "identity", label: t.identityTab }' in page
    assert "postJson(" not in page


def test_operator_surface_derives_from_payload_alias_only():
    """Every figure dips the payload; aliases only, no logins."""
    body = _strip_comments(_read(LEARN_PAGE))
    for field in (".proposals", ".counts_by_status", ".next_gate",
                  ".owners", ".sync_requests", ".audit",
                  ".pending_count", ".alias", ".plan",
                  ".plan_status", ".account_cap", ".generation",
                  ".kind", ".outcome_code", ".attempts", ".event",
                  ".request_ref", ".cell_id", ".family", ".symbol",
                  ".timeframe", ".strategy_id", ".trades",
                  ".ev_r", ".pf", ".enabled", ".state",
                  ".authority", ".live_effect"):
        assert re.search(rf"{re.escape(field)}\b", body), (
            f"the operator surface stopped deriving: {field}")
    assert "cloud_identity_id" not in body
    assert "#c9a227" in body and "#0c2d4d" in body, (
        "the operator surface lost the navy/gold identity")


def test_operator_surface_is_bilingual_with_named_states():
    """EN + AR copy; disabled/empty/unreachable stay distinct."""
    body = _strip_comments(_read(LEARN_PAGE))
    en_at = body.find("  en: {")
    ar_at = body.find("  ar: {")
    ar_end = body.find("\n};", ar_at)
    en = body[en_at:ar_at]
    ar = body[ar_at:ar_end]
    keys = (
        "breadthTab", "breadthTitle", "breadthHint",
        "loadingBreadth", "emptyBreadthTitle", "emptyBreadthHint",
        "errorBreadthTitle", "errorBreadthHint",
        "disabledBreadthTitle", "disabledBreadthHint",
        "breadthProposeOnlyLabel", "breadthNextGateLabel",
        "breadthCellLabel",
        "identityTab", "identityTitle", "identityHint",
        "loadingIdentity", "emptyIdentityTitle",
        "emptyIdentityHint", "errorIdentityTitle",
        "errorIdentityHint", "disabledIdentityTitle",
        "disabledIdentityHint", "identityMonitoringLabel",
        "identityOwnersTitle", "identitySyncTitle",
        "identityAuditTitle", "identityPendingLabel",
        "identityCapLabel", "identityGenerationLabel",
    )
    missing = []
    for key in keys:
        if f"{key}:" not in en:
            missing.append(f"{key}: missing (EN)")
        if f"{key}:" not in ar:
            missing.append(f"{key}: missing (AR)")
        if f"t.{key}" not in body:
            missing.append(f"{key}: never referenced from the render")
    assert not missing, "; ".join(missing)
    for state in ("LoadingState", "EmptyState", "ErrorState"):
        assert state in body

def test_account_action_messages_are_scoped_to_one_account():
    """A verify/save/delete message renders only on its own card.

    Regression (2026-12-17): rowError/rowNote were single page-level
    strings rendered inside every account card, so verifying one
    account showed its message on all registered accounts. Messages
    are now keyed by account_id at write and at render.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert "useState<Record<string, string>>" in page
    assert "rowErrors[row.account_id]" in page
    assert "rowNotes[row.account_id]" in page
    # Every write names the account it belongs to.
    assert "setRowError(row.account_id," in page
    assert "setRowNote(row.account_id," in page
    # The unscoped page-level message state must not return.
    assert "useState<string | null>(null)" not in page.split(
        "const [busy")[1].split("const sourceLabel")[0]
    assert "{rowError &&" not in page
    assert "{rowNote &&" not in page



def test_site_rearrangement_six_sections_operator_hidden_in_development():
    """Approved prototype (2026-12-17): six sections, nothing scattered.

    The 23 destinations collapse into القيادة | حساباتي | التوصيات |
    الاستراتيجيات | المخاطر والحوكمة | الخدمات, each tab carries a
    unified status badge, in-development surfaces stay hidden behind
    operator mode, the chart with its analysis journey lives in
    القيادة, and account registration is حساباتي ← ربط حساب جديد.
    """
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    for label in ("القيادة", "حساباتي", "التوصيات", "الاستراتيجيات",
                  "المخاطر والحوكمة", "الخدمات"):
        assert label in shell, f"section {label} missing from the shell"
    assert "const SECTIONS" in shell
    assert "NAV_GROUPS" not in shell
    # In-development is operator-only, never a regular nav group.
    assert "IN_DEVELOPMENT_ITEMS" in shell
    assert "operatorMode &&" in shell
    assert "taig-operator-mode" in shell
    # Unified status badge on tabs and in the section strip.
    assert "StatusBadge" in shell and "PAGE_STATUS" in shell
    shared = _read(DASH / "components" / "ui" / "shared.tsx")
    for status in ("working", "monitoring_only", "propose_only",
                   "on_device", "in_development"):
        assert status in shared
    for label in ("يعمل", "مراقبة فقط", "اقتراح فقط", "على الجهاز",
                  "قيد التطوير"):
        assert label in shared
    assert "ExplainedEmptyState" in shared
    assert "28 ديسمبر" in shared  # explained empty names next measurement (renewed phase-0 2026-12-25; Dec 20 date had passed)
    # Chart + analysis journey inside القيادة, in its single chart
    # tab only -- never duplicated in the executive summary.
    assert 'items: ["dashboard", "chart"]' in shell
    assert "الملخّص التنفيذي" in shell
    assert "الشارت والتحليل ورحلة الإشارة" in shell
    dashboard = _strip_comments(_read(DASH / "components" / "Dashboard.tsx"))
    assert "ChartPage" not in dashboard
    assert "AnalysisJourney" not in dashboard
    assert shell.count("<ChartPage") == 1
    assert shell.count("<AnalysisJourney") == 1
    journey = _read(DASH / "components" / "AnalysisJourney.tsx")
    for stage in ("إشارة", "بوابات", "توصية", "تنفيذ", "إدارة",
                  "خروج", "تسوية", "تعلّم"):
        assert stage in journey
    # Registration lives in حساباتي ← ربط حساب جديد.
    accounts = _read(DASH / "components" / "pages" / "AccountsPage.tsx")
    assert "حساباتي" in accounts
    assert "ربط حساب جديد" in accounts
    assert "حساباتي ← ربط حساب جديد" in shell


def test_accounts_page_rearrangement_compact_list_wizard_six_tabs():
    """Approved accounts prototype: compact list first, linking wizard
    an independent view, one account page with six tabs over the
    existing panels, competitions behind operator mode -- and no
    linking/verification/consent logic change (same handlers)."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    # Compact list first; wizard only in its own view.
    assert 'useState<\n    "list" | "wizard" | "account"\n  >("list")' in page \
        or '"list" | "wizard" | "account"' in page
    assert 'accountsView === "list"' in page
    assert 'accountsView === "wizard"' in page
    assert 'setAccountsView("wizard")' in page
    # Six account tabs, Arabic labels.
    for label in ("نظرة عامة", "التوصيات والصفقات", "الاستراتيجية والمكتب",
                  "المخاطر والتفويض", "التعلم", "الإعدادات"):
        assert label in page, f"account tab {label} missing"
    assert "ACCOUNT_TABS" in page and "applyAccountTab" in page
    # Detail view filters the registry to the selected account only.
    assert "row.account_id === selectedAccountId" in page
    # Competitions timeline/management are operator-only.
    assert 'operatorMode && accountsView === "list"' in page
    assert "taig-operator-mode" in page
    # Logic untouched: same handlers, no runtime start from the page.
    for handler in ("saveCredentials", "removeAccount", "reverifyAccount"):
        assert handler in page
    assert "api.startAccountRuntime(" not in page


def test_execution_paper_inside_account_page_per_trade_table():
    """Site completion (2026-12-17): execution + paper merged into the
    account page, separate nav tabs removed, per-trade table names
    executor / strategy / management for this account only."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert 'items: ["accounts"]' in shell
    assert 'page === "execution"' not in shell
    assert 'page === "paper"' not in shell
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    assert "AccountExecutionTable" in page
    assert "api.getDeviceRoundTrips(accountId, 50)" in page
    for label in ("المنفذ", "الاستراتيجية", "الإدارة",
                  "جدول تنفيذ كل صفقة"):
        assert label in page, f"per-trade table label {label} missing"
    assert "<ExecutionCenterPage lang={lang} embedded" in page
    assert "accountLogin={selectedRow.venue_login}" in page
    assert "<PaperWorkflowPage lang={lang} embedded" in page
    assert 'accountTab === "desk"' in page
    # Backend attribution: strategy trip = system/governed, else named
    # manual_or_unattributed -- never silently claimed as system.
    server = _read(REPO / "operations" / "api.py")
    assert '"executor": ("system_engine"' in server
    assert '"management": ("governed_desk"' in server
    assert "manual_or_unattributed" in server


def test_strategies_one_stage_pipeline_real_counts_named_unavailable():
    """Site completion (2026-12-17): الاستراتيجيات as one stage pipeline
    فرضية ← توليد ← محاكاة ← تصريح ← ورق ← تعلّم, landing tab of the
    section, counts from real sources, unavailable named -- and no
    promotion/clearance logic change (read-only, propose-only)."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert 'items: ["strategies-pipeline", "strategy-lab"' in shell
    assert '"strategies-pipeline": "propose_only"' in shell
    assert "خط المراحل" in shell and "Stage Pipeline" in shell
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "StrategiesPipelinePage.tsx"))
    # Six stages in order, Arabic + English.
    for label in ("فرضية", "توليد", "محاكاة", "تصريح", "ورق", "تعلّم",
                  "Hypothesis", "Generation", "Simulation", "Clearance",
                  "Paper", "Learning"):
        assert label in page, f"pipeline stage {label} missing"
    # Real count sources, existing loaders only.
    for loader in ("api.getLabSummary()", "api.getResearchQueueSummary()",
                   "api.getEdgeBreadth()", "api.getLearningStats()"):
        assert loader in page, f"count source {loader} missing"
    # Registry stage counts derive from the mirror payload.
    assert "labPayload?.registry.stages" in page
    assert 'stageCount("research")' in page
    assert 'stageCount("candidate")' in page
    assert 'stageCount("validated")' in page
    assert 'stageCount("paper")' in page
    assert 'stageCount("production")' in page
    # Unavailable is named with its source, never a silent zero.
    assert "غير متاح" in page and "Unavailable" in page
    assert "/mirror/lab-summary" in page
    assert "count === null" in page
    # Gates + governance boundary stated; no write path from the page.
    assert "التعلّم يقترح والحوكمة" in page
    assert "postJson" not in page
    assert "api.promote(" not in page and "api.quarantine(" not in page
    # Known strategies derive from the paper payload, not literals.
    assert "labPayload.paper.map" in page
    assert "لا إنتاج بعد" in page


def test_risk_governance_health_ops_one_unified_surface():
    """Site completion (2026-12-17): المخاطر والحوكمة as one surface --
    حدود الحساب | الفيتو | الحوكمة والقرارات | قياس التنفيذ |
    صحة الجهاز والخدمات --
    landing tab of the section, every indicator once from its named
    real source, unavailable named, per account never combined, and
    no governance/logic change (read-only; existing surfaces stay
    behind it unchanged)."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert 'items: ["risk-governance", "governance-approval", "risk", "governance", "system", "ops"]' in shell
    assert '"risk-governance": "monitoring_only"' in shell
    assert "المخاطر والحوكمة الموحدة" in shell
    assert "Unified Risk & Governance" in shell
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "RiskGovernancePage.tsx"))
    # Five tabs in order, Arabic + English.
    for label in ("حدود الحساب", "الفيتو", "الحوكمة والقرارات",
                  "قياس التنفيذ", "صحة الجهاز والخدمات",
                  "Account Limits", "Veto",
                  "Governance & Decisions", "Execution Telemetry",
                  "Device & Service Health"):
        assert label in page, f"unified tab {label} missing"
    # Real sources, existing loaders only.
    for loader in ("api.getAccounts()", "api.getAccountRiskPolicy(",
                   "api.getRiskLimits()", "api.getRiskState()",
                   "api.getVetoes()", "api.getChallengeStatus()",
                   "api.getAllocationBoard()", "api.getChangeRequests()",
                   "api.getAudit()", "api.getAgenticShadow()",
                   "api.getSystemHealth()", "api.getLaunchReadiness()",
                   "api.getOpsEvents(0)", "api.getAutonomousOpsStatus()",
                   "api.getExecutionTelemetry()"):
        assert loader in page, f"indicator source {loader} missing"
    # Unavailable is named with its source, never a silent zero; the
    # per-account consumption gap and scheduled-task gap are named.
    assert "غير متاح" in page and "Unavailable" in page
    assert "consumptionUnavailable" in page
    assert "scheduledUnavailable" in page
    assert "never combined" in page or "لا جمع بين الحسابات" in page
    # Governance boundary stated; no write path from the page.
    assert "التعلّم يقترح والحوكمة" in page
    assert "postJson" not in page
    assert "api.approveChangeRequest(" not in page
    assert "api.denyChangeRequest(" not in page
    assert "api.updateAccountRiskPolicy(" not in page
    assert "api.startAccountRuntime(" not in page


def test_services_launch_pending_honest_surface():
    """Site completion (2026-12-18): الخدمات as honest قيد الإطلاق --
    four declared plans with server-mirrored entitlements, prices
    unannounced, no payment/activation/return promise, real current
    plan/entitlements/catalog sources, launch gates named, and
    incomplete commercial surfaces operator-hidden."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert 'items: ["services-launch", "subscriber", "services"]' in shell
    assert '"services-launch": "launch_pending"' in shell
    assert 'subscriber: "monitoring_only"' in shell
    assert 'services: "monitoring_only"' in shell
    assert 'offers: "in_development"' in shell
    assert 'referrals: "in_development"' in shell
    assert 'IN_DEVELOPMENT_ITEMS = ["offers", "referrals", "rea", "economy", "developer"]' in shell
    assert "الخدمات — قيد الإطلاق" in shell
    assert "Services — Launch Pending" in shell

    shared = _strip_comments(_read(DASH / "components" / "ui" / "shared.tsx"))
    assert '"launch_pending"' in shared
    assert 'ar: "قيد الإطلاق"' in shared
    assert "#c9a227" in shared

    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ServicesLaunchPage.tsx"))
    for plan in ('id: "free"', 'id: "starter"', 'id: "pro"',
                 'id: "institutional"'):
        assert plan in page, f"declared plan missing: {plan}"
    for entitlement in ("read_only", "can_trade", "can_copy",
                        "multi_account", "can_manage_risk", "api_access",
                        "challenge_management"):
        assert entitlement in page, f"entitlement missing: {entitlement}"
    for loader in ("api.getSubscriberPlan()", "api.getEntitlementsStatus()",
                   "api.getProducts()"):
        assert loader in page, f"real source loader missing: {loader}"
    for source in ("/users/current/plan", "/entitlements/status",
                   "/payments/products"):
        assert source in page, f"named source missing: {source}"
    for phrase in ("قيد الإطلاق", "السعر غير معلن", "غير متاحة للشراء بعد",
                   "لا دفع ولا تفعيل", "لا وعد بعائد",
                   "بوابات الإطلاق التجاري", "ما يعمل الآن داخلياً للقياس",
                   "خدمات غير مكتملة", "وضع المشغّل فقط",
                   "Launch pending", "Price unannounced",
                   "Not available for purchase yet", "no return promise"):
        assert phrase in page, f"honest launch copy missing: {phrase}"
    # No commercial write path and no price literals on the surface.
    assert "postJson" not in page
    assert "priceMonthly" not in page
    assert "price_usd" not in page
    for banned in ("$49", "$129", "$399", "$9.99", "Go Pro", "Upgrade plan"):
        assert banned not in page, f"commercial claim on launch surface: {banned}"

    landing = _strip_comments(_read(LANDING))
    for phrase in ("قيد الإطلاق", "تعرّف على المنصة", "أعضاء المنصة",
                   'price: "مجانية"', "يُعلن السعر عند الإطلاق",
                   "تُتاح عند الإطلاق", "Discover the platform",
                   "Platform members", 'price: "Free"',
                   "Price announced at launch", "Opens at launch",
                   "not available for purchase yet", "no return promise"):
        assert phrase in landing, f"landing launch copy missing: {phrase}"
    # Ban the sales-button CTA only; governance "promotion" copy is legitimate.
    for banned in ("$129/mo", "$399/mo", "Go Pro", 'cta: "ترقية"',
                   "ابدأ الآن", "المشتركون يرون", "السعر غير معلن",
                   "Start now", "Subscribers see", "Price unannounced"):
        assert banned not in landing, f"landing still sells a plan: {banned}"

    for rel in ("SubscriberPage.tsx", "ServicesCenterPage.tsx"):
        body = _strip_comments(_read(DASH / "components" / "pages" / rel))
        assert "priceMonthly" not in body, (
            f"{rel} still displays an unannounced plan price")


def test_command_chart_dedup_summary_words_only_one_chart_tab():
    """Site completion (2026-12-18): القيادة is two tabs -- the
    executive summary by default (words only, no chart, no indicator
    values, no levels) and the single chart/analysis/journey tab --
    linked both ways, real source named or unavailable named."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    dashboard = _strip_comments(_read(DASH / "components" / "Dashboard.tsx"))
    # Default landing is the executive summary.
    assert 'useState<Page>("dashboard")' in shell
    assert "Executive Summary" in shell and "الملخّص التنفيذي" in shell
    assert "Chart, Analysis & Journey" in shell
    assert "الشارت والتحليل ورحلة الإشارة" in shell
    # Summary carries no chart/journey/indicator surface.
    for banned in ("ChartPage", "AnalysisJourney", "technical_indicators",
                   "support_zones", "resistance_zones"):
        assert banned not in dashboard, f"summary still carries {banned}"
    # Words-only summary from the real regime source, absence named.
    assert "خلاصة الشارت بالكلمات" in dashboard
    assert "/regime/state" in dashboard
    assert "غير متاحة" in dashboard and "unavailable" in dashboard
    assert "reg.trend" in dashboard and "reg.volatility" in dashboard
    # Links both ways between the two tabs.
    assert "افتح الشارت والتحليل والرحلة" in dashboard
    assert 'onOpenChart={() => setPage("chart")}' in shell
    assert "عودة إلى الملخّص التنفيذي" in shell
    assert 'onClick={() => setPage("dashboard")}' in shell
    # Exactly one full chart + journey rendering in the shell.
    assert shell.count("<ChartPage") == 1
    assert shell.count("<AnalysisJourney") == 1


def test_governance_approval_board_decision_register_only():
    """Governance approval board (2026-12-18): queue/evidence/gate/
    risk from the real board route, approve disabled until the
    simulation gate passes, written reason required, audit
    register -- and a recorded approval promotes nothing, opens
    no clearance, grants no consent, executes nothing."""
    shell = _strip_comments(_read(DASH / "components" / "AppShell.tsx"))
    assert 'items: ["risk-governance", "governance-approval", "risk", "governance", "system", "ops"]' in shell
    assert '"governance-approval": "propose_only"' in shell
    assert "لوحة موافقة الحوكمة" in shell
    assert "Governance Approval Board" in shell
    assert 'page === "governance-approval"' in shell

    api = _strip_comments(_read(DASH / "lib" / "api.ts"))
    assert '"/ops/governance/board"' in api
    assert '"/ops/governance/decisions"' in api
    assert "getGovernanceBoard" in api
    assert "recordGovernanceDecision" in api

    page = _strip_comments(
        _read(DASH / "components" / "pages"
              / "GovernanceApprovalPage.tsx"))
    assert "api.getGovernanceBoard()" in page
    assert "api.recordGovernanceDecision" in page
    for phrase in ("لوحة موافقة الحوكمة", "قائمة الموافقة",
                   "سجل التدقيق", "بوابة محاكاة البث الحي",
                   "الاعتماد معطّل حتى تجتاز بوابة المحاكاة",
                   "سبب مكتوب إلزامي",
                   "لا يرقّي ولا يفتح تصريحاً ولا يمنح موافقة حية",
                   "Governance Approval Board", "Approval queue",
                   "Audit register",
                   "Approval is disabled until the simulation gate",
                   "promotes nothing, opens no clearance"):
        assert phrase in page, f"board copy missing: {phrase}"
    # Approve button is gate-disabled in the render, not just copy.
    assert "selected.gate.approve_enabled" in page
    assert "disabled={" in page
    # No fabricated queue rows and no live-action affordance.
    for banned in ("GOV-2026", "illustrative", "توضيحي",
                   "activate", "تفعيل الزر"):
        assert banned not in page, f"board fabrication: {banned}"


def test_execution_telemetry_store_surface_flag_off_alias_only():
    """Execution telemetry store/surface (2026-12-18): sanitized
    records only, per-account alias, flag-off named, read-only
    operator tab, no combined totals and no writer activation."""
    api = _strip_comments(_read(DASH / "lib" / "api.ts"))
    assert '"/ops/execution-telemetry"' in api
    assert "getExecutionTelemetry" in api
    assert "ExecutionTelemetrySurface" in api

    page = _strip_comments(
        _read(DASH / "components" / "pages"
              / "RiskGovernancePage.tsx"))
    assert "api.getExecutionTelemetry()" in page
    for phrase in ("قياس التنفيذ",
                   "قياس تنفيذ Spread وSlippage وFill",
                   "قياس فقط لكل حساب باسمه المستعار",
                   "لا جمع بين الحسابات",
                   "قياس التنفيذ مغلق بالعلم",
                   "لا قياسات تنفيذ مسجلة بعد",
                   "Execution Telemetry",
                   "Spread, Slippage & Fill Telemetry",
                   "Measurement only, per account alias",
                   "never combined across accounts",
                   "Execution telemetry is flag-off",
                   "No execution measurements recorded yet"):
        assert phrase in page, f"telemetry copy missing: {phrase}"
    assert "account.account_alias" in page
    assert "account.window_attempts" in page
    assert "telemetryLive.enabled" in page
    assert "postJson" not in page

    server = _strip_comments(_read(REPO / "operations" / "api.py"))
    assert '@app.get("/ops/execution-telemetry")' in server
    assert '@app.post("/ops/execution-telemetry")' not in server
    assert "execution_telemetry_snapshot(None" in server

    store = _strip_comments(
        _read(REPO / "operations"
              / "execution_telemetry_store.py"))
    assert "telemetry_record_conflict_never_overwritten" in store
    assert "telemetry_export_unknown_field" in store
    assert "execution_telemetry_disabled" in store
    for forbidden in ("account_id", "login", "server",
                      "venue_order_ref"):
        assert forbidden not in store.split(
            "_ALLOWED_FIELDS", 1)[1].split("})", 1)[0]


def test_chart_levels_are_labelled_inferred_from_candles():
    """Chart honesty (2026-12-19): entry zones / "liquidity" / POI /
    premium-discount are heuristics derived from the displayed candles
    alone -- no order book, depth, volume or stop data. The surface must
    say so in both languages and must not present them as observed
    liquidity, nor the same-timeframe POI as a higher-timeframe fact."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    for phrase in ("Levels inferred from candles",
                   "مستويات مستنتجة من الشموع",
                   "Inferred from these candles — not observed orders, "
                   "order-book depth, or stop data.",
                   "مستنتجة من هذه الشموع — ليست أوامر مرصودة ولا عمق "
                   "دفتر أوامر ولا بيانات وقف.",
                   "Above price (inferred)", "Below price (inferred)",
                   "فوق السعر (مستنتج)", "تحت السعر (مستنتج)",
                   "SMC/ICT point of interest (inferred)",
                   "نقطة اهتمام SMC/ICT مستنتجة",
                   "each landmark labelled by its source timeframe",
                   "كل معلم موسوم بفريمه المصدر",
                   "Range position (premium/discount)",
                   "موقع النطاق (بريميوم/خصم)",
                   "level sweep (inferred)", "كشط مستوى مستنتج",
                   "t.inferredNote"):
        assert phrase in page, f"inferred-level copy missing: {phrase}"
    for banned in ("Liquidity pools", "مجمعات السيولة",
                   "سيولة شرائية", "سيولة بيعية",
                   "buy liq", "sell liq",
                   "HTF point of interest", "نقطة الاهتمام عالية الإطار",
                   "كشط سيولة"):
        assert banned not in page, f"chart still claims observed liquidity: {banned}"

    reader = _read(REPO / "intelligence" / "market_reader.py")
    for phrase in ("Inferred level", "مستوى مستنتج",
                   "inferred from candles; not observed orders",
                   "مستنتج من الشموع؛ ليست أوامر مرصودة",
                   "Inferred point of interest (same timeframe)",
                   "نقطة اهتمام مستنتجة (نفس الإطار)",
                   "high in its recent range", "مرتفع داخل نطاقه الحديث",
                   "middle of its recent range", "منتصف نطاقه الحديث"):
        assert phrase in reader, f"story copy missing: {phrase}"
    for banned in ("Buy-side liquidity", "Sell-side liquidity",
                   "سيولة شرائية على", "سيولة بيعية على",
                   "HTF point of interest", "نقطة اهتمام عالية الإطار",
                   "near fair value", "قرب القيمة العادلة", "sweep magnet"):
        assert banned not in reader, f"story still claims observed liquidity: {banned}"

    timeline = _read(REPO / "intelligence" / "market_timeline.py")
    for phrase in ("Inferred level above swept", "Inferred level below swept",
                   "كُشط المستوى المستنتج فوق", "كُشط المستوى المستنتج تحت"):
        assert phrase in timeline, f"timeline copy missing: {phrase}"
    for banned in ("liquidity swept", "كشط سيولة"):
        assert banned not in timeline, f"timeline still claims liquidity: {banned}"


def test_chart_patterns_and_mt5_primary_source_are_honest():
    """Chart sync (2026-12-19): MT5 venue bars are the primary chart
    source with TwelveData as the named fallback, and geometric /
    harmonic / head-and-shoulders overlays plus the last-candle badge
    are labelled inferred hypotheses in both languages."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    for phrase in ("Patterns inferred from candles",
                   "تشكيلات مستنتجة من الشموع",
                   "hypotheses, not confirmed orders",
                   "فرضيات، لا أوامر مؤكدة",
                   "Last candle pattern (inferred)",
                   "نمط الشمعة الأخيرة (مستنتج)",
                   "MT5 venue", "منصة MT5",
                   "TwelveData fallback", "احتياطي TwelveData",
                   "خفاش (هارمونيك)", "رأس وكتفين",
                   "قيد التشكل", "patterns?.patterns",
                   "Higher-timeframe pattern zones",
                   "مناطق نماذج الفريم الأعلى",
                   "projected onto this smaller timeframe",
                   "مسقطة على هذا الفريم الأصغر",
                   "visible_start_time", "#c9a227"):
        assert phrase in page, f"pattern/source copy missing: {phrase}"

    api = _read(REPO / "operations" / "api.py")
    for phrase in ("_chart_candles", "mt5_venue", "fallback_reason",
                   "build_mtf_chart_patterns", "higher_timeframe",
                   "_chart_live_price"):
        assert phrase in api, f"chart source wiring missing: {phrase}"


def test_bybit_operator_cards_stack_fields_for_mobile_rtl():
    """Mobile RTL (2026-12-19): the Bybit Testnet key/secret fields and
    the live one-time token field must stack full-width; a horizontal
    row of fixed-min-width fields overflowed a phone viewport and
    pushed the inputs off-screen so the token could not be entered."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "AccountsPage.tsx"))
    for phrase in ("bybitCardStyle", "bybitStackStyle",
                   'flexDirection: "column"',
                   "<Field fullWidth", 'dir="ltr"',
                   "One-time Bybit access token"):
        assert phrase in page, f"stacked Bybit field wiring missing: {phrase}"
    assert 'flex: "1 1 260px"' not in page, (
        "token input must not return to a fixed-basis flex row")


def test_unified_okx_10usdt_model_card_is_plan_scoped_and_shadow():
    """Unified OKX 10-USDT model (2026-12-20, corrected): one model in
    the site for all OKX users with access by each user's plan
    entitlements -- not all plans equal -- each user on their own
    personal OKX account only, demo paper/shadow, learning
    propose-only, no shared-data licence gate."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "StrategiesPipelinePage.tsx"))
    for phrase in ("نموذج OKX الموحد — 10 USDT",
                   "Unified OKX model — 10 USDT",
                   "لكل مستخدمي OKX حسب خطة كل مستخدم",
                   "For every OKX user according to their plan",
                   "ورقي/ظلي على حسابك التجريبي — لا أوامر",
                   "Paper/shadow on your demo account — no orders",
                   "كل مستخدم على حساب OKX الشخصي الخاص به فقط",
                   "Each user operates only their own personal OKX account",
                   "دون بوابة ترخيص بيانات مشتركة",
                   "no shared-data licence gate",
                   "التعلم اقتراحي فقط",
                   "Learning propose-only",
                   "مقفل بخطتك", "Locked by your plan",
                   "caller_access.plan",
                   "api.getOkx10UsdtModel()"):
        assert phrase in page, f"unified OKX model copy missing: {phrase}"
    api_ts = _read(DASH / "lib" / "api.ts")
    assert "licence gate closed" not in page
    assert '"/models/okx-10usdt"' in api_ts
    api_py = _read(REPO / "operations" / "api.py")
    assert '@app.get("/models/okx-10usdt")' in api_py
    assert "effective_entitlements" in api_py


def test_chart_clean_default_caps_drawn_patterns_and_layers():
    """Clean chart hierarchy (2026-12-20): at most 2 drawn patterns (one
    higher-timeframe context zone plus one smaller-timeframe focus --
    current pattern or harmonic, never both), harmonic/broken patterns
    and point labels hidden by default, the focus pattern's own zone
    hidden while a context zone is drawn, nearest support and
    resistance only as short dotted lines, last 120 candles, and
    independent layer toggles. Inference payload itself is unchanged."""
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    for phrase in ("CHART_VISIBLE_CANDLES = 120",
                   "MAX_DRAWN_PATTERNS = 2",
                   "DEFAULT_CHART_LAYERS",
                   "harmonic: false",
                   "labels: false", "poi: true", "broken: false",
                   "const focus = current.length ? current : harmonic",
                   "hasProjectedZone",
                   "selectDrawnPatterns", "drawn_liquidity", "drawn_poi",
                   "candles.slice(-CHART_VISIBLE_CANDLES)",
                   "patterns={drawnPatterns}",
                   "showLabels={layers.labels}",
                   "aria-pressed={layers[key]}",
                   "Hierarchy: one context zone (parent pattern or SMC/ICT POI)",
                   "التسلسل: منطقة سياق واحدة (نموذج الفريم الأعلى أو منطقة SMC/ICT)",
                   "طبقات الشارت", "النماذج المكسورة"):
        assert phrase in page, f"clean chart default missing: {phrase}"
    # Higher-timeframe patterns draw as zone only, never their lines.
    assert "projected ? [] : pattern.lines" in page
    # No duplicate liquidity price lines on top of support/resistance.
    assert "buyLiq" not in page and "sellLiq" not in page


def test_chart_smc_liquidity_hierarchy_across_timeframes():
    """Liquidity + SMC/ICT landmarks (2026-12-20): the parent
    timeframe sets context and the selected timeframe is the focus;
    interaction (trend alignment, POI nesting, liquidity confluence)
    is classified server-side from the same parent candles the
    patterns use -- one fetch -- and drawing is budgeted to one
    liquidity line per side plus one POI zone, every landmark
    labelled by its source timeframe and inferred, live_effect none.
    """
    page = _strip_comments(
        _read(DASH / "components" / "pages" / "ChartPage.tsx"))
    for phrase in ("Liquidity + SMC/ICT hierarchy",
                   "تسلسل السيولة ومعالم SMC/ICT",
                   "smc_hierarchy?.drawn_liquidity",
                   "smc_hierarchy?.drawn_poi",
                   "source_timeframes",
                   "trend_alignment", "poi_relation",
                   "liquidity_confluence",
                   "nestedPoi", "confluent",
                   "hidden_liquidity_count"):
        assert phrase in page, f"SMC hierarchy wiring missing: {phrase}"
    # Support/resistance are not redrawn on top of the liquidity pools
    # derived from the same clustered swings.
    assert "nearestLevel" not in page
    assert "ctx.buy_side_liquidity.map" not in page

    reader = _read(REPO / "intelligence" / "market_reader.py")
    for phrase in ("_smc_hierarchy", "drawn_liquidity", "drawn_poi",
                   "trend_alignment", "poi_relation",
                   "liquidity_confluence", "no_higher_timeframe"):
        assert phrase in reader, f"hierarchy read missing: {phrase}"

    api = _read(REPO / "operations" / "api.py")
    assert "higher_candles=list(higher_candles)" in api
    assert api.count("_chart_candles(symbol, parent, 300)") == 1
