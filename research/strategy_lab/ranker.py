"""Candidate ranker (machine-learning-integration bundle §3.2, §3.6, §3.7).

One model, one job: predict a strategy candidate's probability of passing
the 7 validation gates out-of-sample, so the Strategy Lab queue can be
ordered. It never generates a live signal, never tunes a parameter, never
overrides a veto, never sizes anything, and never writes to the strategy
registry.

Leakage discipline (bundle §7.2, §8.2) -- the label is "passed the 7 gates
in a LATER validation", so no feature may be computed from the same
validation that produced the label. The gate-defining metrics of a
candidate's own validation (expected value, profit factor, win rate,
out-of-sample EV, walk-forward wins, survivability, drawdown) are NOT
features: they define the label, and using them would teach the model to
re-derive the gates instead of predicting them. Features are candidate
attributes (asset class, family, variant index, sample size) plus live
history aggregates for the same asset, which come from executions that
happened BEFORE the candidate's validation window.

Every verdict carries the 4 mandatory elements (bundle §3.7): the training
snapshot hash, the top-5 contributing features, the probability plus
confidence, and the model's out-of-sample metrics at acceptance. Any
missing element refuses the verdict (fail-closed) and the lab falls back
to its unranked queue. On any disagreement the 7 gates beat the model.

The 30 November live trips alone are NOT the training set: the training
rows are the lab's labeled validation history (registry entries), enriched
with live per-asset aggregates. A model trained on 30 trips would memorise
noise (§7.1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

# Pinned stack (bundle §4.1, decision أ-2): plain scikit-learn, offline.
# Imported lazily inside train_ranker() so this module imports cleanly
# without sklearn installed; training then fails closed with a clear
# message instead of breaking every importer.
SKLEARN_VERSION_RECORDED = "1.5.1"

FEATURE_NAMES = [
    "asset_is_crypto",
    "asset_is_forex",
    "asset_is_metal",
    "family_ict_liquidity_sweep_reversal",
    "family_ob_mitigation",
    "family_ict_fvg_continuation",
    "family_structure_bos_continuation",
    "variant_index",
    "log_samples",
    "live_asset_trips",
    "live_asset_win_rate",
    "live_asset_ev",
    "vetoes_for_asset",
]

# Acceptance (bundle §3.6): clearly better-than-random ranking AND
# calibration within ±0.15, else the model stays in research and ranks
# nothing. With a 4-row OOS window the AUC is coarse by construction;
# the threshold is stated, not tuned to fit the window.
MIN_OOS_AUC = 0.6
MAX_CALIBRATION_ERROR = 0.15


def parse_variant_index(strategy_id: str) -> int:
    """Variant number from a strategy id like ``...:v7`` (0 when absent)."""
    tail = (strategy_id or "").rsplit(":v", 1)
    if len(tail) == 2 and tail[1].isdigit():
        return int(tail[1])
    return 0


def extract_candidate_features(entry: Dict,
                               live_assets: Optional[Dict] = None
                               ) -> Dict[str, float]:
    """Leakage-safe features for one registry entry (a dict, as stored).

    ``live_assets`` maps an asset symbol to ``{"trips": n, "win_rate": w,
    "ev": e, "vetoes": v}`` from executions recorded BEFORE the
    candidate's validation window; absent means "no live history yet"
    (zeros), and the snapshot records whether live data was included.
    """
    instrument = str(entry.get("instrument_type") or "").strip().lower()
    family = str(entry.get("family") or "").strip()
    asset = str(entry.get("asset") or "").strip().upper()
    validation = entry.get("validation") or {}
    live = (live_assets or {}).get(asset) or {}
    features = {
        "asset_is_crypto": 1.0 if instrument == "crypto" else 0.0,
        "asset_is_forex": 1.0 if instrument == "forex" else 0.0,
        "asset_is_metal": 1.0 if instrument == "metal" else 0.0,
        "family_ict_liquidity_sweep_reversal": (
            1.0 if family == "ict_liquidity_sweep_reversal" else 0.0),
        "family_ob_mitigation": 1.0 if family == "ob_mitigation" else 0.0,
        "family_ict_fvg_continuation": (
            1.0 if family == "ict_fvg_continuation" else 0.0),
        "family_structure_bos_continuation": (
            1.0 if family == "structure_bos_continuation" else 0.0),
        "variant_index": float(parse_variant_index(entry.get("strategy_id", ""))),
        "log_samples": math.log1p(float(validation.get("samples") or 0)),
        "live_asset_trips": float(live.get("trips") or 0),
        "live_asset_win_rate": float(live.get("win_rate") or 0.0),
        "live_asset_ev": float(live.get("ev") or 0.0),
        "vetoes_for_asset": float(live.get("vetoes") or 0),
    }
    # The gate-defining metrics of this same validation are deliberately
    # NOT features: expected_value, profit_factor, win_rate, oos_ev,
    # walkforward_wins, monte_carlo_survival, max_drawdown define the
    # label. Including them would teach the model to re-derive the gates.
    return {name: features[name] for name in FEATURE_NAMES}


def feature_matrix(rows: Sequence[Dict]) -> List[List[float]]:
    return [[float(r["features"][name]) for name in FEATURE_NAMES]
            for r in rows]


def train_ranker(rows: Sequence[Dict]):
    """Train the v1 ranker on labeled rows (each: features + label bool).

    Logistic regression on standardized features: deterministic,
    inspectable coefficients (the top-5 features of a verdict are the
    largest |coefficient x feature value| contributions), and calibrated
    probabilities by construction. sklearn is imported here, lazily, so a
    missing install fails closed with a clear message instead of breaking
    every importer of this module.
    """
    if len(rows) < 10:
        raise ValueError(
            f"refusing to train on {len(rows)} rows: the ranker needs at "
            "least 10 labeled candidates (bundle §7.1 -- a 30-trip sample "
            "alone would memorise noise)")
    labels = [bool(r["label"]) for r in rows]
    if len(set(labels)) < 2:
        raise ValueError(
            "refusing to train: the labeled rows hold only one class "
            "(all passed or all failed); a ranker cannot learn from that")
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError(
            "scikit-learn is not installed in this environment; install "
            "the pinned stack (scikit-learn) as a separate operator step "
            "before training -- the ranker never trains without it"
        ) from exc
    X = feature_matrix(rows)
    model = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(max_iter=1000, random_state=7)),
    ])
    model.fit(X, labels)
    return model


def model_feature_importances(model) -> Dict[str, float]:
    """|coefficient| per feature, from the fitted logistic regression."""
    clf = model.named_steps["clf"]
    coef = list(clf.coef_[0])
    return {name: round(abs(float(c)), 4)
            for name, c in zip(FEATURE_NAMES, coef)}


def top_contributing_features(model, features: Dict[str, float],
                              top_n: int = 5) -> List[Dict]:
    """Top-N features by |coefficient x feature value| for one candidate."""
    clf = model.named_steps["clf"]
    coef = dict(zip(FEATURE_NAMES, (float(c) for c in clf.coef_[0])))
    scored = sorted(
        ((name, coef[name] * float(features.get(name, 0.0)))
         for name in FEATURE_NAMES),
        key=lambda item: abs(item[1]),
        reverse=True,
    )
    return [{"feature": name, "value": round(float(features.get(name, 0.0)), 4),
             "contribution": round(float(contrib), 4)}
            for name, contrib in scored[:top_n]]


@dataclass
class RankerVerdict:
    """One ranking verdict. All four mandatory elements (bundle §3.7) or
    the verdict is refused: snapshot hash, top-5 features, probability +
    confidence, and the model's OOS metrics at acceptance."""

    model_id: str
    version: str
    training_snapshot_hash: str
    candidate_id: str
    probability: float
    confidence: float
    top_features: List[Dict] = field(default_factory=list)
    oos_metrics: Dict = field(default_factory=dict)
    bar_source: str = "mt5"

    def validate(self) -> None:
        """Fail-closed: raise unless every mandatory element is present."""
        if not (self.training_snapshot_hash or "").strip():
            raise ValueError("refusing verdict: no training snapshot hash")
        if len(self.top_features) < 5:
            raise ValueError(
                "refusing verdict: fewer than 5 contributing features")
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("refusing verdict: probability out of [0, 1]")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("refusing verdict: confidence out of [0, 1]")
        if not self.oos_metrics:
            raise ValueError("refusing verdict: no OOS metrics attached")

    def as_dict(self) -> Dict:
        return {
            "model_id": self.model_id,
            "version": self.version,
            "training_snapshot_hash": self.training_snapshot_hash,
            "candidate_id": self.candidate_id,
            "probability": round(self.probability, 4),
            "confidence": round(self.confidence, 4),
            "top_features": self.top_features,
            "oos_metrics": dict(self.oos_metrics),
            "bar_source": self.bar_source,
        }


