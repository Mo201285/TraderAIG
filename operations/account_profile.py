"""Account Profile — the loop's single config source.

Integration-design step 7 (design §2/§5 joint m5, §6 step 7): the
loop is identical for every account; the only variable is the
Account Profile. A new account (Wednesday, January, the ten users)
joins by a config change, not a build. The loop reads the profile
and verifies it (login, server, offered symbols) before any action
— the evaluator's dynamic pattern, extended to the whole loop.

Exactly the §2 fields, plus the CEX extension fields of design
§8.2 (step 7b): venue; server + login; symbols_offered (DISCOVERED
from the terminal/venue, never stored); execution_mode;
limits_provider; limits_owner; dd_rule (DERIVED from the two limits
— never stored, so it cannot drift from them); sizing_base;
cleared_file; session; competition_id; and, for a CEX profile,
exchange; mode; credentials_ref (a Secure Vault slot reference
only — never a secret); market_type; symbols (DISCOVERED from the
exchange, never stored); fees and contract (READ from the exchange,
never stored); watch_cadence (DERIVED from execution_mode — never
stored). The registry key (``name``) is the profile's identity in
the registry file, not a §2 field. A CEX profile carries venue
"cex": it has no MT5 server or login (both must be null — the
exchange account is identified by credentials_ref), its session is
24/7 with no windows, and its cleared file is required unless the
mode is paper (paper never touches the network).

Fail-closed rules, each with a named reason code (see
``ValidationResult``): a missing or still-placeholder login refuses
validation AND live verification (the Wednesday login comes from
the Hub on the day — it is never invented); an unknown venue or
execution mode refuses; owner limits must be stated and inside the
standing caps (1% per trade / 3% daily / 10% trailing DD — a
profile may be stricter, never looser); a cleared file must be the
venue's own (its venue/server must match the profile, or the file
is refused — a null cleared file is allowed ONLY for a
monitoring-only advisory profile); a malformed session window
refuses. Unknown provider limits are NOT a refusal: they are
recorded in ``unknowns`` and the derived dd_rule falls back to the
owner trailing 10% with the provider side marked unknown — a profile
with unknown provider limits ships in exactly that state.

No live trading here: no orders, no Host/backend changes, no DB
rows (profiles are config, not persistence — there is no
migration). The live check is read-only and path-only, copied from
the FundedNext evaluator: the terminal is attached by path, the
login/server are verified against the profile, and the offered
symbols are discovered with ``symbols_get()``. The check never
receives a password and can never log in as another account. A CEX
profile refuses the terminal check outright
(``verify_wrong_venue``) — exchange verification (balances and
instruments via the venue adapter) is a later step (m8/m10), not
this one.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "DEFAULT_SIZING_BASE",
    "CEX_MARKET_TYPES",
    "CEX_MODES",
    "EXECUTION_MODES",
    "KNOWN_CEX_EXCHANGES",
    "KNOWN_VENUES",
    "LOGIN_PLACEHOLDER",
    "OWNER_LIMITS",
    "PROFILE_FIELDS",
    "SESSION_MODES",
    "AccountProfile",
    "LiveCheck",
    "ProfileError",
    "Reason",
    "ValidationResult",
    "effective_dd_rule",
    "effective_watch_cadence_minutes",
    "is_placeholder_login",
    "list_profiles",
    "load_profile",
    "load_registry",
    "main",
    "verify_against_terminal",
]

# ---------------------------------------------------------------------------
# Constants — the design's fixed vocabulary
# ---------------------------------------------------------------------------

#: Venues the loop can verify today. Grounded in the live cleared
#: files, not in the design table alone: the FundedNext cleared file
#: and its evaluator config both say venue "mt5" (the terminal), and
#: the FundingPips cleared file says venue "match-trader". Design
#: §2's "fundednext-mcp" names the MCP data channel, not a terminal
#: venue — no live file carries it, so it is NOT accepted here; a
#: distinct fundednext-mcp venue would be a schema addition. "cex"
#: (step 7b, design §8.2) is the CEX venue: no MT5 server or login,
#: session 24/7, exchange named by the CEX fields below.
KNOWN_VENUES = ("mt5", "match-trader", "cex")

#: Execution modes (design §2): "auto" (MT5 engine) or "advisory"
#: (manual execution, recommendations only).
EXECUTION_MODES = ("auto", "advisory")

#: Session modes (design §2): "monitoring-only" (no trading, empty
#: allow-list) or "trading".
SESSION_MODES = ("monitoring-only", "trading")

#: CEX exchanges (design §8.2, step 7b): OKX first, Bybit second
#: (2026-12-19, Mohamed: prepare demo + live). Each accepted
#: exchange has its own adapter with history candles, instrument
#: discovery and fee reads. Binance remains unaccepted here.
KNOWN_CEX_EXCHANGES = ("okx", "bybit")

#: CEX modes (design §8.2; the VenueAdapter.PAPER/TESTNET/LIVE
#: vocabulary in execution/cex/venues.py): "paper" never touches
#: the network (the _guard_order gate); "testnet" is the demo
#: environment (OKX simulated trading / Bybit testnet, demo keys
#: only); "live" needs
#: the live_armed gate plus live consent — a separate user tap.
CEX_MODES = ("paper", "testnet", "live")

#: CEX market types (design §8.2): "spot" today — the OKX market
#: order is tdMode "cash", so no funding and no liquidation.
#: "perp" is a later fork (funding, liquidation, margin) and is
#: refused as unsupported, not as unknown.
CEX_MARKET_TYPES = ("spot",)

#: Watch cadence in minutes, by execution mode (design §8.2/§8.3):
#: a live (auto) account is watched every 10 minutes, an advisory
#: account every 30 — the same rhythm as the MT5 live accounts.
WATCH_CADENCE_MINUTES = {"auto": 10, "advisory": 30}

#: The login placeholder the Wednesday checklist uses until the Hub
#: supplies the account number on the day. Any login containing
#: angle brackets is an unfilled template token, not an account.
LOGIN_PLACEHOLDER = "<login>"

#: The standing owner limits (MEMORY.md, design §2): 1% per trade /
#: 3% daily / 10% trailing drawdown from the equity peak. A profile
#: states them explicitly — they are never defaulted in silently —
#: and may be stricter, never looser.
OWNER_LIMITS: Dict[str, float] = {
    "per_trade_pct": 1.0,
    "daily_pct": 3.0,
    "trailing_dd_pct": 10.0,
}
OWNER_PER_TRADE_CAP_PCT = 1.0
OWNER_DAILY_CAP_PCT = 3.0
OWNER_TRAILING_CAP_PCT = 10.0

#: Sizing base (design §2): current equity, compounding, 6% nominal
#: cap, 1% risk per trade.
DEFAULT_SIZING_BASE: Dict[str, Any] = {
    "basis": "equity",
    "risk_per_trade_pct": 1.0,
    "nominal_cap_pct": 6.0,
}

#: The §2 fields, in the design table's order, plus the §8.2 CEX
#: extension fields in that table's order. "dd_rule" is among them
#: but is DERIVED (see AccountProfile.effective_dd_rule), and
#: "symbols_offered" is among them but is DISCOVERED (see validate):
#: both are in the schema, neither is stored as a fact in the file.
#: "watch_cadence" is the same shape as "dd_rule": in the schema,
#: derived from execution_mode, never stored.
PROFILE_FIELDS = (
    "venue",
    "server",
    "login",
    "symbols_offered",
    "execution_mode",
    "limits_provider",
    "limits_owner",
    "dd_rule",
    "sizing_base",
    "cleared_file",
    "session",
    "competition_id",
    "exchange",
    "mode",
    "credentials_ref",
    "market_type",
    "symbols",
    "fees",
    "contract",
    "watch_cadence",
    "institutional_balance",
    "trading_windows",
)

#: Fields a profile file must carry are judged by validate(), not
#: by the loader — a missing key loads as None so the refusal
#: carries a named reason (e.g. limits_owner_missing) instead of a
#: loader exception.
REGISTRY_VERSION = 1
DEFAULT_REGISTRY_PATH = (
    Path(__file__).resolve().parents[1] / "config" / "account_profiles.json"
)


class ProfileError(ValueError):
    """The registry/profile file itself is unreadable, corrupt, or
    structurally wrong (unknown field, stored dd_rule, unsupported
    version). A file that loads but fails the rules is NOT an error
    — it is a ValidationResult with named reasons."""


@dataclass(frozen=True)
class Reason:
    """One named fail-closed refusal, with the human-readable why."""

    code: str
    message: str


@dataclass(frozen=True)
class ValidationResult:
    """The outcome of AccountProfile.validate().

    ``ok`` is False iff ``reasons`` is non-empty. ``unknowns`` are
    facts the profile honestly does not establish (today: provider
    limits when they are null) — recorded, never guessed, and never
    a refusal on their own.
    """

    ok: bool
    reasons: Tuple[Reason, ...] = ()
    unknowns: Tuple[str, ...] = ()

    def codes(self) -> Tuple[str, ...]:
        """Just the reason codes, in validation order."""
        return tuple(r.code for r in self.reasons)


@dataclass(frozen=True)
class LiveCheck:
    """The outcome of verify_against_terminal().

    ``discovered_symbols`` is the terminal's own offered universe
    for this login (upper-cased names from symbols_get()), present
    only when the check passed. It is NEVER written back into the
    profile — symbols are discovered, not stored.
    """

    ok: bool
    reasons: Tuple[Reason, ...] = ()
    login: Optional[str] = None
    server: Optional[str] = None
    terminal_path: Optional[str] = None
    discovered_symbols: Tuple[str, ...] = ()

    def codes(self) -> Tuple[str, ...]:
        """Just the reason codes, in check order."""
        return tuple(r.code for r in self.reasons)


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------

def is_placeholder_login(value: Any) -> bool:
    """True when a login is not a real account number: missing,
    blank, the checklist placeholder, or any unfilled template
    token (angle brackets)."""
    if value is None:
        return True
    text = str(value).strip()
    if not text:
        return True
    if "<" in text or ">" in text:
        return True
    return False


def _norm_server(server: Any) -> str:
    """Server names differ in spacing between sources (the portal
    and the cleared file write "FundedNext-Server3", the terminal
    reports "FundedNext-Server 3"). Whitespace is not identity —
    compare without it. Copied from the FundedNext evaluator."""
    return "".join(str(server or "").split())


def _opt_pct(value: Any) -> Optional[float]:
    """A percentage as a float, or None when it is not a number.
    Booleans are not numbers here (True is not 1%)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _parse_iso(value: Any) -> Optional[datetime]:
    """An ISO-8601 timestamp as an aware UTC datetime, or None when
    it does not parse. Naive stamps are read as UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


_VAULT_SLOT_RE = re.compile(r"^[a-z][a-z0-9]*(?:\.[a-z0-9_]+)+$")


def _is_vault_slot_ref(value: Any) -> bool:
    """True when a credentials_ref is a Secure Vault slot reference
    — a dotted lowercase path such as "cex.okx.demo" — and not a
    raw secret. The reference names the credential SET (the slot
    prefix); the venue resolves "<ref>_api_key",
    "<ref>_api_secret" and "<ref>_passphrase" from it, exactly the
    slots OKXVenue already reads (cex.okx.demo_api_key and friends
    in execution/cex/venues.py). A raw key, secret or passphrase
    has no dotted shape (long mixed-case base64, dashes, spaces)
    and is refused as not-a-reference."""
    if not isinstance(value, str):
        return False
    return bool(_VAULT_SLOT_RE.match(value.strip()))


def _slot_is_demo_set(ref: str, exchange: str = "okx") -> bool:
    """True when a slot reference names that exchange's demo
    credential set: exactly "cex.<exchange>.demo" or a sub-slot
    beneath it. The dot boundary matters: "cex.okx.demolition"
    is not the demo set, and another exchange's demo set never
    backs this exchange's profile."""
    base = f"cex.{str(exchange or '').strip().lower()}.demo"
    return ref == base or ref.startswith(base + ".")


