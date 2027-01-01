"""Site phases 3-5 — reports, chart honesty, launch readiness.

Mohamed approval 2027-01-01: design/build + privacy tests only. No
publish, prices, trading, clearance or consent.

Phase 3: one publishing path for daily/weekly reports, recommendations
and conferences with public/registered/operator layers and visible
stale/corrected state. Phase 4: chart honesty — source and age per
layer, candle freshness, inferred layers labelled hypotheses, no new
layer before measured need. Phase 5: entitlements/launch readiness
with no prices, no activation button and an honest status page
(production zero, empty loops, BF1 shadow, no promise).

Privacy contract: payloads are closed-schema. Forbidden keys (owner,
account, login, secret, token, email, price, order, clearance-grant)
anywhere in a payload fail it closed. Missing data is ``None``
(غير متاح), never zero. Operator-layer items never reach public or
registered audiences; registered items never reach public.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

VISIBILITIES = ("public", "registered", "operator")
REPORT_KINDS = ("daily", "weekly", "recommendation", "conference")
REPORT_STATUSES = ("current", "stale", "corrected")

# Keys that must never appear in a phases 3-5 payload, at any depth.
FORBIDDEN_KEYS = frozenset({
    "owner", "owner_id", "owner_sub", "account", "account_ref",
    "account_id", "login", "login_masked", "secret", "token",
    "password", "email", "price", "prices", "order", "orders",
    "position", "positions", "balance", "equity", "pnl",
})

_AUDIENCE_LAYERS = {
    "public": frozenset({"public"}),
    "registered": frozenset({"public", "registered"}),
    "operator": frozenset({"public", "registered", "operator"}),
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def validate_payload(payload) -> str | None:
    """Return the first forbidden key found at any depth, else None."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                return str(key)
            bad = validate_payload(value)
            if bad:
                return bad
    elif isinstance(payload, (list, tuple)):
        for value in payload:
            bad = validate_payload(value)
            if bad:
                return bad
    return None


# ---------------------------------------------------------------------------
# Phase 3 — reports publishing path
# ---------------------------------------------------------------------------

@dataclass
class ReportItem:
    report_id: str
    kind: str                      # daily | weekly | recommendation | conference
    title_ar: str
    visibility: str = "public"     # public | registered | operator
    status: str = "current"        # current | stale | corrected
    source: str = "unavailable"
    as_of: str | None = None       # None = غير متاح, never fabricated
    stale_after_seconds: int | None = None
    correction_of: str | None = None   # report_id this item corrects
    summary_ar: str | None = None

    def public_view(self) -> dict:
        return {
            "report_id": self.report_id,
            "kind": self.kind,
            "title_ar": self.title_ar,
            "visibility": self.visibility,
            "status": self.status,
            "source": self.source,
            "as_of": self.as_of,
            "stale_after_seconds": self.stale_after_seconds,
            "correction_of": self.correction_of,
            "summary_ar": self.summary_ar,
        }


class ReportRegistry:
    """One registry, one path. Empty until a publisher registers items;
    an empty registry reports unavailable, never invented reports."""

    def __init__(self, items: list[ReportItem] | None = None) -> None:
        self._items: list[ReportItem] = []
        for item in items or []:
            self.register(item)

    def register(self, item: ReportItem) -> tuple[int, dict]:
        if item.kind not in REPORT_KINDS \
                or item.visibility not in VISIBILITIES \
                or item.status not in REPORT_STATUSES \
                or not str(item.report_id).strip() \
                or not str(item.title_ar).strip():
            return 422, {"detail": "invalid_report"}
        if item.status == "corrected" and not item.correction_of:
            # A correction must name what it corrects; silent edits are
            # exactly what phase 3 exists to prevent.
            return 422, {"detail": "correction_must_name_original"}
        bad = validate_payload(item.public_view())
        if bad:
            return 422, {"detail": f"payload_forbidden_key:{bad}"}
        self._items.append(item)
        return 201, {"report": item.public_view()}

    def list_for(self, audience: str) -> tuple[int, dict]:
        layers = _AUDIENCE_LAYERS.get(audience)
        if layers is None:
            return 404, {"detail": "not_found"}
        visible = [i.public_view() for i in self._items
                   if i.visibility in layers]
        payload = {
            "audience": audience,
            "reports": visible,
            "count": len(visible),
            "freshness": "fresh" if visible else "unavailable",
            "unavailable_reason": None if visible else "no_published_reports",
            "as_of": _now(),
            "source": "site_phases345_report_registry",
        }
        bad = validate_payload(payload)
        if bad:  # fail closed, never serve a leaking payload
            return 200, {"audience": audience, "reports": [], "count": 0,
                         "freshness": "unavailable",
                         "unavailable_reason": f"payload_forbidden_key:{bad}",
                         "as_of": _now(),
                         "source": "site_phases345_report_registry"}
        return 200, payload