def build_verdict(model, model_id: str, version: str,
                  training_snapshot_hash: str, candidate_id: str,
                  features: Dict[str, float], oos_metrics: Dict,
                  bar_source: str = "mt5") -> RankerVerdict:
    """Rank one candidate. Refuses (raises) unless the verdict is complete:
    the model must carry a snapshot hash, the OOS metrics must be attached,
    and the top-5 features must be computable."""
    if not (training_snapshot_hash or "").strip():
        raise ValueError(
            "refusing verdict: the model carries no training snapshot hash")
    if not oos_metrics:
        raise ValueError("refusing verdict: no OOS metrics attached")
    proba = model.predict_proba(
        [[float(features.get(name, 0.0)) for name in FEATURE_NAMES]])[0]
    # predict_proba columns follow the sorted class order [False, True].
    probability = float(proba[1])
    confidence = float(max(probability, 1.0 - probability))
    verdict = RankerVerdict(
        model_id=model_id,
        version=version,
        training_snapshot_hash=training_snapshot_hash,
        candidate_id=candidate_id,
        probability=probability,
        confidence=confidence,
        top_features=top_contributing_features(model, features),
        oos_metrics=dict(oos_metrics),
        bar_source=bar_source,
    )
    verdict.validate()
    return verdict


def rank_candidates(model, model_id: str, version: str,
                    training_snapshot_hash: str, rows: Sequence[Dict],
                    oos_metrics: Dict, bar_source: str = "mt5"
                    ) -> List[RankerVerdict]:
    """Rank a queue of candidates, highest probability first.

    The model must be the ACTIVE (production) model: ranking with a
    research-stage model is refused by the caller (the training script
    ranks only with the active model, and with no active model the queue
    stays exactly as it is today -- see scripts/train_ranker.py).
    """
    verdicts = [
        build_verdict(model, model_id, version, training_snapshot_hash,
                      row["candidate_id"], row["features"], oos_metrics,
                      bar_source=bar_source)
        for row in rows
    ]
    return sorted(verdicts, key=lambda v: v.probability, reverse=True)


