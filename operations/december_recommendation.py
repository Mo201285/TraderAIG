"""December engine -> Recommendation emission (recommendations system,
step 2, design section 6).

ADDITIVE ONLY. The December engine approves and orders exactly as
before; this module builds one canonical Recommendation (the step-1
schema, ``operations/recommendation_schema.py``) for each APPROVED
candidate and hands it back to the pipeline, which attaches it to the
decision record and emits it on the bus. It is never a gate, never a
check, never a sizing or governance change: the engine does not read
the returned record, and a candidate the builder cannot describe
(missing identity, missing strategy, no tick economics, no lab EV,
invalid prices) simply emits nothing.

The Recommendation describes the approved candidate, not the fill:
entry/SL/TPs are the candidate's own (the thesis TPs when the thesis
carries two, else the candidate TP1 plus a 2R TP2), the size is the
governor-sized size, the risk is the size times the per-lot SL risk
from the market's tick economics (the governor's
``_risk_per_lot`` formula, recomputed from the market snapshot --
never the price-distance fallback), and the EV is the lab-validation
EV from the candidate's strategy edge (labelled as such in the
reason; it is NOT a venue-retest clearance EV). Commission is 0.0
with an explicit note: the December engine prices no commission at
decision time and venue fees are recorded at fill in round_trips.

Conventions mirror the evaluator chain
(``operations/evaluator_chain.py::build_recommendation``): entry
range = entry +/- 0.25 x SL distance, key =
``strategy_id:direction:entry_bar_time``, expiry = next H1 close,
bar window = the evaluation candles. ``source`` is
``evaluator-chain:december``; ``status`` starts ``open``.

The builder NEVER raises: any failure to establish a field returns
None (and logs the reason) so the engine can never brick on an
emission.
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from core.logging import get_logger

logger = get_logger("operations.december_recommendation")

SOURCE = "evaluator-chain:december"

#: Entry range = entry +/- this fraction of the SL distance (the
#: chain's ENTRY_HALF_RANGE_R, same value, same meaning).
ENTRY_HALF_RANGE_R = 0.25


def _utc_iso(epoch: float) -> str:
    return datetime.fromtimestamp(
        float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _version_of(strategy_id: str) -> str:
    """The version is the last segment of the strategy id
    (``btcusd:ict_liquidity_sweep_reversal:v1`` -> ``v1``)."""
    parts = str(strategy_id or "").split(":")
    return parts[-1] if parts else ""


def _family_of(strategy_id: str, edge: Any) -> str:
    """The family from the strategy edge when it carries one, else
    the middle segment of the strategy id."""
    if isinstance(edge, dict):
        family = edge.get("family")
        if isinstance(family, str) and family.strip():
            return family
    parts = str(strategy_id or "").split(":")
    return parts[1] if len(parts) > 1 else ""


def build_december_recommendation(
        *,
        candidate: Any,
        thesis: Any = None,
        market: Any = None,
        account: Any = None,
        candles: Optional[Sequence[Any]] = None,
        now: Optional[float] = None,
        source: str = SOURCE,
) -> Optional[Dict[str, Any]]:
    """Build the Recommendation dict for one APPROVED December
    candidate, or None when it cannot be established honestly.

    ``candidate`` is the approved ``TradeCandidate`` (strategy_id,
    strategy_edge, entry, stop_loss, take_profit, size).
    ``thesis`` (when given) supplies the two take-profits.
    ``market`` is the ``MarketState`` snapshot (tick_size,
    tick_value, volume_min/step/max). ``account`` is the
    ``AccountState`` (login, broker, server, equity). ``candles``
    is the evaluation window (objects with ``.time``); the last
    bar is the entry bar. ``now`` is the issue time (epoch UTC).
    """
    try:
        return _build(candidate, thesis, market, account, candles,
                      now, source)
    except Exception:  # noqa: BLE001 -- the emission must never
        # brick the engine: any failure is a missing record.
        logger.exception(
            "december_recommendation: emission failed; no record")
        return None


def _build(candidate, thesis, market, account, candles, now, source):
    from operations.evaluator_chain import next_h1_close_iso
    from operations.recommendation_schema import (
        validate_recommendation)

    issued = time.time() if now is None else float(now)

    # -- identity: no account, no recommendation -------------------
    if account is None:
        logger.info("december_recommendation: no account state")
        return None
    login = getattr(account, "login", None)
    if login in (None, 0, ""):
        logger.info("december_recommendation: no account login")
        return None
    broker = str(getattr(account, "broker", "") or "")
    server = str(getattr(account, "server", "") or "")
    equity = float(getattr(account, "equity", 0.0) or 0.0)
    if not broker.strip():
        # Broker comes from the terminal's account_info (the MT5
        # adapter sets it); an empty broker means the account was
        # never identified -- fail closed, emit nothing.
        logger.info("december_recommendation: no broker on the account")
        return None
    if equity <= 0:
        logger.info("december_recommendation: no usable equity")
        return None

    # -- strategy: no cleared prior, no recommendation --------------
    strategy_id = getattr(candidate, "strategy_id", None)
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        logger.info(
            "december_recommendation: candidate has no strategy_id")
        return None
    edge = getattr(candidate, "strategy_edge", None)
    if not isinstance(edge, dict):
        edge = {}
    ev_r = edge.get("expected_value")
    if ev_r is None:
        # No lab EV, no net EV -- a recommendation without its EV
        # would be a number without a basis.
        logger.info(
            "december_recommendation: no lab EV on the strategy edge")
        return None
    try:
        ev_r = float(ev_r)
    except (TypeError, ValueError):
        logger.info(
            "december_recommendation: lab EV is not a number")
        return None

    # -- market: no tick economics, no risk in dollars --------------
    if market is None:
        logger.info("december_recommendation: no market snapshot")
        return None
    tick_size = float(getattr(market, "tick_size", 0.0) or 0.0)
    tick_value = float(getattr(market, "tick_value", 0.0) or 0.0)
    if tick_size <= 0 or tick_value <= 0:
        logger.info(
            "december_recommendation: no tick economics for the "
            "market -- risk in dollars cannot be established")
        return None

    # -- prices -------------------------------------------------------
    symbol = str(getattr(candidate, "symbol", "") or "").upper()
    if not symbol:
        logger.info("december_recommendation: no symbol")
        return None
    direction = getattr(
        getattr(candidate, "direction", None), "value", None)
    if direction not in ("long", "short"):
        logger.info(
            "december_recommendation: unknown direction %r", direction)
        return None
    sign = 1.0 if direction == "long" else -1.0
    try:
        entry = float(getattr(candidate, "entry"))
        stop_loss = float(getattr(candidate, "stop_loss"))
        size = float(getattr(candidate, "size"))
    except (TypeError, ValueError):
        logger.info(
            "december_recommendation: entry/stop/size are not numbers")
        return None
    if size <= 0:
        logger.info("december_recommendation: size is not positive")
        return None
    sl_dist = abs(entry - stop_loss)
    if sl_dist <= 0:
        logger.info("december_recommendation: zero SL distance")
        return None

    # -- take-profits: the thesis TPs when it carries two, else the
    # candidate TP1 plus a 2R TP2 (the chain's 1R/2R convention).
    thesis_tps: List[float] = []
    if thesis is not None:
        raw_tps = getattr(thesis, "take_profit", None) or []
        for tp in list(raw_tps)[:2]:
            try:
                thesis_tps.append(float(tp))
            except (TypeError, ValueError):
                thesis_tps = []
                break
    if len(thesis_tps) >= 2:
        tp1, tp2 = thesis_tps[0], thesis_tps[1]
    elif len(thesis_tps) == 1:
        tp1 = thesis_tps[0]
        tp2 = entry + sign * 2.0 * sl_dist
    else:
        try:
            tp1 = float(getattr(candidate, "take_profit"))
        except (TypeError, ValueError):
            logger.info(
                "december_recommendation: no take-profit to record")
            return None
        tp2 = entry + sign * 2.0 * sl_dist
    if direction == "long":
        if not (stop_loss < entry < tp1 < tp2):
            logger.info(
                "december_recommendation: long TP/SL ordering invalid "
                f"(sl {stop_loss}, entry {entry}, tp1 {tp1}, tp2 {tp2})")
            return None
    else:
        if not (stop_loss > entry > tp1 > tp2):
            logger.info(
                "december_recommendation: short TP/SL ordering "
                f"invalid (sl {stop_loss}, entry {entry}, tp1 {tp1}, "
                f"tp2 {tp2})")
            return None

    # -- window -------------------------------------------------------
    if not candles:
        logger.info("december_recommendation: no evaluation candles")
        return None
    try:
        bar_times = [float(c.time) for c in candles]
    except (AttributeError, TypeError, ValueError):
        logger.info(
            "december_recommendation: candles carry no bar times")
        return None
    if not bar_times:
        logger.info("december_recommendation: empty bar window")
        return None
    entry_bar_time = bar_times[-1]

    # -- risk in dollars (the governor's _risk_per_lot formula) -----
    # Round the per-lot risk FIRST and derive risk_usd from the
    # rounded value, so the stored fields agree exactly
    # (risk_usd == lots x sl_distance_usd_per_lot) instead of
    # disagreeing by a rounding cent.
    sl_usd_per_lot = round(sl_dist / tick_size * tick_value, 2)
    risk_usd = size * sl_usd_per_lot
    risk_pct = risk_usd / equity * 100.0

    half = ENTRY_HALF_RANGE_R * sl_dist
    key = (f"{strategy_id}:{direction}:{int(entry_bar_time)}")
    expires_at = next_h1_close_iso(issued)
    sl_price = stop_loss
    rec = {
        "strategy_id": strategy_id,
        "symbol": symbol,
        "direction": direction,
        "direction_ar": "شراء" if direction == "long" else "بيع",
        "entry": round(entry, 6),
        "entry_range": [round(entry - half, 6),
                        round(entry + half, 6)],
        "entry_bar_time": _utc_iso(entry_bar_time),
        "expires_at": expires_at,
        "stop_loss": round(sl_price, 6),
        "sl_distance": round(sl_dist, 6),
        "sl_distance_usd_per_lot": round(sl_usd_per_lot, 2),
        "risk_usd": round(risk_usd, 2),
        # Actual risk, not the 1% target: the governor-sized size
        # is floored to the venue step, so the realised risk is
        # the size times the per-lot SL risk, divided by equity.
        "risk_pct_equity": round(risk_pct, 4),
        "take_profit_1": round(tp1, 6),
        "take_profit_2": round(tp2, 6),
        "lots": round(size, 2),
        "volume_min": float(getattr(market, "volume_min", 0.0) or 0.0),
        "volume_max": float(getattr(market, "volume_max", 0.0) or 0.0),
        "volume_step": float(getattr(market, "volume_step", 0.0)
                             or 0.0),
        "competition_max_lots": None,
        # The December engine prices no commission at decision
        # time; venue fees are recorded at fill in round_trips.
        "commission_usd": 0.0,
        "commission_note": (
            "December engine prices no commission at decision time; "
            "venue fees are recorded at fill in round_trips"),
        "net_ev_usd": round(ev_r * risk_usd, 2),
        "reason": {
            "strategy": strategy_id,
            "family": _family_of(strategy_id, edge),
            "decision": "approved",
            "expected_value_r": ev_r,
            "expected_value_source": (
                "lab validation (PriorEdge), not venue-retest "
                "clearance EV"),
            "profit_factor": None,
            "trades": edge.get("samples"),
            "oos_ev_r": edge.get("oos_ev"),
            "walkforward": None,
            "survival": edge.get("survival"),
            "gates_passed": None,
            "sensitivity_ev_r": None,
            "sensitivity_pf": None,
            "verdicts_file": None,
            "window_utc": None,
            "engine": "december",
        },
        "invalidation": (
            f"a candle close beyond the stop loss {sl_price:.6f}, "
            f"or the daily loss line breached before entry, or "
            f"expiry at {expires_at}"),
        "condition": None,
        "key": key,
        "alert_id": key,
        "issued_at": _utc_iso(issued),
        "bar_window_ref": {
            "venue": "mt5",
            "symbol": symbol,
            "timeframe": "M15",
            "from": _utc_iso(bar_times[0]),
            "to": _utc_iso(bar_times[-1]),
            "bars": len(bar_times),
        },
        "account": str(login),
        "venue": "mt5",
        "server": server,
        # -- the six step-2 fields (mandatory from step 2) ---------
        "broker": broker,
        "family": _family_of(strategy_id, edge),
        "version": _version_of(strategy_id),
        # The lab prior carries no variant hash (PriorEdge has no
        # such field); the schema keeps it nullable.
        "variant_hash": edge.get("variant_hash")
        if isinstance(edge.get("variant_hash"), str) else None,
        "status": "open",
        "source": source,
    }

    problems, _notes = validate_recommendation(rec)
    if problems:
        logger.info(
            "december_recommendation: built record fails the schema "
            "(%s); emitting nothing", "; ".join(problems))
        return None
    return rec