def _slot_is_live_set(ref: str, exchange: str = "okx") -> bool:
    """True when a slot reference names that exchange's live
    credential set: exactly "cex.<exchange>" or a sub-slot
    beneath it — and never the demo set."""
    if _slot_is_demo_set(ref, exchange):
        return False
    base = f"cex.{str(exchange or '').strip().lower()}"
    return ref == base or ref.startswith(base + ".")


def effective_dd_rule(
    limits_provider: Optional[Dict[str, Any]],
    limits_owner: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """The effective drawdown rule (design §2): the stricter of the
    provider's fixed overall drawdown and the owner's trailing
    drawdown. A trailing rule is at least as strict as a fixed rule
    at the same percentage (it ratchets with the equity peak), so on
    a tie the owner's trailing rule wins. Provider limits unknown
    (provider limits unknown) means the rule is the owner trailing 10%
    with the provider side marked unknown — stated, not guessed."""
    owner_trailing = _opt_pct((limits_owner or {}).get("trailing_dd_pct"))
    if owner_trailing is None:
        owner_trailing = OWNER_TRAILING_CAP_PCT
    provider_overall = None
    if isinstance(limits_provider, dict):
        provider_overall = _opt_pct(limits_provider.get("overall_pct"))
    if provider_overall is None:
        return {
            "kind": "trailing",
            "pct": owner_trailing,
            "basis": "owner",
            "provider": "unknown",
        }
    if provider_overall < owner_trailing:
        return {
            "kind": "fixed",
            "pct": provider_overall,
            "basis": "provider",
            "provider": provider_overall,
        }
    return {
        "kind": "trailing",
        "pct": owner_trailing,
        "basis": "owner",
        "provider": provider_overall,
    }


def effective_watch_cadence_minutes(
    execution_mode: Optional[str],
) -> Optional[int]:
    """The §8.2 watch cadence in minutes, derived from
    execution_mode at read time: a live (auto) account is watched
    every 10 minutes, an advisory account every 30 — the same
    rhythm as the MT5 live accounts (design §8.2/§8.3). An unknown
    mode has no cadence (None); validate() refuses the mode itself.
    The cadence is never stored: a stored copy would be a second
    source of truth, exactly like dd_rule."""
    return WATCH_CADENCE_MINUTES.get(execution_mode or "")


# ---------------------------------------------------------------------------
# The profile
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AccountProfile:
    """One account's §2 profile. The loop is identical for every
    account; this is the only variable.

    ``name`` is the registry key (e.g. "okx-demo"), not
    a §2 field. ``login`` may hold the placeholder in the stored
    file — validation and the live check refuse it, the loader does
    not (a profile awaiting its Hub number is a legitimate stored
    state, not a corrupt file). ``symbols_offered`` must be None in
    the stored file: offered symbols are discovered from the
    terminal at verify time, never read from config.

    A CEX profile (venue "cex") carries no server or login — both
    must be None, the exchange account is identified by
    ``credentials_ref`` — and its session is 24/7 with no windows.
    ``symbols`` must be None in the stored file, like
    ``symbols_offered``: exchange instrument identifiers are
    discovered from the exchange (the explicit CEX_ASSETS mapping),
    never stored. ``fees`` and ``contract`` must be None too: both
    are read from the exchange, never assumed.
    """

    name: str
    venue: Optional[str] = None
    server: Optional[str] = None
    login: Optional[str] = None
    symbols_offered: Optional[Tuple[str, ...]] = None
    execution_mode: Optional[str] = None
    limits_provider: Optional[Dict[str, Any]] = None
    limits_owner: Optional[Dict[str, Any]] = None
    sizing_base: Optional[Dict[str, Any]] = None
    cleared_file: Optional[str] = None
    session: Optional[Dict[str, Any]] = None
    competition_id: Optional[int] = None
    # CEX extension fields (design §8.2, step 7b). All default to
    # None: an MT5/match-trader profile carries none of them, and a
    # CEX profile states the ones that apply — exchange, mode,
    # credentials_ref, market_type — while symbols, fees and
    # contract stay None (discovered/read from the exchange, never
    # stored). watch_cadence is derived, not a field (see
    # effective_watch_cadence).
    exchange: Optional[str] = None
    mode: Optional[str] = None
    credentials_ref: Optional[str] = None
    market_type: Optional[str] = None
    symbols: Optional[Tuple[str, ...]] = None
    fees: Optional[Dict[str, Any]] = None
    contract: Optional[Dict[str, Any]] = None
    trading_windows: Optional[Dict[str, Any]] = None

    # -- derived reads -------------------------------------------------

    def effective_dd_rule(self) -> Dict[str, Any]:
        """The §2 dd_rule, derived from the two limits at read time
        — never stored, so it cannot drift from them."""
        return effective_dd_rule(self.limits_provider, self.limits_owner)

    def effective_watch_cadence(self) -> Optional[int]:
        """The §8.2 watch cadence in minutes, derived from
        execution_mode at read time — never stored, so it cannot
        drift from the mode."""
        return effective_watch_cadence_minutes(self.execution_mode)

    def institutional_balance(self) -> Dict[str, Any]:
        """The unified institutional-balance shadow attachment,
        derived from venue/execution facts at read time -- never
        stored, so every existing and future profile carries the
        approach by construction with no copy to drift or opt out.
        Shadow/propose-only: it changes no live size or decision."""
        from operations.institutional_balance import (
            attachment_for_account,
        )

        return attachment_for_account(
            venue=self.venue, execution_mode=self.execution_mode)

    def effective_trading_windows(self) -> Dict[str, Any]:
        """Dynamic per-account news/weekend toggles (shadow-first).

        Absent stored settings use the approved defaults: news guard
        on (5m before/after), weekend guard off. Stored settings are
        validated by risk.trading_windows; invalid values raise there
        and are named by validate().
        """
        from risk.trading_windows import TradingWindowsSettings
        return TradingWindowsSettings.from_dict(self.trading_windows).as_dict()

    @property
    def is_monitoring_only(self) -> bool:
        """True when the session mode is monitoring-only."""
        if not isinstance(self.session, dict):
            return False
        return self.session.get("mode") == "monitoring-only"

    # -- serialisation -------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """The §2 fields in the design table's order, with the
        derived dd_rule included for readers, plus the §8.2 CEX
        fields in that table's order (with the derived
        watch_cadence). ``login`` is emitted as stored — a
        placeholder stays a placeholder until the Hub supplies the
        number and the file is updated."""
        return {
            "venue": self.venue,
            "server": self.server,
            "login": self.login,
            "symbols_offered": (
                list(self.symbols_offered)
                if self.symbols_offered is not None else None
            ),
            "execution_mode": self.execution_mode,
            "limits_provider": self.limits_provider,
            "limits_owner": self.limits_owner,
            "dd_rule": self.effective_dd_rule(),
            "sizing_base": self.sizing_base,
            "cleared_file": self.cleared_file,
            "session": self.session,
            "competition_id": self.competition_id,
            "exchange": self.exchange,
            "mode": self.mode,
            "credentials_ref": self.credentials_ref,
            "market_type": self.market_type,
            "symbols": (
                list(self.symbols)
                if self.symbols is not None else None
            ),
            "fees": self.fees,
            "contract": self.contract,
            "watch_cadence": self.effective_watch_cadence(),
            "institutional_balance": self.institutional_balance(),
            "trading_windows": self.effective_trading_windows(),
        }

    @classmethod
    def from_dict(cls, data: Any, name: str) -> "AccountProfile":
        """Build a profile from a registry entry. Structural
        problems raise ProfileError (the file is wrong); value
        problems do not raise — validate() names them as reasons.
        A stored ``dd_rule`` is refused: the rule is derived from
        the limits, and a stored copy would be a second source of
        truth. A stored ``watch_cadence`` is refused for the same
        reason: it is derived from execution_mode. An unknown field
        is refused: it is usually a mistyped field name."""
        if not isinstance(data, dict):
            raise ProfileError(
                f"profile {name!r} is not an object")
        unknown = sorted(set(data) - set(PROFILE_FIELDS))
        if unknown:
            raise ProfileError(
                f"profile {name!r} has unknown field(s): {unknown} — "
                f"known fields are {list(PROFILE_FIELDS)}")
        if "dd_rule" in data:
            raise ProfileError(
                f"profile {name!r} stores 'dd_rule': the drawdown rule "
                f"is derived from limits_provider + limits_owner at "
                f"read time and must not be stored")
        if "watch_cadence" in data:
            raise ProfileError(
                f"profile {name!r} stores 'watch_cadence': the watch "
                f"cadence is derived from execution_mode at read "
                f"time and must not be stored")
        if "institutional_balance" in data:
            raise ProfileError(
                f"profile {name!r} stores 'institutional_balance': "
                f"the unified shadow attachment is derived from "
                f"venue/execution facts at read time and must not "
                f"be stored")
        symbols = data.get("symbols_offered")
        if symbols is not None and not isinstance(symbols, (list, tuple)):
            raise ProfileError(
                f"profile {name!r}: 'symbols_offered' must be a list or "
                f"null, not {type(symbols).__name__}")
        cex_symbols = data.get("symbols")
        if cex_symbols is not None and not isinstance(
                cex_symbols, (list, tuple)):
            raise ProfileError(
                f"profile {name!r}: 'symbols' must be a list or null, "
                f"not {type(cex_symbols).__name__}")
        return cls(
            name=name,
            venue=data.get("venue"),
            server=data.get("server"),
            login=data.get("login"),
            symbols_offered=(
                tuple(str(s) for s in symbols)
                if symbols is not None else None
            ),
            execution_mode=data.get("execution_mode"),
            limits_provider=data.get("limits_provider"),
            limits_owner=data.get("limits_owner"),
            sizing_base=data.get("sizing_base"),
            cleared_file=data.get("cleared_file"),
            session=data.get("session"),
            competition_id=data.get("competition_id"),
            exchange=data.get("exchange"),
            mode=data.get("mode"),
            credentials_ref=data.get("credentials_ref"),
            market_type=data.get("market_type"),
            symbols=(
                tuple(str(s) for s in cex_symbols)
                if cex_symbols is not None else None
            ),
            fees=data.get("fees"),
            contract=data.get("contract"),
            trading_windows=data.get("trading_windows"),
        )

    # -- validation ----------------------------------------------------

    def validate(self, *, base_dir: Optional[Path] = None) -> ValidationResult:
        """Fail-closed validation, each refusal a named reason.
        Returns the result; it never raises for a bad profile. A
        profile is valid (``ok``) only when every reason list is
        empty — unknowns alone do not block it."""
        reasons: List[Reason] = []
        unknowns: List[str] = []

        def refuse(code: str, message: str) -> None:
            reasons.append(Reason(code, message))

        # -- identity: venue / server / login -------------------------
        if self.venue is None or (
                isinstance(self.venue, str) and not self.venue.strip()):
            refuse("venue_missing", "venue is missing")
        elif self.venue not in KNOWN_VENUES:
            refuse(
                "unknown_venue",
                f"venue {self.venue!r} is not one of {list(KNOWN_VENUES)}")
        if self.venue == "cex":
            # A CEX profile has no MT5 server or login: the exchange
            # endpoint is fixed by the venue adapter, and the
            # exchange account is identified by credentials_ref.
            if self.server is not None and (
                    not isinstance(self.server, str)
                    or self.server.strip()):
                refuse(
                    "server_not_applicable",
                    "server must be null for a CEX profile — an "
                    "exchange has no MT5 server")
            if self.login is not None and (
                    not isinstance(self.login, str)
                    or self.login.strip()):
                refuse(
                    "login_not_applicable",
                    "login must be null for a CEX profile — the "
                    "exchange account is identified by "
                    "credentials_ref, not by an MT5 login")
        else:
            if self.server is None or (
                    isinstance(self.server, str)
                    and not self.server.strip()):
                refuse("server_missing", "server is missing")
            if self.login is None or (
                    isinstance(self.login, str)
                    and not self.login.strip()):
                refuse("login_missing", "login is missing")
            elif is_placeholder_login(self.login):
                refuse(
                    "login_placeholder",
                    f"login {self.login!r} is a placeholder, not an "
                    f"account number — the number comes from the Hub "
                    f"on the day")

        # -- execution mode -------------------------------------------
        if self.execution_mode is None or (
                isinstance(self.execution_mode, str)
                and not self.execution_mode.strip()):
            refuse("execution_mode_missing", "execution_mode is missing")
        elif self.execution_mode not in EXECUTION_MODES:
            refuse(
                "unknown_execution_mode",
                f"execution_mode {self.execution_mode!r} is not one of "
                f"{list(EXECUTION_MODES)}")

        # -- trading windows (news/weekend dynamic toggles) ----------
        try:
            self.effective_trading_windows()
        except ValueError as exc:
            refuse("trading_windows_invalid", str(exc))

        # -- CEX fields (design §8.2, step 7b) ------------------------
        # Each field is judged against the venue: a CEX field on a
        # non-CEX profile refuses as not-applicable, and a CEX
        # profile must state the ones that apply. symbols, fees and
        # contract are never stored on any venue — they are
        # discovered/read from the exchange at run time.
        is_cex = self.venue == "cex"
        if self.exchange is not None and (
                not isinstance(self.exchange, str)
                or self.exchange.strip()):
            if not is_cex:
                refuse(
                    "exchange_not_applicable",
                    "exchange applies to CEX profiles only — an MT5 "
                    "profile has no exchange")
            elif self.exchange not in KNOWN_CEX_EXCHANGES:
                refuse(
                    "unknown_exchange",
                    f"exchange {self.exchange!r} is not one of "
                    f"{list(KNOWN_CEX_EXCHANGES)} — another "
                    f"exchange needs its own adapter (build_venue) "
                    f"and a governance decision, not just config")
        elif is_cex:
            refuse(
                "exchange_missing",
                "exchange is missing — a CEX profile names its "
                "exchange ('okx' or 'bybit')")
        if self.mode is not None and (
                not isinstance(self.mode, str) or self.mode.strip()):
            if not is_cex:
                refuse(
                    "mode_not_applicable",
                    "mode applies to CEX profiles only — an MT5 "
                    "profile has no paper/testnet/live mode")
            elif self.mode not in CEX_MODES:
                refuse(
                    "unknown_mode",
                    f"mode {self.mode!r} is not one of "
                    f"{list(CEX_MODES)}")
        elif is_cex:
            refuse(
                "mode_missing",
                "mode is missing — a CEX profile states paper, "
                "testnet or live")
        if self.credentials_ref is not None and (
                not isinstance(self.credentials_ref, str)
                or self.credentials_ref.strip()):
            if not is_cex:
                refuse(
                    "credentials_ref_not_applicable",
                    "credentials_ref applies to CEX profiles only")
            elif self.mode == "paper":
                refuse(
                    "credentials_ref_not_applicable",
                    "credentials_ref must be null for a paper CEX "
                    "profile — paper never touches the network")
            elif self.mode in ("testnet", "live"):
                if not _is_vault_slot_ref(self.credentials_ref):
                    refuse(
                        "credentials_ref_not_a_reference",
                        f"credentials_ref "
                        f"{self.credentials_ref!r} is not a Secure "
                        f"Vault slot reference (e.g. 'cex.okx.demo') "
                        f"— a raw key, secret or passphrase is never "
                        f"written in a profile")
                elif self.mode == "testnet" and not _slot_is_demo_set(
                        str(self.credentials_ref),
                        str(self.exchange or "")):
                    refuse(
                        "credentials_ref_wrong_mode",
                        "a testnet CEX profile must reference its "
                        "own exchange's demo credential set "
                        f"('cex.{self.exchange}.demo...') — live "
                        "keys must never back a testnet profile")
                elif self.mode == "live" and not _slot_is_live_set(
                        str(self.credentials_ref),
                        str(self.exchange or "")):
                    refuse(
                        "credentials_ref_wrong_mode",
                        "a live CEX profile must reference its own "
                        "exchange's live credential set "
                        f"('cex.{self.exchange}...'), never the "
                        "demo set")
            # Mode missing or unknown: the mode reason already
            # covers the profile — no credentials judgement is
            # decidable without a known mode.
        elif is_cex and self.mode in ("testnet", "live"):
            refuse(
                "credentials_ref_required",
                f"credentials_ref is missing — a {self.mode} CEX "
                f"profile needs its Secure Vault slot reference "
                f"(e.g. 'cex.{self.exchange}.demo' for testnet)")
        if self.market_type is not None and (
                not isinstance(self.market_type, str)
                or self.market_type.strip()):
            if not is_cex:
                refuse(
                    "market_type_not_applicable",
                    "market_type applies to CEX profiles only")
            elif self.market_type == "perp":
                refuse(
                    "market_type_unsupported",
                    "market_type 'perp' is a later fork — it adds "
                    "funding, liquidation and margin and needs a "
                    "separate decision and build; spot first")
            elif self.market_type not in CEX_MARKET_TYPES:
                refuse(
                    "unknown_market_type",
                    f"market_type {self.market_type!r} is not one of "
                    f"{list(CEX_MARKET_TYPES)}")
        elif is_cex:
            refuse(
                "market_type_missing",
                "market_type is missing — a CEX profile states "
                "'spot' (perp is a later fork)")
        if self.symbols is not None:
            refuse(
                "symbols_stored",
                "symbols must be null in the profile — exchange "
                "instrument identifiers are discovered from the "
                "exchange (the explicit CEX_ASSETS mapping), never "
                "stored")
        if self.fees is not None:
            refuse(
                "fees_stored",
                "fees must be null in the profile — maker/taker "
                "fees are read from the exchange account's fee "
                "tier, never stored")
        elif is_cex:
            unknowns.append("fees")
        if self.contract is not None:
            refuse(
                "contract_stored",
                "contract must be null in the profile — instrument "
                "conventions (base/quote, minimum quantity, tick "
                "size, 6-decimal rounding) are read from the "
                "exchange, never assumed")

        # -- symbols: discovered, never stored ------------------------
        if self.symbols_offered is not None:
            refuse(
                "symbols_offered_stored",
                "symbols_offered must be null in the profile — offered "
                "symbols are discovered from the terminal at verify "
                "time, never stored")

        # -- owner limits: stated, inside the standing caps -----------
        owner = self.limits_owner
        owner_per_trade: Optional[float] = None
        if owner is None:
            refuse("limits_owner_missing", "limits_owner is missing")
        elif not isinstance(owner, dict):
            refuse(
                "limits_owner_invalid",
                f"limits_owner must be an object, not "
                f"{type(owner).__name__}")
        else:
            per_trade = _opt_pct(owner.get("per_trade_pct"))
            daily = _opt_pct(owner.get("daily_pct"))
            trailing = _opt_pct(owner.get("trailing_dd_pct"))
            if per_trade is None or daily is None or trailing is None:
                refuse(
                    "limits_owner_invalid",
                    "limits_owner needs numeric per_trade_pct, "
                    "daily_pct and trailing_dd_pct")
            else:
                owner_per_trade = per_trade
                if per_trade <= 0 or daily <= 0 or trailing <= 0:
                    refuse(
                        "limits_owner_invalid",
                        "limits_owner percentages must be above 0")
                if per_trade > OWNER_PER_TRADE_CAP_PCT:
                    refuse(
                        "limits_owner_per_trade_above_cap",
                        f"limits_owner per_trade_pct {per_trade} is above "
                        f"the owner cap {OWNER_PER_TRADE_CAP_PCT}")
                if daily > OWNER_DAILY_CAP_PCT:
                    refuse(
                        "limits_owner_daily_above_cap",
                        f"limits_owner daily_pct {daily} is above the "
                        f"owner cap {OWNER_DAILY_CAP_PCT}")
                if trailing > OWNER_TRAILING_CAP_PCT:
                    refuse(
                        "limits_owner_trailing_above_cap",
                        f"limits_owner trailing_dd_pct {trailing} is "
                        f"above the owner cap {OWNER_TRAILING_CAP_PCT}")

        # -- provider limits: unknown is recorded, not refused -------
        provider = self.limits_provider
        if provider is None:
            unknowns.append("limits_provider")
        elif not isinstance(provider, dict) or not provider:
            refuse(
                "limits_provider_invalid",
                "limits_provider must be an object with at least one "
                "of daily_pct / overall_pct, or null when unknown")
        else:
            bad = []
            for key in ("daily_pct", "overall_pct"):
                if key in provider:
                    pct = _opt_pct(provider.get(key))
                    if pct is None or not 0 < pct <= 100:
                        bad.append(key)
            if bad:
                refuse(
                    "limits_provider_invalid",
                    "limits_provider daily_pct / overall_pct must be "
                    "numbers in (0, 100] when present")

        # -- sizing base ----------------------------------------------
        sizing = self.sizing_base
        if sizing is None:
            refuse("sizing_base_missing", "sizing_base is missing")
        elif not isinstance(sizing, dict):
            refuse(
                "sizing_base_invalid",
                f"sizing_base must be an object, not "
                f"{type(sizing).__name__}")
        else:
            if sizing.get("basis") != "equity":
                refuse(
                    "sizing_base_unknown_basis",
                    f"sizing_base basis {sizing.get('basis')!r} is not "
                    f"'equity' — the only known sizing basis")
            risk = _opt_pct(sizing.get("risk_per_trade_pct"))
            cap = _opt_pct(sizing.get("nominal_cap_pct"))
            if risk is None or cap is None:
                refuse(
                    "sizing_base_invalid",
                    "sizing_base needs numeric risk_per_trade_pct and "
                    "nominal_cap_pct")
            else:
                if risk <= 0 or cap <= 0:
                    refuse(
                        "sizing_base_invalid",
                        "sizing_base risk_per_trade_pct and "
                        "nominal_cap_pct must be above 0")
                if risk > OWNER_PER_TRADE_CAP_PCT or (
                        owner_per_trade is not None
                        and risk > owner_per_trade):
                    refuse(
                        "sizing_risk_above_owner_cap",
                        f"sizing_base risk_per_trade_pct {risk} is above "
                        f"the owner per-trade limit "
                        f"{owner_per_trade if owner_per_trade is not None else OWNER_PER_TRADE_CAP_PCT}")

        # -- cleared file: the venue's own, or null for monitoring ----
        reasons.extend(
            self._validate_cleared_file(base_dir=base_dir))

        # -- session ---------------------------------------------------
        session = self.session
        if session is None:
            refuse("session_missing", "session is missing")
        elif not isinstance(session, dict):
            refuse(
                "session_malformed",
                f"session must be an object, not {type(session).__name__}")
        elif self.venue == "cex":
            # CEX sessions are 24/7 with no windows (design §8.2):
            # no market close, no weekend, no start/end. A windowed
            # session or any other mode on a CEX profile refuses.
            if session.get("mode") != "24/7":
                refuse(
                    "session_mode_not_24_7",
                    f"session mode {session.get('mode')!r} is not "
                    f"'24/7' — a CEX session has no windows")
            if (session.get("start") is not None
                    or session.get("end") is not None):
                refuse(
                    "session_window_not_applicable",
                    "a CEX session is 24/7 — it carries no start/end "
                    "window")
        else:
            start = _parse_iso(session.get("start"))
            end_raw = session.get("end")
            end = _parse_iso(end_raw) if end_raw is not None else None
            if start is None or (
                    end_raw is not None and end is None):
                refuse(
                    "session_malformed",
                    "session start (and end, when present) must be "
                    "ISO-8601 timestamps")
            elif end is not None and end <= start:
                refuse(
                    "session_window_invalid",
                    f"session end {session.get('end')!r} is not after "
                    f"start {session.get('start')!r}")
            mode = session.get("mode")
            if mode is None or (
                    isinstance(mode, str) and not mode.strip()):
                refuse("session_mode_unknown", "session mode is missing")
            elif mode not in SESSION_MODES:
                refuse(
                    "session_mode_unknown",
                    f"session mode {mode!r} is not one of "
                    f"{list(SESSION_MODES)}")

        # -- competition id --------------------------------------------
        if self.competition_id is not None:
            if (isinstance(self.competition_id, bool)
                    or not isinstance(self.competition_id, int)
                    or self.competition_id <= 0):
                refuse(
                    "competition_id_invalid",
                    f"competition_id {self.competition_id!r} must be a "
                    f"positive integer or null")

        return ValidationResult(
            ok=not reasons,
            reasons=tuple(reasons),
            unknowns=tuple(unknowns),
        )

    def _validate_cleared_file(
        self, *, base_dir: Optional[Path] = None,
    ) -> List[Reason]:
        """The cleared-file rules (design §2: one cleared file per
        venue, never merged across venues). A null cleared file is
        allowed ONLY for a monitoring-only advisory profile — unknown
        provider limits — or, on a CEX profile, for a paper mode
        (paper never touches the network). Anything else must name
        a file that exists and proves it belongs to this venue."""
        reasons: List[Reason] = []
        if self.cleared_file is None:
            if self.venue == "cex":
                # A CEX profile's null-cleared-file allowance is
                # mode-based, not session-based: the CEX session is
                # always 24/7, so there is no monitoring-only
                # session to key on. Paper never touches the
                # network, so it needs no cleared file; testnet and
                # live can trade, so they need their venue's file.
                if self.mode != "paper":
                    reasons.append(Reason(
                        "cleared_file_required",
                        "cleared_file is null but the CEX mode is not "
                        "'paper' — a testnet/live CEX profile needs "
                        "its venue's cleared file"))
                return reasons
            if self.execution_mode == "auto" or not self.is_monitoring_only:
                reasons.append(Reason(
                    "cleared_file_required",
                    "cleared_file is null but the profile is not a "
                    "monitoring-only advisory profile — a profile "
                    "that can trade or recommend needs its venue's "
                    "cleared file"))
            return reasons
        if not isinstance(self.cleared_file, str) or not self.cleared_file.strip():
            reasons.append(Reason(
                "cleared_file_invalid",
                "cleared_file must be a path string or null"))
            return reasons
        base = base_dir or DEFAULT_REGISTRY_PATH.parent
        path = Path(self.cleared_file)
        if not path.is_absolute():
            path = base / path
        if not path.exists():
            reasons.append(Reason(
                "cleared_file_missing",
                f"cleared_file {self.cleared_file!r} does not exist "
                f"(resolved to {path})"))
            return reasons
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            reasons.append(Reason(
                "cleared_file_unreadable",
                f"cleared_file {self.cleared_file!r} cannot be read as "
                f"JSON: {exc}"))
            return reasons
        if not isinstance(data, dict):
            reasons.append(Reason(
                "cleared_file_unscoped",
                f"cleared_file {self.cleared_file!r} is not a JSON "
                f"object — it carries no venue to match"))
            return reasons
        file_venue = data.get("venue")
        file_server = data.get("server")
        file_exchange = data.get("exchange")
        file_mode = data.get("mode")
        if file_venue is None and file_server is None:
            reasons.append(Reason(
                "cleared_file_unscoped",
                f"cleared_file {self.cleared_file!r} states neither "
                f"venue nor server — it cannot prove it belongs to "
                f"this venue"))
            return reasons
        if file_venue is not None and file_venue != self.venue:
            reasons.append(Reason(
                "cleared_file_venue_mismatch",
                f"cleared_file {self.cleared_file!r} is for venue "
                f"{file_venue!r}, not {self.venue!r} — cleared files "
                f"are never shared across venues"))
        if (file_exchange is not None
                and file_exchange != self.exchange):
            reasons.append(Reason(
                "cleared_file_exchange_mismatch",
                f"cleared_file {self.cleared_file!r} is for exchange "
                f"{file_exchange!r}, not {self.exchange!r} — a "
                f"clearance never transfers across exchanges"))
        if file_mode is not None and file_mode != self.mode:
            reasons.append(Reason(
                "cleared_file_mode_mismatch",
                f"cleared_file {self.cleared_file!r} is for mode "
                f"{file_mode!r}, not {self.mode!r} — a demo "
                f"clearance never transfers to live"))
        if (file_server is not None
                and _norm_server(file_server) != _norm_server(self.server)):
            reasons.append(Reason(
                "cleared_file_server_mismatch",
                f"cleared_file {self.cleared_file!r} is for server "
                f"{file_server!r}, not {self.server!r}"))
        return reasons


# ---------------------------------------------------------------------------
# Registry — one file, profiles by name
# ---------------------------------------------------------------------------

def load_registry(
    path: Optional[Path] = None,
) -> Dict[str, AccountProfile]:
    """Load every profile from the registry file. The registry is
    ONE file (``config/account_profiles.json``) holding a
    ``{"version": 1, "profiles": {name: {...}}}`` object — the same
    shape as the Host's competitions.json and the evaluator's
    accounts-by-login config: a new account is one JSON object, not
    a new file and not a code change. Raises ProfileError when the
    file is unreadable, corrupt, the wrong version, or holds a
    structurally wrong profile."""
    registry_path = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
    try:
        with open(registry_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise ProfileError(
            f"registry unreadable: {registry_path}: {exc}") from exc
    except ValueError as exc:
        raise ProfileError(
            f"registry corrupt: {registry_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError(
            f"registry {registry_path} is not an object")
    if data.get("version") != REGISTRY_VERSION:
        raise ProfileError(
            f"registry {registry_path} version "
            f"{data.get('version')!r} is not {REGISTRY_VERSION}")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ProfileError(
            f"registry {registry_path} has no 'profiles' mapping")
    return {
        name: AccountProfile.from_dict(entry, name)
        for name, entry in profiles.items()
    }


def list_profiles(path: Optional[Path] = None) -> List[str]:
    """Profile names in the registry, sorted."""
    return sorted(load_registry(path))


def load_profile(
    name: str, path: Optional[Path] = None,
) -> AccountProfile:
    """Load one profile by name. Raises ProfileError when the name
    is not in the registry (the message lists the known names)."""
    profiles = load_registry(path)
    profile = profiles.get(name)
    if profile is None:
        raise ProfileError(
            f"profile {name!r} is not in the registry — register it "
            f"there first (known: {sorted(profiles)})")
    return profile


# ---------------------------------------------------------------------------
# Live check — the evaluator pattern, for the whole loop
# ---------------------------------------------------------------------------

def _load_mt5():
    """Import MetaTrader5 lazily: importable only on Windows with a
    terminal installed; tests run against a fake mt5 module instead."""
    import MetaTrader5 as mt5

    return mt5


def verify_against_terminal(
    profile: AccountProfile,
    terminal_path: Optional[str] = None,
    mt5: Any = None,
) -> LiveCheck:
    """Verify the profile against the live source, before any
    action — the FundedNext evaluator's pattern. Path-only attach:
    no login/password/server is ever passed, so the check cannot
    log in as another account. It refuses (ok=False) unless the
    terminal is logged in as the profile's login on the profile's
    server, then discovers the offered symbols with symbols_get().

    The placeholder login refuses BEFORE the terminal is touched:
    a profile awaiting its Hub number never opens a terminal.
    ``terminal_path`` is a caller-supplied runtime input (resolved
    from competitions.json / the terminal-copy step) — it is NOT a
    profile field, so §2 stays exactly the design's fields. A CEX
    profile refuses before any of that (``verify_wrong_venue``):
    there is no terminal to attach to, and exchange verification
    (balances and instruments via the venue adapter) is a later
    step (m8/m10).
    """
    if profile.venue == "cex":
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "verify_wrong_venue",
                "profile venue is 'cex' — terminal verification "
                "applies to MT5 profiles only; exchange verification "
                "(balances and instruments via the venue adapter) "
                "is a later step (m8/m10)"),),
            terminal_path=terminal_path,
        )
    if profile.login is None or (
            isinstance(profile.login, str)
            and not profile.login.strip()):
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "login_missing",
                "login is missing — nothing to verify against"),),
            terminal_path=terminal_path,
        )
    if is_placeholder_login(profile.login):
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "login_placeholder",
                f"login {profile.login!r} is a placeholder — verify "
                f"refuses before touching any terminal"),),
            terminal_path=terminal_path,
        )
    if terminal_path is None or not str(terminal_path).strip():
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "terminal_path_missing",
                "terminal_path is required: the profile does not "
                "store one — resolve it from competitions.json or "
                "the terminal-copy step"),),
            terminal_path=terminal_path,
        )
    if mt5 is None:
        try:
            mt5 = _load_mt5()
        except ImportError as exc:
            return LiveCheck(
                ok=False,
                reasons=(Reason(
                    "mt5_unavailable",
                    f"MetaTrader5 cannot be imported on this machine: "
                    f"{exc}"),),
                terminal_path=terminal_path,
            )
    if not mt5.initialize(path=terminal_path):
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "terminal_init_failed",
                f"mt5.initialize(path={terminal_path!r}) failed: "
                f"{mt5.last_error()}"),),
            terminal_path=terminal_path,
        )
    info = mt5.account_info()
    if info is None:
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "no_login",
                "mt5.account_info() returned None: no login"),),
            terminal_path=terminal_path,
        )
    login = str(getattr(info, "login", ""))
    server = str(getattr(info, "server", ""))
    if login != str(profile.login):
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "wrong_login",
                f"terminal is logged in as {login}, not "
                f"{profile.login}: refusing to verify from the wrong "
                f"account"),),
            login=login,
            server=server,
            terminal_path=terminal_path,
        )
    if _norm_server(server) != _norm_server(profile.server):
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "wrong_server",
                f"terminal is on server {server!r}, not "
                f"{profile.server!r}"),),
            login=login,
            server=server,
            terminal_path=terminal_path,
        )
    all_symbols = mt5.symbols_get()
    if all_symbols is None:
        return LiveCheck(
            ok=False,
            reasons=(Reason(
                "symbols_discover_failed",
                f"symbols_get() failed: {mt5.last_error()}"),),
            login=login,
            server=server,
            terminal_path=terminal_path,
        )
    offered = sorted({
        str(getattr(sym, "name", "") or "").upper()
        for sym in all_symbols
        if str(getattr(sym, "name", "") or "").strip()
    })
    return LiveCheck(
        ok=True,
        login=login,
        server=server,
        terminal_path=terminal_path,
        discovered_symbols=tuple(offered),
    )


# ---------------------------------------------------------------------------
# CLI — the loop's one entry point to read profiles
# ---------------------------------------------------------------------------

def _render_validation(
    profile: AccountProfile, result: ValidationResult,
) -> str:
    lines = [
        f"profile: {profile.name}",
        f"venue: {profile.venue}  server: {profile.server}  "
        f"login: {profile.login}",
        f"execution_mode: {profile.execution_mode}  "
        f"session: {(profile.session or {}).get('mode')}",
        f"valid: {'yes' if result.ok else 'NO'}",
    ]
    dd_rule = profile.effective_dd_rule()
    lines.append(
        f"dd_rule: {dd_rule['kind']} {dd_rule['pct']}% "
        f"(basis: {dd_rule['basis']}, provider: {dd_rule['provider']})")
    if profile.venue == "cex":
        lines.append(
            f"exchange: {profile.exchange}  mode: {profile.mode}  "
            f"market_type: {profile.market_type}  "
            f"watch: {profile.effective_watch_cadence()} min")
    if result.unknowns:
        lines.append(f"unknown: {', '.join(result.unknowns)}")
    for reason in result.reasons:
        lines.append(f"  - {reason.code}: {reason.message}")
    return "\n".join(lines)


def _render_live_check(check: LiveCheck) -> str:
    lines = [f"live check: {'ok' if check.ok else 'FAILED'}"]
    if check.login is not None:
        lines.append(
            f"terminal login: {check.login} on {check.server!r}")
    if check.discovered_symbols:
        lines.append(
            f"discovered symbols ({len(check.discovered_symbols)}): "
            f"{', '.join(check.discovered_symbols)}")
    for reason in check.reasons:
        lines.append(f"  - {reason.code}: {reason.message}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Read-only CLI: list profiles, show one, validate one, or run
    the live terminal check on one. Exit 0 on success (a validation
    that fails is exit 2 — a failed read is never dressed up as a
    passing profile). No writes, no orders, no state changes."""
    parser = argparse.ArgumentParser(
        prog="operations.account_profile",
        description="Read and validate loop Account Profiles "
                    "(integration-design step 7).")
    parser.add_argument(
        "--registry", default=None,
        help="registry file (default: config/account_profiles.json)")
    parser.add_argument("--profile", default=None,
                        help="profile name, e.g. okx-demo")
    parser.add_argument("--list", action="store_true",
                        help="list profile names and exit")
    parser.add_argument("--show", action="store_true",
                        help="print the profile (with derived dd_rule)")
    parser.add_argument("--validate", action="store_true",
                        help="validate the profile (default action with "
                             "--profile)")
    parser.add_argument("--verify-live", action="store_true",
                        help="verify login/server against the terminal "
                             "and discover offered symbols")
    parser.add_argument("--terminal-path", default=None,
                        help="terminal path for --verify-live (resolved "
                             "by the caller, never stored in the profile)")
    parser.add_argument("--format", choices=("text", "json"),
                        default="text", help="output format")
    args = parser.parse_args(argv)
    registry = (
        Path(args.registry) if args.registry is not None
        else DEFAULT_REGISTRY_PATH
    )

    try:
        if args.list:
            names = list_profiles(registry)
            if args.format == "json":
                print(json.dumps({"profiles": names}, indent=2))
            else:
                print("profiles:")
                for name in names:
                    print(f"  - {name}")
            return 0
        if args.profile is None:
            parser.error("--profile is required (or use --list)")
            return 2
        profile = load_profile(args.profile, registry)
    except ProfileError as exc:
        print(f"profile error: {exc}", file=sys.stderr)
        return 2

    if args.verify_live:
        check = verify_against_terminal(
            profile, terminal_path=args.terminal_path)
        if args.format == "json":
            print(json.dumps({
                "profile": profile.name,
                "ok": check.ok,
                "login": check.login,
                "server": check.server,
                "terminal_path": check.terminal_path,
                "discovered_symbols": list(check.discovered_symbols),
                "reasons": [
                    {"code": r.code, "message": r.message}
                    for r in check.reasons
                ],
            }, indent=2))
        else:
            print(_render_live_check(check))
        return 0 if check.ok else 2

    if args.show:
        if args.format == "json":
            print(json.dumps(
                {"name": profile.name, **profile.to_dict()}, indent=2))
        else:
            print(json.dumps(
                {"name": profile.name, **profile.to_dict()}, indent=2))
        return 0

    # Default action with --profile: validate.
    result = profile.validate(base_dir=registry.parent)
    if args.format == "json":
        print(json.dumps({
            "profile": profile.name,
            "ok": result.ok,
            "reasons": [
                {"code": r.code, "message": r.message}
                for r in result.reasons
            ],
            "unknowns": list(result.unknowns),
            "dd_rule": profile.effective_dd_rule(),
            "watch_cadence": profile.effective_watch_cadence(),
        }, indent=2))
    else:
        print(_render_validation(profile, result))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