def active_approved_model(registry):
    """The model allowed to rank the queue, or None.

    A model ranks only when it is the ACTIVE (production) model AND its
    OOS metrics were accepted. ``active_model()`` already returns the
    production entry only; the extra check is the acceptance -- a
    production model whose retrained OOS no longer clears the bars
    ranks nothing. Anything else (no production model, or an
    unaccepted one) leaves the queue exactly as it is today.
    """
    entry = registry.active_model()
    if entry is None:
        return None
    validation = getattr(entry, "validation", None)
    if validation is None or not getattr(validation, "passed", False):
        return None
    return entry


def rank_lab_queue(entries: Sequence[Dict], live_assets: Optional[Dict],
                   *, model=None, model_entry=None,
                   oos_metrics: Optional[Dict] = None) -> Dict:
    """Rank the lab queue by the ACTIVE APPROVED model only.

    Returns ``{"ranked_by": "model"|"none", "reason": str,
    "order": [strategy_id, ...], "verdicts": [RankerVerdict, ...]}``.
    With no approved active model -- no model, no entry, no OOS metrics,
    or OOS metrics that were not accepted -- the order is the input
    order and ``ranked_by`` is ``"none"``: the queue stays exactly as
    today. The caller (scripts/train_ranker.py --rank-queue) is the
    only production path that calls this; nothing else in the lab
    reorders the queue.
    """
    order = [str(e.get("strategy_id", "")) for e in entries]
    if model is None or model_entry is None or not oos_metrics:
        return {"ranked_by": "none",
                "reason": "no active approved model",
                "order": order, "verdicts": []}
    if not acceptance_check(oos_metrics):
        return {"ranked_by": "none",
                "reason": "active model's OOS metrics were not accepted",
                "order": order, "verdicts": []}
    rows = [{"candidate_id": str(e.get("strategy_id", "")),
             "features": extract_candidate_features(e, live_assets),
             "label": False} for e in entries]
    verdicts = rank_candidates(
        model, model_entry.model_id, model_entry.version,
        model_entry.training_snapshot_hash, rows, oos_metrics,
        bar_source=getattr(model_entry, "bar_source", "mt5") or "mt5")
    return {"ranked_by": "model",
            "reason": f"ranked by {model_entry.key}",
            "order": [v.candidate_id for v in verdicts],
            "verdicts": verdicts}


