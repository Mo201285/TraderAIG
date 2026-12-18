"""Execution telemetry writer: stamps + Truth Chain -> sanitized store.

Measurement only, behind ``TRADERAIG_EXECUTION_TELEMETRY`` (default
off). The writer is the first caller that may consume an executor
stamp bundle into ``execution_telemetry_records``; merging,
deploying and activating the flag remain separate decisions.

Honesty rules:

* Flag off returns before touching a session, resolving identity,
  importing persistence, or reading order/deal records.
* A filled attempt is written only after its entry deals have been
  ingested into the Truth Chain and cover the requested quantity.
  Until then it is deferred by name -- never stored as fill_ratio
  zero, because the store is immutable and a premature record would
  conflict with the complete measurement forever.
* A non-terminal attempt is deferred. A rejected/cancelled/expired
  attempt needs no deals, but a rejection still needs its named
  reason.
* Identity is verified before measurement. Deals are selected only
  by account + venue + symbol + side + a venue order/position ref
  that links them to this order or its ack stamp; a linked deal
  that disagrees is refused, never merged.
* Only ``sanitized_export`` reaches the store: account alias plus
  opaque hashes. Login/server/account_id/order_id/venue refs are
  used locally to derive the export and never stored or returned.
* Every failure is returned as a named state and logged by code
  only. The writer never raises into an execution path, so a
  measurement failure can never block, resize or alter a trade.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Sequence

from operations.execution_telemetry_wiring import (
    TelemetryError, attempt_from_truth_chain, measure_attempt,
    sanitized_export, telemetry_enabled_by_env)

__all__ = [
    "write_execution_telemetry",
    "write_execution_telemetry_best_effort",
    "write_execution_telemetry_from_truth_chain",
]

log = logging.getLogger("operations.execution_telemetry_writer")

_SIDE = {"buy": "buy", "long": "buy", "sell": "sell", "short": "sell"}
_FILL_KINDS = frozenset({"entry", "fill", "inout"})
_TERMINAL = frozenset({"rejected", "cancelled", "canceled", "expired"})
_DEFERRED_CODES = frozenset({
    "telemetry_attempt_not_terminal",
    "telemetry_deals_not_ingested",
    "telemetry_fill_incomplete_deferred",
    "telemetry_identity_unresolved",
    "telemetry_order_not_persisted",
})
_EPS = 1e-9


def _enabled(enabled: Optional[bool]) -> bool:
    if enabled is None:
        return telemetry_enabled_by_env()
    return bool(enabled)


def _result(state: str, code: str, **extra: Any) -> Dict[str, Any]:
    return {
        "state": state,
        "code": code,
        "written": state == "written",
        "created": False,
        "live_effect": "none",
        **extra,
    }


def _rollback(session: Any) -> None:
    try:
        rollback = getattr(session, "rollback", None)
        if rollback is not None:
            rollback()
    except Exception:  # noqa: BLE001 - writer must never raise
        pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _selected_deals(
        order: Dict[str, Any], deals: Sequence[Dict[str, Any]],
        stamps: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Deals linked to this attempt, identity checked before use."""
    account_id = _text(order.get("account_id"))
    venue = _text(order.get("venue"))
    symbol = _text(order.get("symbol"))
    side = _SIDE.get(_text(order.get("side")).lower(), "")
    refs = {
        ref for ref in (
            _text(order.get("venue_order_ref")),
            _text(stamps.get("venue_order_ref")),
        ) if ref
    }
    selected: List[Dict[str, Any]] = []
    for deal in deals or []:
        if not isinstance(deal, dict):
            raise TelemetryError(
                "telemetry_deal_unmeasurable",
                "a deal record must be an object")
        deal_refs = {
            ref for ref in (
                _text(deal.get("venue_order_ref")),
                _text(deal.get("venue_position_ref")),
            ) if ref
        }
        if not refs or not (deal_refs & refs):
            # Unlinked rows in a caller-supplied window are not this
            # attempt's evidence. They are ignored, not merged; the
            # completeness gate below decides whether enough linked
            # evidence exists to write at all.
            continue
        if _text(deal.get("account_id")) != account_id:
            raise TelemetryError(
                "telemetry_deal_account_mismatch",
                "a linked deal belongs to another account")
        if _text(deal.get("venue")) != venue:
            raise TelemetryError(
                "telemetry_deal_venue_mismatch",
                "a linked deal belongs to another venue")
        if _text(deal.get("symbol")) != symbol:
            raise TelemetryError(
                "telemetry_deal_symbol_mismatch",
                "a linked deal belongs to another symbol")
        if _SIDE.get(_text(deal.get("side")).lower(), "") != side:
            raise TelemetryError(
                "telemetry_deal_side_mismatch",
                "a linked deal belongs to the opposite side")
        kind = _text(deal.get("deal_kind") or "entry").lower()
        if kind in _FILL_KINDS:
            selected.append(dict(deal))
    return selected


