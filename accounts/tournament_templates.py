"""Versioned account templates for tournament onboarding."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


MONTHLY_FORTRADERS_TOURNAMENT_ID = "fortraders.monthly-tournament.v1"

_MONTHLY_FORTRADERS_TOURNAMENT: Dict[str, Any] = {
    "id": MONTHLY_FORTRADERS_TOURNAMENT_ID,
    "label_en": "For Traders monthly tournament (MT5 Demo)",
    "label_ar": "مسابقة For Traders الشهرية (MT5 تجريبي)",
    "provider": "ForTraders",
    "source": "mt5",
    "venue": "mt5",
    "account_kind": "demo",
    "recurrence": "monthly",
    "auto_register_after_verified_scan": True,
    "event_enrollment_required": True,
    "event_rules_are_instance_specific": True,
    "copies_previous_instance_rules": False,
    "creates_event_binding": False,
    "creates_baseline": False,
    "arms_trading": False,
}


def get_tournament_template(template_id: str) -> Optional[Dict[str, Any]]:
    if str(template_id or "").strip() != MONTHLY_FORTRADERS_TOURNAMENT_ID:
        return None
    return dict(_MONTHLY_FORTRADERS_TOURNAMENT)


def list_tournament_templates() -> List[Dict[str, Any]]:
    return [dict(_MONTHLY_FORTRADERS_TOURNAMENT)]