def _auc(labels: Sequence[bool], scores: Sequence[float]) -> float:
    """Rank accuracy (Mann-Whitney): P(a random pass scores above a random
    fail). Pure python -- the evaluation must not depend on the training
    stack being importable."""
    pos = [s for lab, s in zip(labels, scores) if lab]
    neg = [s for lab, s in zip(labels, scores) if not lab]
    if not pos or not neg:
        return 0.5
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def evaluate_oos(model, test_rows: Sequence[Dict]) -> Dict:
    """Out-of-sample metrics on the time-ordered test window.

    ``test_rows`` carry the LATER label (passed the 7 gates in the
    merged retest window) and features computed from data BEFORE that
    window. Acceptance (bundle §3.6): AUC clearly better than random AND
    calibration error within ±0.15. Calibration error here is
    |mean predicted probability - observed pass rate| on the test window.
    The numbers are reported with the window size every run -- a coarse
    window is still a coarse window, and the report says so -- a pass is
    still a pass only if both bars clear; otherwise the model stays in
    research.
    """
    if not test_rows:
        raise ValueError("refusing OOS evaluation: empty test window")
    labels = [bool(r["label"]) for r in test_rows]
    scores = [
        float(model.predict_proba(
            [[float(r["features"].get(name, 0.0)) for name in FEATURE_NAMES]]
        )[0][1])
        for r in test_rows
    ]
    auc = _auc(labels, scores)
    observed_rate = sum(labels) / len(labels)
    calibration_error = round(abs(sum(scores) / len(scores) - observed_rate), 4)
    accepted = bool(auc >= MIN_OOS_AUC
                    and calibration_error <= MAX_CALIBRATION_ERROR)
    return {
        "n_test": len(test_rows),
        "n_positive": sum(labels),
        "auc": auc,
        "mean_predicted_probability": round(sum(scores) / len(scores), 4),
        "observed_pass_rate": round(observed_rate, 4),
        "calibration_error": calibration_error,
        "accepted": accepted,
        "acceptance_rule": (
            f"auc >= {MIN_OOS_AUC} and calibration_error <= "
            f"{MAX_CALIBRATION_ERROR}"),
    }


def acceptance_check(oos_metrics: Dict) -> bool:
    """The single gate between a trained model and the queue: both OOS
    bars must clear, or the model stays in research and ranks nothing."""
    return bool(oos_metrics.get("accepted"))