def write_execution_telemetry(
        session: Any, order: Dict[str, Any],
        deals: Sequence[Dict[str, Any]],
        stamps: Optional[Dict[str, Any]], *,
        venue: str, login: str, server: str = "",
        account_alias: str,
        terminal_reason: str = "",
        recorded_at: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Measure one terminal attempt and store its sanitized export.

    ``session`` is dedicated to this write: the store commits it,
    and a failure rolls it back. This function never raises.
    """
    if not _enabled(enabled):
        return _result("disabled", "execution_telemetry_disabled")
    try:
        if not isinstance(order, dict):
            raise TelemetryError(
                "telemetry_order_required",
                "a durable order record is required")
        if not isinstance(stamps, dict) or not stamps:
            raise TelemetryError(
                "telemetry_stamps_required",
                "executor evidence stamps are required; an "
                "unstamped attempt is not written incomplete")
        order_venue = _text(order.get("venue"))
        if _text(venue) != order_venue:
            raise TelemetryError(
                "telemetry_identity_venue_mismatch",
                "resolved identity venue disagrees with the order")
        if not _text(login) or not _text(account_alias):
            raise TelemetryError(
                "telemetry_identity_unresolved",
                "canonical venue identity and alias are required")
        if order_venue == "mt5" and not _text(server):
            raise TelemetryError(
                "telemetry_identity_unresolved",
                "an MT5 identity needs its server; login alone "
                "does not identify the account")

        selected = _selected_deals(order, deals, stamps)
        requested = _number(
            order.get("requested_qty", order.get("volume")))
        if requested is None or requested <= 0:
            raise TelemetryError(
                "telemetry_quantity_required",
                "requested quantity must be positive")
        filled = 0.0
        for deal in selected:
            qty = _number(deal.get("qty"))
            if qty is None or qty <= 0:
                raise TelemetryError(
                    "telemetry_fill_unmeasurable",
                    "a linked fill needs a positive quantity")
            filled += qty

        status = _text(order.get("status")).lower()
        if status == "filled":
            if not selected:
                raise TelemetryError(
                    "telemetry_deals_not_ingested",
                    "filled order has no ingested entry deals yet")
            if filled < requested - _EPS:
                raise TelemetryError(
                    "telemetry_fill_incomplete_deferred",
                    "ingested fills do not cover the filled order yet")
        elif status not in _TERMINAL:
            raise TelemetryError(
                "telemetry_attempt_not_terminal",
                "attempt is not terminal; measurement is deferred")

        normalized = dict(order)
        if terminal_reason and not _text(
                normalized.get("rejection_reason")):
            normalized["rejection_reason"] = str(terminal_reason)
        # The durable MT5 order row may carry the position ticket
        # while deals carry the venue order ticket (and the position
        # ticket separately). Linkage was verified above against
        # both refs; give the measurement the deals' own order ref
        # when they agree on one, else no ref rather than a false
        # mismatch. The ack stamp ref is still checked by
        # attempt_from_truth_chain against this normalized ref only
        # when both are present and the deals did not prove the
        # position-ticket linkage.
        deal_refs = {
            _text(deal.get("venue_order_ref"))
            for deal in selected if _text(deal.get("venue_order_ref"))
        }
        stamps_for_attempt = dict(stamps)
        if len(deal_refs) == 1:
            deal_ref = next(iter(deal_refs))
            normalized["venue_order_ref"] = deal_ref
            if _text(stamps.get("venue_order_ref")) in (
                    _text(order.get("venue_order_ref")), deal_ref):
                # Ack ref and deal order ref are the two MT5
                # spellings of this attempt (order vs position
                # ticket); linkage through the position ref was
                # verified in _selected_deals.
                stamps_for_attempt["venue_order_ref"] = deal_ref
        elif selected:
            normalized["venue_order_ref"] = ""
            stamps_for_attempt["venue_order_ref"] = ""

        attempt = attempt_from_truth_chain(
            normalized, selected, stamps=stamps_for_attempt,
            enabled=True)
        measurement = measure_attempt(attempt)
        export = sanitized_export(
            measurement, venue=order_venue, login=_text(login),
            server=_text(server), account_alias=_text(account_alias))

        from operations.execution_telemetry_store import (
            record_execution_telemetry)

        recorded = record_execution_telemetry(
            session, export, recorded_at=recorded_at, enabled=True)
        return _result(
            "written", "telemetry_recorded",
            created=bool(recorded.get("created")),
            account_alias=recorded.get("account_alias"),
            metrics=recorded.get("metrics") or {},
            unmeasurable=recorded.get("unmeasurable") or [])
    except TelemetryError as exc:
        _rollback(session)
        state = "deferred" if exc.code in _DEFERRED_CODES else "refused"
        log.warning("execution telemetry writer %s: %s", state, exc.code)
        return _result(state, exc.code)
    except Exception as exc:  # noqa: BLE001 - never block a trade
        _rollback(session)
        code = "telemetry_writer_failed:%s" % type(exc).__name__
        log.warning("execution telemetry writer failed: %s", code)
        return _result("failed", code)


def _alias_for(account_id: str, pairs: Sequence[Any]) -> str:
    """Alias in sorted-LOGIN order, like the register/trips mirror.

    ``pairs`` is ``(account_id, login)`` for the account set.
    Sorting the opaque account uuids instead inverted
    حساب-أ/حساب-ب against the register (proven live 2026-12-18
    in the trips mirror, same derivation here).
    """
    from operations.register_snapshot import alias_by_sorted_login

    aliases = alias_by_sorted_login(pairs)
    return aliases.get(str(account_id), "حساب")


def _resolve_identity(
        session: Any, account_id: str,
        venue: str) -> Optional[Dict[str, str]]:
    """Canonical (venue, login, server, alias), or None unresolved.

    Managed accounts resolve from competitions.json with the same
    sorted-login alias the trips mirror uses. Other accounts
    resolve from the durable registry record. An unresolved or
    venue-disagreeing identity is never guessed.
    """
    wanted = _text(account_id)
    if not wanted:
        return None
    try:
        from operations.managed_accounts import load_managed_accounts

        managed = load_managed_accounts()
    except Exception:  # noqa: BLE001 - unresolved, named by caller
        managed = []
    for entry in managed:
        full = _text(entry.get("account_id"))
        if wanted == full or wanted == full[:8]:
            if venue and venue != "mt5":
                return None
            return {
                "venue": "mt5",
                "login": _text(entry.get("login")),
                "server": _text(entry.get("server")),
                "account_alias": _alias_for(
                    full, [(e.get("account_id"), e.get("login"))
                           for e in managed]),
            }
    try:
        from persistence.repositories_accounts import (
            AccountRegistryRepository)

        repo = AccountRegistryRepository(session=session)
        row = repo.get(wanted)
        if not row:
            return None
        row_venue = _text(row.get("venue"))
        if venue and row_venue != venue:
            return None
        return {
            "venue": row_venue,
            "login": _text(row.get("venue_login")),
            "server": _text(row.get("venue_server")),
            "account_alias": _alias_for(
                wanted,
                [(r.get("account_id"), r.get("venue_login"))
                 for r in repo.list_all()]),
        }
    except Exception:  # noqa: BLE001 - unresolved, named by caller
        return None


def _row_dict(row: Any) -> Dict[str, Any]:
    return {c.name: getattr(row, c.name)
            for c in row.__table__.columns}


def write_execution_telemetry_from_truth_chain(
        session: Any, *, account_id: str, order_id: str,
        stamps: Optional[Dict[str, Any]],
        terminal_reason: str = "",
        identity: Optional[Dict[str, Any]] = None,
        recorded_at: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Read one durable order + linked deals and write its telemetry.

    Scoped by account_id: an order from another account reads as
    not persisted, never as another account's measurement. Never
    raises.
    """
    if not _enabled(enabled):
        return _result("disabled", "execution_telemetry_disabled")
    try:
        if not isinstance(stamps, dict) or not stamps:
            raise TelemetryError(
                "telemetry_stamps_required",
                "executor evidence stamps are required")
        if _text(stamps.get("account_id")) != _text(account_id) \
                or _text(stamps.get("order_id")) != _text(order_id):
            raise TelemetryError(
                "telemetry_stamp_identity_mismatch:order_id",
                "stamp bundle belongs to another attempt")

        from persistence.models_trades import (
            TradeDealRecord, TradeOrderRecord)

        row = (
            session.query(TradeOrderRecord)
            .filter(
                TradeOrderRecord.account_id == _text(account_id),
                TradeOrderRecord.order_id == _text(order_id))
            .first())
        if row is None:
            raise TelemetryError(
                "telemetry_order_not_persisted",
                "durable order row is not persisted yet")
        order = _row_dict(row)

        refs = {
            ref for ref in (
                _text(order.get("venue_order_ref")),
                _text(stamps.get("venue_order_ref")),
            ) if ref
        }
        deals: List[Dict[str, Any]] = []
        if refs:
            from sqlalchemy import or_

            deal_rows = (
                session.query(TradeDealRecord)
                .filter(
                    TradeDealRecord.account_id == _text(account_id),
                    or_(
                        TradeDealRecord.venue_order_ref.in_(refs),
                        TradeDealRecord.venue_position_ref.in_(refs)))
                .all())
            deals = [_row_dict(deal) for deal in deal_rows]

        resolved = identity or _resolve_identity(
            session, _text(account_id), _text(order.get("venue")))
        if not resolved:
            raise TelemetryError(
                "telemetry_identity_unresolved",
                "canonical venue identity is unresolved")
        return write_execution_telemetry(
            session, order, deals, stamps,
            venue=_text(resolved.get("venue")),
            login=_text(resolved.get("login")),
            server=_text(resolved.get("server")),
            account_alias=_text(resolved.get("account_alias")),
            terminal_reason=terminal_reason,
            recorded_at=recorded_at, enabled=True)
    except TelemetryError as exc:
        _rollback(session)
        state = "deferred" if exc.code in _DEFERRED_CODES else "refused"
        log.warning("execution telemetry writer %s: %s", state, exc.code)
        return _result(state, exc.code)
    except Exception as exc:  # noqa: BLE001 - never block a trade
        _rollback(session)
        code = "telemetry_writer_failed:%s" % type(exc).__name__
        log.warning("execution telemetry writer failed: %s", code)
        return _result("failed", code)


def write_execution_telemetry_best_effort(
        *, account_id: str, order_id: str,
        stamps: Optional[Dict[str, Any]],
        terminal_reason: str = "",
        enabled: Optional[bool] = None,
        session_factory: Optional[Callable[[], Any]] = None
        ) -> Dict[str, Any]:
    """Executor-facing entry point: own session, never raises.

    Flag off returns before the session factory is called or any
    persistence module is imported, so the execution path is
    byte-for-byte the pre-telemetry path while the flag is off.
    """
    if not _enabled(enabled):
        return _result("disabled", "execution_telemetry_disabled")
    session = None
    try:
        if session_factory is None:
            from persistence.db import make_live_session

            session_factory = make_live_session
        session = session_factory()
        return write_execution_telemetry_from_truth_chain(
            session, account_id=account_id, order_id=order_id,
            stamps=stamps, terminal_reason=terminal_reason,
            enabled=True)
    except Exception as exc:  # noqa: BLE001 - never block a trade
        _rollback(session)
        code = "telemetry_writer_failed:%s" % type(exc).__name__
        log.warning("execution telemetry writer failed: %s", code)
        return _result("failed", code)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
