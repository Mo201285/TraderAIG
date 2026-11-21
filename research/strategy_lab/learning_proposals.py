"""Read-only, learning-driven drafts for the next strategy experiment."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any, Dict, Iterable, Optional

from research.strategy_lab.contracts import OosSplit
from research.strategy_lab.research_bridge import ALLOWED_SESSIONS


MIN_OOS_BUCKET_SAMPLES = 8


def build_learning_proposals(
        observations: Iterable[Any], *, source: Optional[str],
        count: Any, start_pos: Any, cost_r: Any, run_id: Optional[str],
        validation_reports: Iterable[Dict]) -> Dict[str, Any]:
    """Compile bounded, unregistered strategy drafts from qualified OOS data.

    The proposals are exploratory only. They are emitted only for MT5 data
    with non-zero modeled costs, a passing source-strategy validation, and a
    positive OOS session/regime bucket with enough observations.
    """
    normalized_source = str(source or "").strip().lower()
    if normalized_source != "mt5":
        return {
            "eligible": False,
            "reason": "mt5_validation_source_required",
            "proposals": [],
            "registered": False,
        }

    try:
        source_count = int(count)
    except (TypeError, ValueError):
        source_count = 0
    if source_count <= 0:
        return {
            "eligible": False,
            "reason": "positive_source_count_required",
            "proposals": [],
            "registered": False,
        }
    try:
        source_start_pos = int(start_pos)
    except (TypeError, ValueError):
        source_start_pos = -1
    if source_start_pos < 0:
        return {
            "eligible": False,
            "reason": "non_negative_source_start_pos_required",
            "proposals": [],
            "registered": False,
        }

    try:
        modeled_cost = float(cost_r)
    except (TypeError, ValueError):
        modeled_cost = 0.0
    if not math.isfinite(modeled_cost) or modeled_cost <= 0:
        return {
            "eligible": False,
            "reason": "positive_modeled_cost_required",
            "proposals": [],
            "registered": False,
        }

    reports = {}
    for report in validation_reports or ():
        if not isinstance(report, dict) or report.get("passed") is not True:
            continue
        try:
            oos_ev = float(report.get("oos_ev"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(oos_ev) and oos_ev > 0:
            reports[(report.get("strategy_id"), report.get("asset"))] = report

    diagnostics = {
        "passing_source_reports": len(reports),
        "oos_observations": 0,
        "unsupported_session_observations": 0,
        "unsupported_sessions": {},
        "missing_regime_observations": 0,
        "supported_bucket_count": 0,
        "insufficient_sample_buckets": 0,
        "non_positive_buckets": 0,
        "qualified_buckets": 0,
        "compiled_proposals": 0,
    }
    buckets = defaultdict(list)
    unsupported_sessions = defaultdict(int)
    for observation in observations or ():
        split = getattr(observation, "oos_split", None)
        if getattr(split, "value", split) != OosSplit.OUT_OF_SAMPLE.value:
            continue
        strategy_id = getattr(observation, "strategy_id", None)
        asset = getattr(observation, "asset", None)
        if (strategy_id, asset) not in reports:
            continue
        diagnostics["oos_observations"] += 1
        session = str(getattr(observation, "session", "") or "").lower()
        if session not in ALLOWED_SESSIONS:
            diagnostics["unsupported_session_observations"] += 1
            unsupported_sessions[session or "unspecified"] += 1
            continue
        regime = str(getattr(observation, "regime", "") or "")
        if not regime:
            diagnostics["missing_regime_observations"] += 1
            continue
        family = getattr(observation, "family", "")
        family = getattr(family, "value", family)
        key = (
            strategy_id, asset, str(family), session, regime,
            getattr(observation, "htf_tf", "H1"),
            getattr(observation, "setup_tf", "M15"),
            getattr(observation, "trigger_tf", "M1"),
        )
        buckets[key].append(observation)
    diagnostics["unsupported_sessions"] = dict(sorted(unsupported_sessions.items()))
    diagnostics["supported_bucket_count"] = len(buckets)

    from research.strategy_lab.factory import StrategyFactory, StrategySpec
    from research.strategy_lab.models import build_variant

    factory = StrategyFactory()
    proposals = []
    ordered_buckets = sorted(
        buckets.items(),
        key=lambda item: (
            item[0][0], item[0][1], item[0][3], item[0][4]))
    qualified_buckets = []
    for key, rows in ordered_buckets:
        if len(rows) < MIN_OOS_BUCKET_SAMPLES:
            diagnostics["insufficient_sample_buckets"] += 1
            continue
        expected_value = sum(float(row.r_multiple) for row in rows) / len(rows)
        if expected_value <= 0:
            diagnostics["non_positive_buckets"] += 1
            continue
        qualified_buckets.append((key, rows, expected_value))
    diagnostics["qualified_buckets"] = len(qualified_buckets)

    for key, rows, expected_value in qualified_buckets:
        strategy_id, asset, family, session, regime, htf, setup, trigger = key
        report = reports[(strategy_id, asset)]
        digest = hashlib.sha256(
            f"{run_id}|{strategy_id}|{asset}|{session}|{regime}".encode(
                "utf-8")).hexdigest()[:12]
        spec = StrategySpec(
            spec_id=f"learn-{digest}",
            family=family,
            asset=str(asset).upper(),
            title=f"Explore {strategy_id} in {session} / {regime}",
            notes=(
                f"Draft generated from {len(rows)} positive OOS observations "
                f"(mean {expected_value:.4f}R) in run {run_id}; "
                "requires fresh validation and operator review."),
            htf_tf=htf,
            setup_tf=setup,
            trigger_tf=trigger,
            sessions=(session,),
            regimes_allowed=(regime,),
            tags=("learning-feedback", "oos", "draft"),
            requested_by="learning_feedback",
        )
        build = factory.compile(spec, max_variants=1)
        if not build.ok or build.definition is None:
            continue

        report_oos_ev = float(report["oos_ev"])
        proposals.append({
            "source_strategy_id": strategy_id,
            "source_asset": asset,
            "source_run_id": run_id,
            "source": normalized_source,
            "source_count": source_count,
            "source_start_pos": source_start_pos,
            "validation_start_pos": source_start_pos + source_count,
            "source_cost_r": modeled_cost,
            "source_validation_oos_ev": report_oos_ev,
            "bucket": {"session": session, "regime": regime},
            "bucket_oos_samples": len(rows),
            "bucket_oos_expected_value": round(expected_value, 4),
            "spec": spec.as_dict(),
            "definition": build.definition.as_dict(),
            "variant_hash": build_variant(build.definition).variant_hash,
            "assumptions": list(build.assumptions),
            "requires_fresh_validation": True,
            "registered": False,
            "trade_authority": "risk/governor.py",
        })

    diagnostics["compiled_proposals"] = len(proposals)
    return {
        "eligible": True,
        "reason": None if proposals else "no_qualified_oos_buckets",
        "source": normalized_source,
        "source_count": source_count,
        "source_start_pos": source_start_pos,
        "validation_start_pos": source_start_pos + source_count,
        "cost_r": modeled_cost,
        "run_id": run_id,
        "minimum_oos_bucket_samples": MIN_OOS_BUCKET_SAMPLES,
        "proposals": proposals,
        "registered": False,
        "diagnostics": diagnostics,
    }