# ---------------------------------------------------------------------------
# Phase 4 — chart honesty
# ---------------------------------------------------------------------------

@dataclass
class ChartLayer:
    layer_id: str
    label_ar: str
    source: str = "unavailable"
    as_of: str | None = None
    stale_after_seconds: int | None = None
    inferred: bool = True          # overlays are hypotheses, never truth
    measured_need: bool = False    # no new layer before measured need

    def public_view(self, *, now: datetime | None = None) -> dict:
        age = None
        freshness = "unavailable"
        if self.as_of:
            try:
                stamp = datetime.fromisoformat(self.as_of)
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=UTC)
                age = max(0.0, ((now or datetime.now(UTC)) - stamp)
                          .total_seconds())
                if self.stale_after_seconds is None:
                    freshness = "stale"
                elif age <= self.stale_after_seconds:
                    freshness = "fresh"
                else:
                    freshness = "stale"
            except ValueError:
                age = None
                freshness = "unavailable"
        return {
            "layer_id": self.layer_id,
            "label_ar": self.label_ar,
            "source": self.source,
            "as_of": self.as_of,
            "age_seconds": age,            # None = غير متاح, never zero
            "stale_after_seconds": self.stale_after_seconds,
            "freshness": freshness,
            "inferred": self.inferred,
            "truth_claim": False,          # a layer is never chart truth
            "measured_need": self.measured_need,
            "enabled": bool(self.measured_need and freshness == "fresh"),
        }


def chart_honesty_payload(layers: list[ChartLayer] | None = None,
                          *, now: datetime | None = None) -> dict:
    views = [layer.public_view(now=now) for layer in layers or []]
    payload = {
        "layers": views,
        "count": len(views),
        "freshness": ("fresh" if views and all(
            v["freshness"] == "fresh" for v in views)
            else "unavailable" if not views else "stale"),
        "unavailable_reason": None if views else "no_chart_layers_published",
        "clean_by_default": True,
        "as_of": _now(),
        "source": "site_phases345_chart_honesty",
    }
    bad = validate_payload(payload)
    if bad:
        payload.update({"layers": [], "count": 0,
                        "freshness": "unavailable",
                        "unavailable_reason": f"payload_forbidden_key:{bad}"})
    return payload


# ---------------------------------------------------------------------------
# Phase 5 — entitlements / launch readiness (honest status, no prices)
# ---------------------------------------------------------------------------

def launch_status_payload() -> dict:
    """Honest launch status. Constants, not marketing: production is
    zero, loops are empty, BF1 is shadow, and there is no price, no
    activation path, no clearance and no consent on this surface."""
    payload = {
        "status_ar": "قيد الإطلاق",
        "production_strategies": 0,
        "survivors": 0,
        "holdout_opened": False,
        "generation_slots_empty": True,
        "bf1": "shadow_only",
        "entitlements_enabled": False,
        "activation_available": False,
        "clearance": [],
        "live_consent": "not_granted",
        "promise": None,
        "as_of": _now(),
        "source": "site_phases345_launch_status",
        "freshness": "fixed",
    }
    bad = validate_payload(payload)
    if bad:  # pragma: no cover - constants are clean by construction
        raise RuntimeError(f"launch payload forbidden key: {bad}")
    return payload
