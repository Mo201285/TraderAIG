from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DASH = REPO / "TAIG Dash" / "src"


def _read(relative: str) -> str:
    return (DASH / relative).read_text(encoding="utf-8")


def test_okx_research_surface_uses_registered_api_routes():
    api = (REPO / "operations" / "api.py").read_text(encoding="utf-8")
    service = _read("lib/api.ts")
    page = _read("components/pages/StrategyBuilderPage.tsx")
    lab = _read("components/pages/StrategyLabPage.tsx")
    panel = _read("components/pages/OKXEquityResearchPanel.tsx")

    assert '@app.get("/research/equities/okx/instruments")' in api
    assert '@app.get("/research/equities/okx/candles")' in api
    assert '@app.get("/research/equities/okx/daily-validation")' in api
    assert '@app.post("/research/equities/okx/daily-capture")' in api
    assert '"/research/equities/okx/instruments"' in service
    assert "`/research/equities/okx/candles?" in service
    assert "`/research/equities/okx/daily-validation?" in service
    assert "`/research/equities/okx/daily-capture?" in service
    assert "getOkxEquityInstruments" in panel
    assert "getOkxEquityDailyValidation" in panel
    assert "captureOkxEquityDaily" in panel
    assert 'from "./OKXEquityResearchPanel"' in page
    assert '<OKXEquityResearchPanel lang={lang} />' in page
    assert 'from "./OKXEquityResearchPanel"' in lab
    assert '<OKXEquityResearchPanel lang={lang} />' in lab
    assert "fetch(" not in panel


def test_okx_research_surface_is_bilingual_and_discloses_limits():
    panel = _read("components/pages/OKXEquityResearchPanel.tsx")
    page = _read("components/pages/StrategyBuilderPage.tsx")
    lab = _read("components/pages/StrategyLabPage.tsx")

    assert 'en: {' in panel
    assert 'ar: {' in panel
    assert "Explicit capture stores validated D1 data in the Evidence Plane" in panel
    assert "الحفظ الصريح يسجل بيانات D1 المتحققة في Evidence Plane" in panel
    assert 'marketDataTab: "OKX data"' in page
    assert 'marketDataTab: "بيانات OKX"' in page
    assert 'marketDataTab: "OKX data"' in lab
    assert 'marketDataTab: "بيانات OKX"' in lab
