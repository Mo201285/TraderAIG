"""Bind the CEX engine to the registry (integration-design §8, joint م8).

The CEX engine used to read its universe from the ``CEX_SYMBOLS`` env var
and ``settings.cex`` — a hardcoded desk, not the registry. This module is
the bind: a CEX ``AccountProfile`` (venue ``"cex"``, 7b fields) is the
engine's only config source, and the engine's active symbols are the
registry derivation — promotion-cleared CEX strategies
(``promotion_cleared_symbols(venue="cex")``) intersected with the
instruments the exchange actually lists — mapped through the explicit
``CEX_ASSET_TO_INST`` table, never by string surgery.

Gates (fail-closed):
- the profile must validate (7b rules: mode-based cleared-file rule,
  ``credentials_ref`` prefix, spot only, 24/7 session);
- a live profile binds only when the venue is ``live_armed`` — the
  design's Algo-toggle analogue (§8.5): mode live + ``CEX_LIVE_ALLOWED``
  + live keys. Live consent is a separate user tap; until it is granted
  the bind refuses with ``cex_live_consent_required`` and the engine
  never runs live;
- symbols/fees/contract are discovered from the exchange at bind time,
  never stored: an empty cleared set or an empty discovery means the
  bound engine idles with zero symbols (like the MT5 derivation);
- no secret is ever stored here: credentials travel as the profile's
  vault reference only, resolved to the venue at build time.

The engine's ``status()`` carries the binding as evidence
(``bound`` + profile + active/cleared/discovered + consent + idle), so
the loop can be inspected the same way the MT5 loop is.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from operations.account_profile import AccountProfile
from operations.cex_engine import CexLiveEngine
from research.strategy_lab.contracts import (
    CEX_ASSET_TO_INST,
    cex_asset_to_inst,
)

log = logging.getLogger(__name__)


class CexBindingError(RuntimeError):
    """A refused CEX bind. ``code`` is the closed reason code; the
    message is the human-readable detail."""

    def __init__(self, code: str, message: str,
                 reasons: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.reasons = list(reasons or [])


# ---------------------------------------------------------------------------
# Binding evidence — one row per bind, read-only
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CexBinding:
    """What the bind decided, for status/reporting. Frozen: the engine
    never mutates it after the bind."""

    profile_name: str
    venue: str
    exchange: str
    mode: str
    market_type: str
    session_mode: str
    execution_mode: str
    limits_owner: Dict[str, Any] = field(default_factory=dict)
    dd_rule: Dict[str, Any] = field(default_factory=dict)
    watch_cadence_minutes: Optional[int] = None
    cleared_file: Optional[str] = None
    cleared_file_state: str = "absent_exempt"
    cleared_assets: Tuple[str, ...] = ()
    discovered: Tuple[str, ...] = ()
    active_symbols: Tuple[str, ...] = ()
    contracts: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    fees: Dict[str, Dict[str, float]] = field(default_factory=dict)
    fees_unknown: Tuple[str, ...] = ()
    consent_required: bool = False
    consent_granted: bool = True
    live_allowed: bool = False
    venue_locked: bool = False
    idle: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "venue": self.venue,
            "exchange": self.exchange,
            "mode": self.mode,
            "market_type": self.market_type,
            "session_mode": self.session_mode,
            "execution_mode": self.execution_mode,
            "limits_owner": dict(self.limits_owner),
            "dd_rule": dict(self.dd_rule),
            "watch_cadence_minutes": self.watch_cadence_minutes,
            "cleared_file": self.cleared_file,
            "cleared_file_state": self.cleared_file_state,
            "cleared_assets": list(self.cleared_assets),
            "discovered": list(self.discovered),
            "active_symbols": list(self.active_symbols),
            "contracts": {k: dict(v) for k, v in self.contracts.items()},
            "fees": {k: dict(v) for k, v in self.fees.items()},
            "fees_unknown": list(self.fees_unknown),
            "consent_required": self.consent_required,
            "consent_granted": self.consent_granted,
            "live_allowed": self.live_allowed,
            "venue_locked": self.venue_locked,
            "idle": self.idle,
        }


# ---------------------------------------------------------------------------
# Derivation — cleared ∩ discovered, through the explicit table
# ---------------------------------------------------------------------------

def derive_cex_active_symbols(*, cleared, discovered,
                               asset_to_inst=None) -> List[str]:
    """Active CEX symbols: cleared registry assets that the exchange
    lists, as venue instrument ids, in discovery order.

    ``cleared`` is the registry's promotion-cleared CEX assets
    (``promotion_cleared_symbols(venue="cex")`` — asset ids such as
    ``"btcusdt"``); ``discovered`` is the exchange's listed instrument
    ids (``"BTC-USDT"``). The mapping is the explicit
    ``CEX_ASSET_TO_INST`` table — never string surgery, never a guess:
    an asset with no table entry is dropped, never inferred. Never
    raises: any bad input yields ``[]`` (fail-closed, idle engine)."""
    table = asset_to_inst if asset_to_inst is not None else CEX_ASSET_TO_INST
    try:
        cleared_ids = set()
        for asset in cleared or []:
            inst = table.get(str(asset or "").strip().lower())
            if inst:
                cleared_ids.add(inst)
        active: List[str] = []
        seen = set()
        for inst in discovered or []:
            inst = str(inst or "").strip()
            if inst in cleared_ids and inst not in seen:
                seen.add(inst)
                active.append(inst)
        return active
    except Exception:  # noqa: BLE001 - derivation must never raise
        return []


# ---------------------------------------------------------------------------
# Discovery — from the exchange, never from stored values
# ---------------------------------------------------------------------------

def discover_cex_instruments(venue) -> Dict[str, Dict[str, Any]]:
    """The exchange's instrument list, keyed by instrument id.

    Fail-closed: any error, a non-list reply, or an empty list yields
    ``{}`` — the bound engine then idles. Each spec carries the venue's
    own contract numbers (base/quote, min/lot/tick sizes); a size that
    cannot be parsed is ``None``, never defaulted."""
    try:
        rows = venue.fetch_instruments()
    except Exception:  # noqa: BLE001 - discovery must never raise
        log.exception("CEX instrument discovery failed")
        return {}
    if not isinstance(rows, list):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        inst = str(row.get("instId") or "").strip()
        if not inst or inst in out:
            continue
        out[inst] = {
            "base_ccy": row.get("baseCcy"),
            "quote_ccy": row.get("quoteCcy"),
            "min_sz": _to_float(row.get("minSz")),
            "tick_sz": _to_float(row.get("tickSz")),
            "lot_sz": _to_float(row.get("lotSz")),
        }
    return out


def discover_cex_fees(venue, symbols) -> Tuple[Dict[str, Dict[str, float]],
                                                Tuple[str, ...]]:
    """Maker/taker fee tier per active instrument, from the exchange.

    Returns ``(fees, unknown)``: ``fees`` maps instrument id to
    ``{"maker": float, "taker": float}``; ``unknown`` lists the
    instruments the exchange could not price (paper mode reports every
    symbol unknown — a paper account has no fee tier, and no fee is
    ever invented)."""
    fees: Dict[str, Dict[str, float]] = {}
    unknown: List[str] = []
    for sym in symbols or []:
        try:
            row = venue.fetch_trade_fee(sym)
        except Exception:  # noqa: BLE001 - one symbol must not stop discovery
            row = {"ok": False}
        if isinstance(row, dict) and row.get("ok"):
            try:
                fees[sym] = {"maker": float(row["maker"]),
                             "taker": float(row["taker"])}
            except (KeyError, TypeError, ValueError):
                unknown.append(sym)
        else:
            unknown.append(sym)
    return fees, tuple(unknown)


def _to_float(value) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Credentials — the vault reference is the only thing stored
# ---------------------------------------------------------------------------

def resolve_cex_credentials(ref: str, resolver=None) -> Dict[str, str]:
    """Resolve the three credential slots of one ``credentials_ref``.

    The ONLY place a ref becomes slot names (mirrors the vault
    ``account_slots`` single-construction-site rule): a ref of
    ``"cex.okx.demo"`` resolves ``cex.okx.demo_api_key``,
    ``cex.okx.demo_api_secret``, ``cex.okx.demo_passphrase``. The
    resolver defaults to the vault; a missing slot resolves to ``""``
    (the venue refuses, never the binding). The resolved values are
    passed to the venue constructor and never stored anywhere."""
    resolve = resolver or _vault_resolve
    return {
        "api_key": resolve(f"{ref}_api_key"),
        "api_secret": resolve(f"{ref}_api_secret"),
        "passphrase": resolve(f"{ref}_passphrase"),
    }


def _vault_resolve(slot: str) -> str:
    """The vault, lazily imported (the vault module is heavy at import
    time). Unknown slot -> "" (the vault's own contract)."""
    from core.secrets_vault import vault
    return vault.resolve(slot)


# ---------------------------------------------------------------------------
# Venue construction from the profile
# ---------------------------------------------------------------------------

def build_bound_venue(profile: AccountProfile, *, resolver=None):
    """Build the venue from a CEX profile — nothing else.

    Exchange, mode, and account id come from the profile; when the
    profile carries a ``credentials_ref``, its three slots are resolved
    (``resolve_cex_credentials``) and passed explicitly — never
    re-derived inside the venue. A paper profile carries no ref, so the
    venue is built with no keys at all. Raises ``CexBindingError`` for
    a non-CEX profile or an unsupported exchange (the profile's own
    ``validate()`` enforces the same, this is defence-in-depth)."""
    if profile.venue != "cex":
        raise CexBindingError(
            "profile_not_cex",
            f"profile {profile.name!r} is for venue {profile.venue!r}, "
            f"not 'cex'")
    if profile.exchange not in ("okx", "bybit"):
        raise CexBindingError(
            "exchange_unknown",
            f"exchange {profile.exchange!r} is not supported by the CEX "
            f"bind (okx, bybit)")
    from execution.cex.venues import build_venue
    if profile.credentials_ref:
        creds = resolve_cex_credentials(profile.credentials_ref,
                                        resolver=resolver)
        return build_venue(profile.exchange, profile.mode,
                           account_id=profile.name,
                           api_key=creds["api_key"],
                           api_secret=creds["api_secret"],
                           passphrase=creds["passphrase"])
    return build_venue(profile.exchange, profile.mode,
                       account_id=profile.name)


def bound_venue_factory(profile: AccountProfile, *, resolver=None) -> Callable:
    """A venue factory that rebuilds the profile-bound venue (key
    rotation): the gateway's ``refresh()`` calls it instead of
    rebuilding from settings, so a bound engine never falls back to
    the settings-driven venue."""
    def _factory():
        return build_bound_venue(profile, resolver=resolver)
    return _factory


# ---------------------------------------------------------------------------
# The live gate — design §8.5: live_armed is the Algo-toggle analogue
# ---------------------------------------------------------------------------

def require_cex_live_consent(profile: AccountProfile, venue) -> None:
    """Refuse live execution until live consent is granted.

    Live consent is a separate user tap; until it is granted the venue
    is not ``live_armed`` (mode live + ``CEX_LIVE_ALLOWED`` + live keys)
    and this raises ``CexBindingError("cex_live_consent_required")``.
    Paper and testnet profiles pass unconditionally — their behaviour
    is unchanged by the gate."""
    if getattr(venue, "mode", "") != "live":
        return
    if not bool(getattr(venue, "live_armed", False)):
        raise CexBindingError(
            "cex_live_consent_required",
            f"CEX live execution for profile {profile.name!r} needs live "
            f"consent: mode is live but the venue is not live_armed "
            f"(live mode + CEX_LIVE_ALLOWED + live keys)")


# ---------------------------------------------------------------------------
# The bind
# ---------------------------------------------------------------------------

def bind_cex_engine(profile: AccountProfile, *, timeframe: str = "M15",
                    venue=None, cleared=None, discovered=None,
                    instruments=None, fees=None, resolver=None,
                    **engine_kwargs) -> CexLiveEngine:
    """Bind one CEX engine to one CEX profile.

    Data flow: profile (registry) -> validate -> venue (from profile,
    keys from the ref) -> live gate (live only) -> registry clearance
    (``promotion_cleared_symbols(venue="cex")``) -> exchange discovery
    (instruments + fees) -> derivation (cleared ∩ discovered) -> a
    ``CexLiveEngine`` that carries the profile, the venue, and the
    binding evidence. ``cleared`` / ``discovered`` / ``instruments`` /
    ``fees`` / ``venue`` are injectable seams for tests and for callers
    that already hold them; when omitted they are loaded from the
    registry and the exchange at bind time.

    The bound engine's mode follows the profile: paper iff the profile
    is paper. It never reads ``CEX_SYMBOLS`` or ``settings.cex`` for
    its universe. An empty derivation binds fine and idles with zero
    symbols — that is the fail-closed state today (no CEX strategy is
    cleared yet), not an error."""
    if not isinstance(profile, AccountProfile):
        raise CexBindingError(
            "profile_not_cex",
            f"expected a CEX AccountProfile, got "
            f"{type(profile).__name__}")
    if profile.venue != "cex":
        raise CexBindingError(
            "profile_not_cex",
            f"profile {profile.name!r} is for venue {profile.venue!r}, "
            f"not 'cex'")
    result = profile.validate()
    if not result.ok:
        raise CexBindingError(
            "profile_invalid",
            f"profile {profile.name!r} does not validate: "
            f"{', '.join(result.codes())}",
            reasons=list(result.codes()))
    venue = venue or build_bound_venue(profile, resolver=resolver)
    if (profile.mode or "").lower() == "live":
        require_cex_live_consent(profile, venue)
    if cleared is None:
        cleared = _load_cleared_cex_assets()
    if instruments is None:
        instruments = discover_cex_instruments(venue)
    discovered_ids = (tuple(discovered) if discovered is not None
                      else tuple(instruments.keys()))
    active = derive_cex_active_symbols(
        cleared=cleared, discovered=discovered_ids,
        asset_to_inst=cex_asset_to_inst(profile.exchange or ""))
    contracts = {inst: instruments[inst] for inst in active
                 if inst in instruments}
    if fees is None:
        fees, fees_unknown = discover_cex_fees(venue, active)
    else:
        fees_unknown = tuple(sym for sym in active if sym not in fees)
    binding = CexBinding(
        profile_name=profile.name,
        venue=profile.venue,
        exchange=profile.exchange,
        mode=profile.mode,
        market_type=profile.market_type,
        session_mode=(profile.session or {}).get("mode", ""),
        execution_mode=profile.execution_mode,
        limits_owner=dict(profile.limits_owner or {}),
        dd_rule=dict(profile.effective_dd_rule() or {}),
        watch_cadence_minutes=profile.effective_watch_cadence(),
        cleared_file=profile.cleared_file,
        cleared_file_state=("present" if profile.cleared_file
                            else "absent_exempt"),
        cleared_assets=tuple(str(c) for c in (cleared or [])),
        discovered=discovered_ids,
        active_symbols=tuple(active),
        contracts=contracts,
        fees=dict(fees),
        fees_unknown=fees_unknown,
        consent_required=(profile.mode == "live"),
        consent_granted=(profile.mode != "live"
                         or bool(getattr(venue, "live_armed", False))),
        live_allowed=bool(getattr(venue, "live_allowed", False)),
        venue_locked=bool(getattr(venue, "locked", False)),
        idle=len(active) == 0,
    )
    engine = CexLiveEngine(
        symbols=list(active),
        timeframe=timeframe,
        venue=venue,
        profile=profile,
        paper=(profile.mode == "paper"),
        account_id=profile.name,
        venue_factory=bound_venue_factory(profile, resolver=resolver),
        **engine_kwargs,
    )
    engine._binding = binding
    return engine


def _load_cleared_cex_assets() -> List[str]:
    """Registry clearance for the CEX leg. Lazy import: live_engine is
    heavy and the derivation tests never need it. Returns [] on any
    failure (fail-closed, idle engine)."""
    try:
        from operations.live_engine import promotion_cleared_symbols
        return promotion_cleared_symbols(venue="cex")
    except Exception:  # noqa: BLE001 - registry failure means idle, not crash
        log.exception("CEX cleared-asset load failed; binding idles")
        return []
