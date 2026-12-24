"""Account-scoped MT5 reads and position management over an account worker."""
from __future__ import annotations

import math
import threading
from typing import Any, Dict, List, Optional

from core.contracts import Candle, TradeDirection
from core.market_plane import MarketPlaneScope
from core.state import AccountState, CanonicalState, MarketState, PositionState
from execution.worker_client import (
    WorkerClient,
    WorkerEndpoint,
    WorkerError,
    endpoint_for,
)


def _finite(value: Any, field: str, *, required: bool = True) -> float:
    if value is None or value == "":
        if required:
            raise WorkerError(f"worker omitted {field}")
        return 0.0
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise WorkerError(f"worker returned invalid {field}") from None
    if not math.isfinite(result):
        raise WorkerError(f"worker returned non-finite {field}")
    return result


class RemoteAccountAdapter:
    """A read/management adapter bound to exactly one recorded worker."""

    def __init__(self, account_id: str, *, login: str, server: str,
                 state_ref: CanonicalState, plane: MarketPlaneScope,
                 owner_user_id: str = "", ledger_ref: Any = None,
                 endpoint_resolver=endpoint_for) -> None:
        self._account_id = str(account_id or "").strip()
        if not self._account_id:
            raise ValueError("account_id is required")
        self._login = str(login or "").strip()
        self._server = str(server or "").strip()
        self._state = state_ref
        self._plane = plane
        self._owner_user_id = str(owner_user_id or "")
        self._ledger = ledger_ref
        self._endpoint_resolver = endpoint_resolver
        self._endpoint: Optional[WorkerEndpoint] = None
        self._connected = False
        self._trade_allowed: Optional[bool] = None
        self._last_error = ""
        self._last_health: Dict[str, Any] = {}
        self._history_lock = threading.Lock()

    def account_id(self) -> str:
        return self._account_id

    @property
    def connected(self) -> bool:
        return self._connected

    def _client(self) -> WorkerClient:
        endpoint = self._endpoint_resolver(self._account_id)
        if endpoint is None:
            self._connected = False
            raise WorkerError(
                f"no account worker is recorded for {self._account_id}")
        if endpoint.account_id != self._account_id:
            self._connected = False
            raise WorkerError("worker endpoint account does not match this desk")
        self._endpoint = endpoint
        return WorkerClient(endpoint)

    def connect(self) -> bool:
        try:
            client = self._client()
            health = client.health()
        except WorkerError as exc:
            self._last_error = str(exc)
            self._connected = False
            return False
        if health.get("account_id") != self._account_id or \
                health.get("attached") is not True:
            self._last_error = (
                "worker health does not prove an attached terminal for "
                f"account {self._account_id}")
            self._connected = False
            self._last_health = health
            return False
        self._last_health = health
        self._last_error = ""
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._connected = False

    def status(self) -> Dict[str, Any]:
        try:
            health = self._client().health()
            matches = health.get("account_id") == self._account_id
            connected = health.get("attached") is True and matches
            self._last_health = health
            if not connected:
                self._last_error = "worker is not attached to the registered account"
            else:
                self._last_error = ""
            self._connected = connected
        except WorkerError as exc:
            connected = False
            self._last_error = str(exc)
        return {
            "account_id": self._account_id,
            "connected": connected,
            "trade_allowed": self._trade_allowed,
            "worker": dict(self._last_health),
            "last_error": self._last_error or None,
        }

    def sync_account(self) -> AccountState:
        payload = self._client().account()
        self._require_account_payload(payload)
        data = payload.get("account")
        if not isinstance(data, dict):
            raise WorkerError("worker account response is missing account data")
        login = str(data.get("login") or "").strip()
        server = str(data.get("server") or "").strip()
        if login != self._login or server != self._server:
            raise WorkerError(
                "worker terminal identity differs from the registered account")
        try:
            login_number = int(login)
        except (TypeError, ValueError):
            raise WorkerError("worker returned an invalid account login") from None
        if login_number <= 0:
            raise WorkerError("worker returned an invalid account login")
        account = AccountState(
            login=login_number,
            broker=str(data.get("broker") or ""),
            balance=_finite(data.get("balance"), "balance"),
            equity=_finite(data.get("equity"), "equity"),
            margin=_finite(data.get("margin"), "margin"),
            free_margin=_finite(data.get("free_margin"), "free_margin"),
            leverage=int(_finite(data.get("leverage"), "leverage")),
            currency=str(data.get("currency") or ""),
            server=server,
            status="connected",
        )
        self._trade_allowed = payload.get("trade_allowed")
        self._state.set_account(account)
        self._connected = True
        self._last_error = ""
        return account

    def sync_market(self, symbol: str) -> Optional[MarketState]:
        symbol = str(symbol or "").strip().upper()
        payload = self._client().quotes([symbol])
        self._require_account_payload(payload)
        rows = payload.get("quotes")
        if not isinstance(rows, list):
            raise WorkerError("worker quote response is missing quotes")
        row = next((item for item in rows
                    if isinstance(item, dict)
                    and str(item.get("symbol") or "").strip().upper() == symbol),
                   None)
        if row is None:
            raise WorkerError(f"worker returned no quote for {symbol}")
        bid = _finite(row.get("bid"), "bid")
        ask = _finite(row.get("ask"), "ask")
        tick_time = _finite(row.get("last_tick_time"), "last_tick_time")
        if bid <= 0 or ask < bid or tick_time <= 0:
            raise WorkerError(f"worker returned an unusable quote for {symbol}")
        reported_price = _finite(row.get("last_price"), "last_price",
                                 required=False)
        quote = MarketState(
            symbol=symbol,
            bid=bid,
            ask=ask,
            spread=_finite(row.get("spread"), "spread", required=False)
            or ask - bid,
            last_price=reported_price or (bid + ask) / 2.0,
            last_tick_time=tick_time,
            tick_size=_finite(row.get("tick_size"), "tick_size", required=False),
            tick_value=_finite(row.get("tick_value"), "tick_value", required=False),
            contract_size=_finite(row.get("contract_size"), "contract_size",
                                  required=False),
            volume_min=_finite(row.get("volume_min"), "volume_min",
                               required=False),
            volume_step=_finite(row.get("volume_step"), "volume_step",
                                required=False),
            volume_max=_finite(row.get("volume_max"), "volume_max",
                               required=False),
        )
        self._state.upsert_market(quote)
        self._plane.publish_quote(quote, source="mt5", mirror_state=False)
        return quote

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300) -> List[Candle]:
        symbol = str(symbol or "").strip().upper()
        payload = self._client().candles(symbol, timeframe, count)
        self._require_account_payload(payload)
        if str(payload.get("symbol") or "").strip().upper() != symbol:
            raise WorkerError("worker candle response symbol does not match request")
        rows = payload.get("candles")
        if not isinstance(rows, list) or not rows:
            raise WorkerError(
                f"worker returned no candles for {symbol} {timeframe}")
        result: List[Candle] = []
        for row in rows:
            if not isinstance(row, dict):
                raise WorkerError("worker returned a malformed candle")
            if str(row.get("symbol") or "").strip().upper() != symbol:
                raise WorkerError("worker candle symbol does not match request")
            result.append(Candle(
                symbol=symbol,
                timeframe=str(row.get("timeframe") or timeframe),
                time=_finite(row.get("time"), "candle time"),
                open=_finite(row.get("open"), "candle open"),
                high=_finite(row.get("high"), "candle high"),
                low=_finite(row.get("low"), "candle low"),
                close=_finite(row.get("close"), "candle close"),
                volume=_finite(row.get("volume"), "candle volume",
                               required=False),
                tick_volume=_finite(row.get("tick_volume"), "tick volume",
                                    required=False),
            ))
        return result

    def sync_positions(self) -> List[PositionState]:
        payload = self._client().positions()
        self._require_account_payload(payload)
        rows = payload.get("positions")
        if not isinstance(rows, list):
            raise WorkerError("worker positions response is missing positions")
        remote: Dict[str, PositionState] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise WorkerError("worker returned a malformed position")
            position_id = str(row.get("position_id") or "").strip()
            symbol = str(row.get("symbol") or "").strip().upper()
            if not position_id or not symbol:
                raise WorkerError("worker position is missing its id or symbol")
            try:
                direction = TradeDirection(
                    str(row.get("direction") or "").split(".")[-1].lower())
            except ValueError:
                raise WorkerError(
                    f"worker returned an invalid direction for {position_id}") \
                    from None
            old = self._state.get_position(position_id)
            pos = PositionState(
                position_id=position_id,
                symbol=symbol,
                direction=direction,
                volume=_finite(row.get("volume"), "position volume"),
                entry_price=_finite(row.get("entry_price"), "entry_price"),
                current_price=_finite(row.get("current_price"), "current_price"),
                sl=_finite(row.get("sl"), "stop loss", required=False) or None,
                tp=_finite(row.get("tp"), "take profit", required=False) or None,
                open_time=_finite(row.get("open_time"), "open_time",
                                  required=False),
                unrealized_pnl=_finite(row.get("unrealized_pnl"),
                                       "unrealized_pnl", required=False),
                realized_pnl=old.realized_pnl if old else
                _finite(row.get("realized_pnl"), "realized_pnl",
                        required=False),
                swap=_finite(row.get("swap"), "swap", required=False),
                account_id=self._account_id,
                venue="mt5",
                venue_position_ref=str(
                    row.get("venue_position_ref") or position_id),
                initial_volume=old.initial_volume if old else _finite(
                    row.get("volume"), "position volume"),
            )
            strategy_id = row.get("strategy_id")
            if strategy_id:
                pos.strategy_id = str(strategy_id)
            remote[position_id] = pos
            if old is None:
                self._state.add_position(pos)
            else:
                self._state.update_position(pos)

        for local in self._state.open_positions():
            if local.account_id == self._account_id \
                    and local.position_id not in remote:
                self._state.close_position(local.position_id,
                                           local.current_price)
        return list(remote.values())

    def sync_history(self, days: int = 7) -> List[Dict[str, Any]]:
        try:
            parsed_days = int(days)
        except (TypeError, ValueError):
            raise WorkerError(
                "history days must be between 1 and 10000") from None
        if isinstance(days, bool) or not 1 <= parsed_days <= 10000:
            raise WorkerError("history days must be between 1 and 10000")
        payload = self._client().history(parsed_days)
        self._require_account_payload(payload)
        rows = payload.get("records")
        if not isinstance(rows, list):
            raise WorkerError("worker history response is missing records")

        from learning.experience import ErrorType, ExperienceRecord, ledger

        target = self._ledger or ledger
        imported: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                raise WorkerError("worker returned a malformed experience record")
            source_id = str(row.get("record_id") or "").strip()
            if not source_id:
                raise WorkerError("worker experience is missing its record id")
            metadata = row.get("metadata")
            if not isinstance(metadata, dict) \
                    or metadata.get("account_id") != self._account_id:
                raise WorkerError(
                    "worker experience account does not match this desk")
            actual_result = row.get("actual_result")
            if actual_result is not None and not isinstance(actual_result, dict):
                raise WorkerError("worker returned an invalid experience result")
            classification = row.get("error_classification")
            try:
                error_classification = (
                    ErrorType(str(classification)) if classification else None)
            except ValueError:
                raise WorkerError(
                    "worker returned an invalid experience classification") \
                    from None
            lessons = row.get("lessons", [])
            if not isinstance(lessons, list) or not all(
                    isinstance(item, str) for item in lessons):
                raise WorkerError("worker returned invalid experience lessons")
            record = ExperienceRecord(
                record_id=f"account:{self._account_id}:{source_id}",
                decision_id=str(row.get("decision_id") or source_id),
                timestamp=_finite(row.get("timestamp"), "experience timestamp"),
                thesis_id=(str(row["thesis_id"]) if row.get("thesis_id") else None),
                candidate_id=(
                    str(row["candidate_id"]) if row.get("candidate_id") else None),
                actual_result=actual_result,
                slippage=_finite(row.get("slippage"), "experience slippage",
                                 required=False),
                fees=_finite(row.get("fees"), "experience fees",
                             required=False),
                delay_ms=_finite(row.get("delay_ms"), "experience delay",
                                 required=False),
                error_classification=error_classification,
                lessons=list(lessons),
                metadata={**metadata, "account_id": self._account_id},
                owner_user_id=self._owner_user_id,
            )
            with self._history_lock:
                target.record(record)
                if target is not ledger:
                    ledger.record(record)
            imported.append({**record.as_dict(), "metadata": dict(record.metadata)})
        return imported

    def modify_position(self, position_id: str, *,
                        new_sl: Optional[float] = None,
                        new_tp: Optional[float] = None) -> bool:
        result = self._client().modify_position(
            position_id, new_sl=new_sl, new_tp=new_tp)
        self._require_account_payload(result)
        self.sync_positions()
        return True

    def close_position(self, position_id: str,
                       _price: Optional[float] = None) -> bool:
        result = self._client().close_position(position_id)
        self._require_account_payload(result)
        self.sync_positions()
        return True

    def close_partial(self, position_id: str, volume: float,
                      condition_price: Optional[float] = None,
                      condition_source: str = "") -> bool:
        result = self._client().close_partial(
            position_id, volume, condition_price=condition_price,
            condition_source=condition_source)
        self._require_account_payload(result)
        self.sync_positions()
        return True

    def _require_account_payload(self, payload: Dict[str, Any]) -> None:
        if payload.get("ok") is not True:
            raise WorkerError(str(payload.get("error")
                                  or "worker request failed"))
        if payload.get("account_id") != self._account_id:
            raise WorkerError("worker response account does not match this desk")

