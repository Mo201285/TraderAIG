"""Smart Account Onboarding: one discovery/classification engine for every account.

The user picks a source (MT5 broker or a CEX) and the account kind they believe
they are adding. The system then does the part the user should not have to:

1. **discovers** the provider and server from durable, non-secret memory and the
   existing provider/policy catalogs -- asking only for what it genuinely does
   not know;
2. **verifies** the credentials with a read-only probe (MT5 through a separate
   process, CEX through the existing venue adapters);
3. **classifies** the account from evidence, never from a server name;
4. **assesses** readable data, permissions and the risk rules that are actually
   known;
5. **reports** one card for approval, with every uncertainty named.

Four rules are load-bearing and are enforced here rather than trusted to a
caller:

**1. A challenge account needs a binding *and* a policy in force.** A server
name that looks like a prop firm is not evidence. Without a row in
``challenge_program_bindings`` and a matching persisted policy, the account is
classified ``unknown`` and approval as a challenge is refused. That refusal is
the whole point: inferring "challenge" from a label is how an account gets
graded against another tournament's drawdown rules.

**2. Adding an account is not arming it.** Every payload carries
``is_authorisation: False`` and names ``risk/governor.py``. Approval creates the
registry row and (optionally) stores credentials in the vault. It starts no
engine, grants no trade permission and changes no risk policy.

**3. The report never contains a credential.** The probe consumes secrets; the
persisted report keeps booleans, masked facts and uncertainty codes. A scan
expires because "this key was read-only" is not a fact that stays true.

**4. Unverified approval is explicit.** If the probe is unavailable or the
credentials were rejected, approval requires ``acknowledge_unverified``. A
silent approval would let a typo become a durable account row.

Provider/server memory stores only ``(source, venue, provider, server)`` plus a
hit count. It never stores a login or a secret, so the discovery directory
cannot become a credential dump.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from accounts.registry import CredentialService
from challenge.programs import find_binding
from core.logging import get_logger
from persistence.repositories import ChallengeRepository
from persistence.repositories_accounts import (
    AccountRegistryRepository,
    ExternalProviderRepository,
)
from persistence.repositories_onboarding import OnboardingRepository
from accounts.tournament_templates import (
    get_tournament_template,
    list_tournament_templates,
)

log = get_logger("accounts.onboarding")

TRADE_AUTHORITY = "risk/governor.py"
IS_AUTHORISATION = False

SOURCES: Dict[str, Dict[str, Any]] = {
    "mt5": {
        "id": "mt5",
        "connector": "mt5_terminal",
        "venues": ["mt5"],
        "label_en": "MT5 trading account",
        "label_ar": "حساب تداول MT5",
        "requires_server": True,
    },
    "cex": {
        "id": "cex",
        "connector": "cex_read_only",
        "venues": ["binance", "okx", "bybit"],
        "label_en": "Crypto exchange account",
        "label_ar": "حساب منصة عملات رقمية",
        "requires_server": False,
    },
}

ACCOUNT_KINDS = ("real", "demo", "challenge")

#: Kept short on purpose. A report is a statement about a probe that succeeded
#: minutes ago, not a licence that outlives the key it read.
DEFAULT_SCAN_TTL_SECONDS = 30 * 60

#: MT5 `trade_mode` values (the SDK constants, restated so the classifier does
#: not depend on importing MetaTrader5 in the API process).
MT5_TRADE_MODE_DEMO = 0
MT5_TRADE_MODE_CONTEST = 1
MT5_TRADE_MODE_REAL = 2

_MT5_PROBE_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "mt5_account_probe.py"


class OnboardingError(Exception):
    """A refusal with a machine code, an HTTP status and a named reason."""

    def __init__(self, code: str, reason: str, detail: str,
                 status: int = 400, payload: Optional[Dict[str, Any]] = None):
        super().__init__(detail)
        self.code = code
        self.reason = reason
        self.detail = detail
        self.status = status
        self.payload = payload or {}

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "code": self.code, "reason": self.reason,
                "detail": self.detail, **self.payload,
                "is_authorisation": IS_AUTHORISATION,
                "trade_authority": TRADE_AUTHORITY}


def _fortraders_product_type(type_id: str, source: str):
    type_id = str(type_id or "").strip()
    if not type_id:
        return None
    if source != "mt5":
        raise OnboardingError(
            "provider_product_requires_mt5",
            "provider_product_requires_mt5",
            "ForTraders product selections are only supported for MT5 accounts",
            status=400,
        )
    from providers.fortraders_catalog import find_account_type

    product = find_account_type(type_id)
    if product is None:
        raise OnboardingError(
            "unknown_provider_product_type",
            "unknown_provider_product_type",
            "the selected ForTraders account type is not in the public catalog",
            status=400,
        )
    if not product.selection_enabled:
        raise OnboardingError(
            "provider_product_not_mt5_selectable",
            "provider_product_not_mt5_selectable",
            "this ForTraders product is unavailable or not confirmed for MT5",
            status=409,
            payload={
                "product_type": product.id,
                "mt5_compatibility": product.mt5_compatibility,
            },
        )
    return product


def _tournament_template(template_id: str, *, source: str, venue: str,
                        requested_kind: str, provider: str):
    template_id = str(template_id or "").strip()
    if not template_id:
        return None
    template = get_tournament_template(template_id)
    if template is None:
        raise OnboardingError(
            "unknown_tournament_template", "unknown_tournament_template",
            "the selected tournament template is not available", status=400,
        )
    if source != template["source"] or venue != template["venue"]:
        raise OnboardingError(
            "tournament_template_requires_mt5",
            "tournament_template_requires_mt5",
            "the monthly For Traders tournament template requires MT5",
            status=400,
        )
    if requested_kind != template["account_kind"]:
        raise OnboardingError(
            "tournament_template_requires_demo",
            "tournament_template_requires_demo",
            "the monthly For Traders tournament template requires a demo account",
            status=400,
        )
    from providers.fortraders_catalog import is_fortraders_provider

    if not is_fortraders_provider(provider):
        raise OnboardingError(
            "tournament_template_provider_mismatch",
            "tournament_template_provider_mismatch",
            "the monthly tournament template requires the For Traders provider",
            status=400,
        )
    return template


@dataclass(frozen=True)
class ProbeResult:
    """What a read-only connector learned. Never carries a credential."""

    ok: bool = False
    probe_available: bool = True
    venue: str = ""
    login: str = ""
    server: str = ""
    provider: str = ""
    display_name: str = ""
    currency: str = ""
    trade_mode: Optional[int] = None
    trade_allowed: Optional[bool] = None
    permissions: Dict[str, str] = field(default_factory=dict)
    assets: List[str] = field(default_factory=list)
    balances_present: bool = False
    terminal_path: str = ""
    terminal_connected: Optional[bool] = None
    reason: str = ""
    detail: str = ""
    evidence: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "probe_available": self.probe_available,
            "venue": self.venue,
            "login": self.login,
            "server": self.server,
            "provider": self.provider,
            "display_name": self.display_name,
            "currency": self.currency,
            "trade_mode": self.trade_mode,
            "trade_allowed": self.trade_allowed,
            "permissions": dict(self.permissions),
            "assets": list(self.assets),
            "balances_present": self.balances_present,
            "terminal_path": self.terminal_path,
            "terminal_connected": self.terminal_connected,
            "reason": self.reason,
            "detail": self.detail,
            "evidence": list(self.evidence),
        }




#: Shared/template terminal folders an identity probe must never bind
#: when a path is supplied explicitly: they carry other accounts' live
#: state (or none), so binding one proves nothing about isolation.
_SHARED_TERMINAL_FOLDERS = frozenset({"mt5", "mt5-dev", "mt5-portable"})

_REPO_ROOT = Path(__file__).resolve().parent.parent


def dedicated_terminal_path(login: str, repo_root: Optional[Path] = None):
    """Resolve the one dedicated terminal copy for ``login``, if any.

    Convention (scripts/copy_mt5_terminal.py): ``mt5-<label><login>``
    under the repo root -- ``mt5-bright315246986``,
    ``mt5-dec1556265``, ``mt5-goat491232115``. Returns ``(path, "")``
    when exactly one copy exists, ``("", "")`` when none does (the
    caller keeps the historical default-terminal behaviour), and
    ``("", reason)`` when several match: ambiguity is a named
    refusal, never a guess between two accounts' terminals.
    """
    login = str(login or "").strip()
    if not login.isdigit():
        return "", ""
    root = Path(repo_root) if repo_root is not None else _REPO_ROOT
    matches = sorted(
        candidate / "terminal64.exe"
        for candidate in root.glob(f"mt5-*{login}")
        if candidate.is_dir()
        and candidate.name not in _SHARED_TERMINAL_FOLDERS
        and (candidate / "terminal64.exe").is_file())
    if len(matches) > 1:
        return "", "mt5_terminal_path_ambiguous"
    if matches:
        return str(matches[0]), ""
    return "", ""


def _terminal_folder(path: str) -> str:
    """Normalised folder of a terminal exe path or terminal_info path."""
    text = str(path or "").strip().replace("/", "\\").rstrip("\\")
    if text.casefold().endswith("terminal64.exe"):
        text = text[: -len("terminal64.exe")].rstrip("\\")
    return text.casefold()

# ---------------------------------------------------------------------------
# Connectors
# ---------------------------------------------------------------------------


class MT5Probe:
    """Read-only MT5 verification through a separate process.

    `MetaTrader5.initialize()` binds the *process* to one terminal and one
    login. Running it in-process would bind the API worker and could disconnect
    the operator's live terminal, so the probe is a subprocess behind an
    environment gate. When the gate is off the account is simply unverified --
    never reported as "real" because the user said so.
    """

    def __init__(self, *, enabled: Optional[bool] = None,
                 timeout: float = 25.0,
                 script: Optional[Path] = None,
                 repo_root: Optional[Path] = None) -> None:
        if enabled is None:
            enabled = str(os.getenv("TRADERAIG_MT5_PROBE", "0")).strip().lower() in (
                "1", "true", "yes", "on")
        self.enabled = bool(enabled)
        self.timeout = float(timeout)
        self.script = Path(script) if script else _MT5_PROBE_SCRIPT
        self.repo_root = Path(repo_root) if repo_root else None

    def verify(self, *, venue: str, credentials: Mapping[str, Any],
               requested_kind: str = "", server: str = "",
               terminal_path: str = "") -> ProbeResult:
        if not self.enabled:
            return ProbeResult(
                ok=False, probe_available=False, venue="mt5",
                reason="mt5_probe_disabled",
                detail=("the MT5 probe is disabled on this deployment; set "
                        "TRADERAIG_MT5_PROBE=1 to verify credentials"),
                evidence=["probe:disabled"])
        if not self.script.exists():
            return ProbeResult(
                ok=False, probe_available=False, venue="mt5",
                reason="mt5_probe_missing",
                detail=f"probe script not found at {self.script}",
                evidence=["probe:missing"])

        login = str((credentials or {}).get("login") or "")
        # Terminal isolation: an explicit path wins; otherwise the
        # account's one dedicated copy (mt5-<label><login>) is used
        # when it exists, so the probe can never silently bind a
        # default or another account's running terminal. A supplied
        # path that is missing or shared is refused by name -- never
        # a silent fallback.
        resolved_path = str(terminal_path or "").strip()
        if resolved_path:
            folder = Path(resolved_path).parent.name
            if folder in _SHARED_TERMINAL_FOLDERS:
                return ProbeResult(
                    ok=False, probe_available=False, venue="mt5",
                    reason="mt5_terminal_path_shared",
                    detail=("the supplied terminal_path is a shared or "
                            "template terminal; identity verification "
                            "requires the account's dedicated copy"),
                    evidence=["probe:terminal_path_shared"])
            if not Path(resolved_path).is_file():
                return ProbeResult(
                    ok=False, probe_available=False, venue="mt5",
                    reason="mt5_terminal_path_missing",
                    detail=("the supplied terminal_path does not exist: "
                            f"{resolved_path}"),
                    evidence=["probe:terminal_path_missing"])
        else:
            resolved_path, refusal = dedicated_terminal_path(
                login, self.repo_root)
            if refusal:
                return ProbeResult(
                    ok=False, probe_available=False, venue="mt5",
                    reason=refusal,
                    detail=("more than one dedicated terminal copy "
                            f"matches login {login}; refusing to guess "
                            "which terminal proves this identity"),
                    evidence=["probe:terminal_path_ambiguous"])
        payload = {
            "login": login,
            "password": str((credentials or {}).get("password") or ""),
            "server": str((credentials or {}).get("server") or server or ""),
            "path": resolved_path,
        }
        try:
            proc = subprocess.run(
                [sys.executable, str(self.script)],
                input=json.dumps(payload), text=True,
                capture_output=True, timeout=self.timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ProbeResult(
                ok=False, venue="mt5", reason="mt5_probe_failed",
                detail=f"MT5 probe did not complete: {exc}",
                evidence=["probe:error"])

        parsed = _last_json_object(proc.stdout)
        if not parsed:
            detail = (proc.stderr or proc.stdout or "").strip()[-400:]
            return ProbeResult(
                ok=False, venue="mt5", reason="mt5_probe_no_result",
                detail=("MT5 probe produced no readable result"
                        + (f": {detail}" if detail else "")),
                evidence=["probe:no_result"])
        if not parsed.get("ok"):
            return ProbeResult(
                ok=False, venue="mt5", reason=str(parsed.get("error_code")
                                                 or "mt5_credentials_rejected"),
                detail=str(parsed.get("error") or "MT5 rejected the credentials"),
                evidence=["probe:rejected"])

        account = parsed.get("account") or {}
        terminal = parsed.get("terminal") or {}
        actual_terminal_path = str(terminal.get("path") or "")
        if resolved_path and actual_terminal_path and \
                _terminal_folder(actual_terminal_path) != \
                _terminal_folder(resolved_path):
            return ProbeResult(
                ok=False, venue="mt5",
                reason="mt5_terminal_path_mismatch",
                detail=("the probe bound a different terminal than "
                        "the account's dedicated copy; identity is "
                        "not proven for the dedicated terminal"),
                terminal_path=actual_terminal_path,
                evidence=["probe:terminal_path_mismatch"])
        mode = _as_int(account.get("trade_mode"))
        return ProbeResult(
            ok=True, venue="mt5",
            login=str(account.get("login") or ""),
            server=str(account.get("server") or ""),
            provider=str(terminal.get("company") or account.get("company") or ""),
            display_name=str(account.get("name") or ""),
            currency=str(account.get("currency") or ""),
            trade_mode=mode,
            trade_allowed=_as_bool(account.get("trade_allowed")),
            permissions={
                "read": "verified",
                "trade": ("allowed_by_broker" if account.get("trade_allowed")
                          else "blocked_by_broker"
                          if account.get("trade_allowed") is False else "unknown"),
                "withdraw": "unknown",
            },
            balances_present=account.get("balance") is not None,
            terminal_path=actual_terminal_path or resolved_path,
            terminal_connected=_as_bool(terminal.get("connected")),
            evidence=[f"probe:mt5:trade_mode={mode}",
                      f"terminal:{(terminal.get('company') or '')}"],
        )


class CexProbe:
    """Read-only CEX verification through the existing venue adapters.

    The adapter is constructed with explicit credentials, never with the vault
    fallback, so a scan cannot silently pass using the deployment's own keys.
    Only the balance endpoint is called. Trade permission is reported as
    ``unknown`` rather than guessed: an exchange that accepts a read does not
    thereby tell us a key may trade, and the account is not armed either way.
    """

    _VENUES = ("binance", "okx", "bybit")

    def verify(self, *, venue: str, credentials: Mapping[str, Any],
               requested_kind: str = "", server: str = "",
               terminal_path: str = "") -> ProbeResult:
        venue = str(venue or "").strip().lower()
        if venue not in self._VENUES:
            return ProbeResult(
                ok=False, venue=venue, reason="unknown_cex_venue",
                detail=f"unknown CEX venue {venue!r}; use one of "
                       f"{', '.join(self._VENUES)}",
                evidence=["probe:unsupported"])
        try:
            adapter = self._adapter(venue, credentials or {}, requested_kind)
        except Exception as exc:  # noqa: BLE001 - a bad credential shape is a refusal
            return ProbeResult(
                ok=False, venue=venue, reason="cex_credentials_invalid",
                detail=str(exc), evidence=["probe:invalid"])

        try:
            result = adapter.fetch_balances()
        except Exception as exc:  # noqa: BLE001 - network/venue failure is honest
            log.warning("CEX probe failed", extra={"venue": venue})
            return ProbeResult(
                ok=False, venue=venue, reason="cex_probe_failed",
                detail=f"{venue} did not answer the read-only probe: {exc}",
                evidence=["probe:error"])
        if not result.get("ok"):
            return ProbeResult(
                ok=False, venue=venue, reason="cex_credentials_rejected",
                detail=str(result.get("error") or
                           f"{venue} rejected the credentials"),
                evidence=["probe:rejected"])

        balances = result.get("balances") or {}
        assets = sorted(str(asset) for asset in balances)[:25]
        return ProbeResult(
            ok=True, venue=venue,
            login=str((credentials or {}).get("login") or ""),
            display_name=f"{venue} account",
            permissions={"read": "verified", "trade": "unknown",
                         "withdraw": "unknown"},
            assets=assets,
            balances_present=bool(balances),
            evidence=[f"probe:cex:{venue}:balances"],
        )

    @classmethod
    def _adapter(cls, venue: str, credentials: Mapping[str, Any],
                 requested_kind: str) -> Any:
        from execution.cex.venues import BinanceVenue, BybitVenue, OKXVenue

        mode = "testnet" if str(requested_kind) == "demo" else "live"
        key = str(credentials.get("api_key") or "")
        secret = str(credentials.get("api_secret") or "")
        if venue == "okx":
            return OKXVenue(mode=mode, api_key=key, api_secret=secret,
                            passphrase=str(credentials.get("passphrase") or ""))
        if venue == "binance":
            return BinanceVenue(mode=mode, api_key=key, api_secret=secret)
        return BybitVenue(mode=mode, api_key=key, api_secret=secret)


def _last_json_object(text: str) -> Optional[Dict[str, Any]]:
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> Optional[bool]:
    if value is None:
        return None
    return bool(value)


# ---------------------------------------------------------------------------
# Classification helpers
# ---------------------------------------------------------------------------


def _rule_value(policy: Mapping[str, Any], name: str) -> Any:
    raw = (policy or {}).get(name)
    if isinstance(raw, Mapping):
        return raw.get("value")
    return raw


def _policy_in_force(policies: Iterable[Mapping[str, Any]], *,
                     provider: str, program: str, server: str,
                     on: Optional[str] = None) -> Optional[Mapping[str, Any]]:
    """The most specific policy for a provider/program/server that is in force.

    The window test is done here against the persisted policy dicts rather than
    re-deriving a registry: a persisted row is the durable fact, and an
    in-memory registry may not have been populated yet in this process.
    """
    today = str(on or date.today().isoformat())
    want_provider = str(provider or "").strip()
    want_program = str(program or "").strip()
    want_server = str(server or "").strip().casefold()
    exact: Optional[Mapping[str, Any]] = None
    neutral: Optional[Mapping[str, Any]] = None
    for policy in policies or ():
        if str(policy.get("provider") or "").strip() != want_provider:
            continue
        if str(policy.get("program") or "").strip() != want_program:
            continue
        if policy.get("_unreadable"):
            continue
        starts = str(policy.get("effective_from") or "")
        ends = str(policy.get("effective_until") or "")
        if starts and starts > today:
            continue
        if ends and ends < today:
            continue
        srv = str(policy.get("server") or "").strip().casefold()
        if srv == want_server and srv:
            exact = policy
        elif not srv and neutral is None:
            neutral = policy
    return exact if exact is not None else neutral


def _known_terms(policy: Mapping[str, Any]) -> Dict[str, Any]:
    names = ("profit_target", "daily_loss_limit", "max_drawdown",
             "minimum_trading_days", "max_leverage")
    terms = {name: _rule_value(policy, name) for name in names}
    terms["account_size"] = policy.get("account_size")
    terms["policy_version"] = policy.get("policy_version")
    terms["server"] = policy.get("server")
    terms["drawdown_type"] = (policy.get("drawdown_type")
                              if not isinstance(policy.get("drawdown_type"), Mapping)
                              else policy["drawdown_type"].get("value"))
    return terms


def _missing_rules(policy: Mapping[str, Any]) -> List[str]:
    declared = policy.get("missing_rules")
    if isinstance(declared, list):
        return [str(name) for name in declared]
    return [name for name in ("profit_target", "daily_loss_limit",
                              "max_drawdown", "minimum_trading_days",
                              "max_leverage")
            if _rule_value(policy, name) is None]


# ---------------------------------------------------------------------------
# Domain service
# ---------------------------------------------------------------------------


class SmartAccountOnboarding:
    """The one engine the Accounts page talks to."""

    def __init__(self, *, scans: Optional[OnboardingRepository] = None,
                 memory: Optional[OnboardingRepository] = None,
                 registry: Optional[AccountRegistryRepository] = None,
                 providers: Optional[ExternalProviderRepository] = None,
                 challenges: Optional[ChallengeRepository] = None,
                 probes: Optional[Mapping[str, Any]] = None,
                 ttl_seconds: int = DEFAULT_SCAN_TTL_SECONDS) -> None:
        repo = scans or OnboardingRepository()
        self._scans = repo
        self._memory = memory or repo
        self._registry = registry or AccountRegistryRepository()
        self._providers = providers or ExternalProviderRepository()
        self._challenges = challenges or ChallengeRepository()
        self._probes = dict(probes or {"mt5": MT5Probe(), "cex": CexProbe()})
        self.ttl_seconds = int(ttl_seconds)

    # -- discovery ------------------------------------------------------

    def discover(self, *, owner_user_id: str, source: str,
                 requested_kind: str = "real", hint: str = "",
                 venue: str = "") -> Dict[str, Any]:
        source = self._source(source)
        requested_kind = self._kind(requested_kind)
        hint = str(hint or "").strip()
        venue = str(venue or "").strip().lower()

        candidates: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for row in self._memory.find_servers(source=source, hint=hint):
            self._add_candidate(candidates, {
                "provider": row.get("provider") or "",
                "venue": row.get("venue") or "",
                "server": row.get("server") or "",
                "account_kind": row.get("account_kind") or "",
                "connector": row.get("connector") or
                             SOURCES[source]["connector"],
                "confidence": "verified",
                "sources": ["provider_server_memory"],
                "last_verified_at": row.get("last_verified_at"),
                "hits": row.get("hits"),
            })

        # Registered providers: a provider row says which venues it supports,
        # never which server a given login lives on. It is a discovery hint,
        # not evidence of a challenge programme.
        try:
            provider_rows = self._providers.list_all()
        except Exception:  # noqa: BLE001 - discovery degrades, it does not fail
            log.warning("provider catalog unavailable during discovery")
            provider_rows = []
        for row in provider_rows:
            supported = [str(v).lower() for v in (row.get("supported_venues") or [])]
            if supported and not set(supported) & set(SOURCES[source]["venues"]):
                continue
            if venue and supported and venue not in supported:
                continue
            if not self._hint_matches(hint, row.get("name"), ""):
                continue
            self._add_candidate(candidates, {
                "provider": row.get("name") or row.get("provider_id") or "",
                "venue": supported[0] if supported else venue,
                "server": "",
                "account_kind": ("challenge" if requested_kind == "challenge"
                                 else (row.get("supported_accounts") or [""])[0]),
                "connector": SOURCES[source]["connector"],
                "confidence": "registered",
                "sources": ["provider_registry"],
                "last_verified_at": None,
                "hits": 0,
            })

        # Persisted challenge policies name real provider/server pairs. They are
        # evidence that the pair *exists*, never that this account belongs to it.
        try:
            policies = self._challenges.load_policies()
        except Exception:  # noqa: BLE001 - same reason as above
            log.warning("challenge policy catalog unavailable during discovery")
            policies = []
        if source == "mt5":
            for policy in policies:
                if policy.get("_unreadable"):
                    continue
                provider = str(policy.get("provider") or "").strip()
                server = str(policy.get("server") or "").strip()
                if not provider or not server:
                    continue
                if not self._hint_matches(hint, provider, server):
                    continue
                self._add_candidate(candidates, {
                    "provider": provider,
                    "venue": "mt5",
                    "server": server,
                    "account_kind": "challenge",
                    "connector": SOURCES[source]["connector"],
                    "confidence": "policy",
                    "sources": ["challenge_policy_catalog"],
                    "last_verified_at": None,
                    "hits": 0,
                })

        ordered = sorted(
            candidates.values(),
            key=lambda c: ({"verified": 0, "policy": 1,
                            "registered": 2}.get(c["confidence"], 3),
                           -(c.get("hits") or 0), c["provider"], c["server"]))

        return {
            "ok": True,
            "source": source,
            "requested_kind": requested_kind,
            "connector": {
                "id": SOURCES[source]["connector"],
                "read_only": True,
                "venues": list(SOURCES[source]["venues"]),
            },
            "candidates": ordered,
            "needs": self._needs(source, requested_kind, venue, ordered),
            "questions": self._questions(source, requested_kind, venue, ordered),
            "discovery_inputs": {"hint": hint, "venue": venue},
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    # -- scan -----------------------------------------------------------

    def scan(self, *, owner_user_id: str, source: str, requested_kind: str,
             venue: str = "", credentials: Optional[Mapping[str, Any]] = None,
             provider: str = "", server: str = "", login: str = "",
             display_name: str = "",
             provider_product_type: str = "",
             tournament_template_id: str = "") -> Dict[str, Any]:
        owner_user_id = self._owner(owner_user_id)
        source = self._source(source)
        requested_kind = self._kind(requested_kind)
        credentials = dict(credentials or {})
        selected_product = _fortraders_product_type(
            provider_product_type, source)

        venues = SOURCES[source]["venues"]
        venue = str(venue or (venues[0] if len(venues) == 1 else "")).strip().lower()
        if venue not in venues:
            raise OnboardingError(
                "invalid_venue", "invalid_venue",
                f"{source} accounts use one of {', '.join(venues)}; got {venue!r}",
                status=400)

        probe = self._probes.get(source)
        required = CredentialService().required_fields(venue)
        if (source == "mt5" and probe is not None
                and getattr(probe, "enabled", None) is False):
            required = [name for name in required if name != "password"]
        missing = [name for name in required
                   if not str(credentials.get(name, "")).strip()]
        if "login" not in required and not str(
                login or credentials.get("login") or "").strip():
            missing.append("login")
        venue_login = str(login or credentials.get("login") or "").strip()
        if missing:
            raise OnboardingError(
                "credentials_incomplete", "credentials_incomplete",
                "missing required field(s): " + ", ".join(missing),
                status=400, payload={"missing_fields": missing,
                                     "required_fields": required})

        if probe is None:
            raise OnboardingError(
                "no_connector", "no_connector",
                f"no read-only connector is configured for {source!r}",
                status=503)

        result: ProbeResult = probe.verify(
            venue=venue, credentials=credentials,
            requested_kind=requested_kind, server=server)

        # The probe's own reading of identity wins over the form when it has
        # one: an MT5 account reports its login and server, and a scan must
        # describe the account that answered, not the one that was typed.
        effective_login = result.login or venue_login
        effective_server = result.server or str(server or "").strip()
        observed_provider = str(result.provider or "").strip()
        provider_basis = (
            "user_asserted" if provider else
            "probe" if result.ok and observed_provider else
            "unknown"
        )
        effective_provider = str(provider or observed_provider or "").strip()
        effective_display = str(display_name or result.display_name or "").strip()
        if selected_product is not None:
            from providers.fortraders_catalog import (
                PROVIDER_NAME,
                is_fortraders_provider,
            )

            if result.ok and observed_provider:
                if not is_fortraders_provider(observed_provider):
                    raise OnboardingError(
                        "provider_product_provider_mismatch",
                        "provider_product_provider_mismatch",
                        "the verified MT5 company is not For Traders",
                        status=409,
                    )
                effective_provider = PROVIDER_NAME
                provider_basis = "probe"
            elif not is_fortraders_provider(effective_provider):
                raise OnboardingError(
                    "provider_product_provider_mismatch",
                    "provider_product_provider_mismatch",
                    "a ForTraders product type requires the ForTraders provider",
                    status=400,
                )
            else:
                effective_provider = PROVIDER_NAME
                provider_basis = "user_asserted"

        template_provider = (
            observed_provider if result.ok and observed_provider
            else effective_provider
        )
        selected_template = _tournament_template(
            tournament_template_id,
            source=source,
            venue=venue,
            requested_kind=requested_kind,
            provider=template_provider,
        )
        if selected_template is not None and result.ok and observed_provider:
            from providers.fortraders_catalog import PROVIDER_NAME

            effective_provider = PROVIDER_NAME
            provider_basis = "probe"

        binding: Optional[Mapping[str, Any]] = None
        policy: Optional[Mapping[str, Any]] = None
        if requested_kind == "challenge":
            binding = self._binding(effective_login, effective_server)
            if binding is not None:
                if selected_product is not None:
                    from providers.fortraders_catalog import is_fortraders_provider

                    if not is_fortraders_provider(
                            str(binding.get("provider") or "")):
                        raise OnboardingError(
                            "provider_product_provider_mismatch",
                            "provider_product_provider_mismatch",
                            "the account is bound to a different provider",
                            status=409,
                        )
                policy = _policy_in_force(
                    self._safe_policies(),
                    provider=str(binding.get("provider") or effective_provider),
                    program=str(binding.get("program") or ""),
                    server=effective_server)

        classification = self._classify(
            requested_kind=requested_kind, result=result,
            binding=binding, policy=policy)
        if (selected_template is not None and result.ok
                and classification["account_kind"] != selected_template["account_kind"]):
            raise OnboardingError(
                "tournament_template_account_kind_mismatch",
                "tournament_template_account_kind_mismatch",
                "the verified MT5 account kind does not match the monthly "
                "tournament template",
                status=409,
            )
        if classification["account_kind"] == "challenge":
            effective_provider = str(binding.get("provider") or effective_provider)
        program = (
            str(binding.get("program") or "")
            if binding is not None
            and classification["account_kind"] == "challenge"
            else ""
        )

        verification = self._verification(result)
        permissions = dict(result.permissions or {
            "read": "unverified", "trade": "unknown", "withdraw": "unknown"})
        uncertainties = self._uncertainties(
            result=result, classification=classification,
            requested_kind=requested_kind, venue_login=venue_login,
            effective_login=effective_login, policy=policy,
            requested_server=str(server or "").strip(),
            effective_server=effective_server)
        refusals = list(classification.get("refusals") or [])
        requires_ack = (
            (not result.ok)
            or (not classification["confirmed"])
            or (selected_template is not None and provider_basis != "probe")
        )
        approval = {
            "allowed": not refusals,
            "refusals": refusals,
            "requires_acknowledgement": requires_ack,
            "arms_trading": False,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

        now = datetime.now(timezone.utc)
        expires_at = now.timestamp() + self.ttl_seconds
        report = {
            "source": source,
            "requested_kind": requested_kind,
            "account_kind": classification["account_kind"],
            "kind_basis": classification["basis"],
            "kind_confirmed": classification["confirmed"],
            "kind_reason": classification["reason"],
            "identity": {
                "venue": venue,
                "venue_login": effective_login,
                "venue_server": effective_server,
                "provider": effective_provider,
                "provider_basis": provider_basis,
                "provider_observed": observed_provider,
                "program": program,
                "provider_product_type": (
                    selected_product.id if selected_product is not None else ""),
                "provider_program_type": (
                    selected_product.program_type
                    if selected_product is not None else ""),
                "provider_product_type_basis": (
                    "user_asserted" if selected_product is not None else ""),
                "tournament_template_id": (
                    selected_template["id"] if selected_template is not None else ""),
                "display_name": effective_display,
                "currency": result.currency,
            },
            "connector": SOURCES[source]["connector"],
            "verification": verification,
            "permissions": permissions,
            "risk_rules": {
                "known": policy is not None,
                "terms": _known_terms(policy) if policy is not None else {},
                "missing": _missing_rules(policy) if policy is not None else [],
                "source": ("challenge_policy_catalog"
                           if policy is not None else ""),
            },
            "evidence": self._evidence(result, binding, policy),
            "uncertainties": uncertainties,
            "approval": approval,
            "probe": result.as_dict(),
            "scanned_at": now.isoformat(),
            "expires_at": expires_at,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

        stored = self._scans.create_scan({
            "owner_user_id": owner_user_id,
            "source": source,
            "requested_kind": requested_kind,
            "account_kind": classification["account_kind"],
            "venue": venue,
            "venue_login": effective_login,
            "venue_server": effective_server,
            "provider": effective_provider,
            "program": program,
            "status": "scanned",
            "verification": verification["status"],
            "report": report,
            "expires_at": expires_at,
        })
        return {
            "ok": True,
            "scan_id": stored["scan_id"],
            "report": report,
            "expires_at": expires_at,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    def register_unverified(self, *, owner_user_id: str, source: str,
                            venue: str, venue_login: str,
                            venue_server: str = "", account_kind: str = "",
                            provider: str = "",
                            provider_product_type: str = "",
                            tournament_template_id: str = "",
                            display_name: str = "",
                            venue_currency: str = "USD") -> Dict[str, Any]:
        """Register an asserted account identity without probing credentials.

        A challenge declaration still needs its matching login/server binding and
        an in-force policy; skipping credential verification must not skip the
        risk-policy boundary.
        """
        owner_user_id = self._owner(owner_user_id)
        source = self._source(source)
        if source == "mt5":
            # Step 4: direct unverified MT5 registration is closed.
            # The unified entry (POST /accounts/mt5/register) is the
            # sole MT5 path; CEX keeps this route because the unified
            # entry registers MT5 only.
            raise OnboardingError(
                "mt5_direct_registration_closed",
                "mt5_direct_registration_closed",
                "direct MT5 registration is closed; link the account "
                "through the unified MT5 entry",
                status=410,
                payload={"unified_entry": "POST /accounts/mt5/register"})
        venue = str(venue or "").strip().lower()
        if venue not in SOURCES[source]["venues"]:
            raise OnboardingError(
                "invalid_venue", "invalid_venue",
                f"{source} accounts use one of "
                f"{', '.join(SOURCES[source]['venues'])}; got {venue!r}",
                status=400)

        login = str(venue_login or "").strip()
        server = str(venue_server or "").strip()
        if not login:
            raise OnboardingError(
                "invalid_account", "invalid_account",
                "an account needs the venue login it identifies by", status=400)
        if source == "mt5" and not server:
            raise OnboardingError(
                "invalid_account", "invalid_account",
                "venue_server is required for an MT5 account", status=400)

        requested_kind = str(account_kind or "").strip().lower()
        if requested_kind and requested_kind not in ACCOUNT_KINDS:
            raise OnboardingError(
                "invalid_account_kind", "invalid_account_kind",
                f"account kind must be one of {', '.join(ACCOUNT_KINDS)}; "
                f"got {requested_kind!r}")
        selected_product = _fortraders_product_type(
            provider_product_type, source)

        effective_provider = str(provider or "").strip()
        program = ""
        kind_basis = "asserted" if requested_kind else "unclassified"
        if selected_product is not None:
            from providers.fortraders_catalog import is_fortraders_provider

            if not is_fortraders_provider(effective_provider):
                raise OnboardingError(
                    "provider_product_provider_mismatch",
                    "provider_product_provider_mismatch",
                    "a ForTraders product type requires the ForTraders provider",
                    status=400,
                )
        selected_template = _tournament_template(
            tournament_template_id,
            source=source,
            venue=venue,
            requested_kind=requested_kind,
            provider=effective_provider,
        )
        if requested_kind == "challenge":
            if source != "mt5":
                raise OnboardingError(
                    "invalid_account_kind", "invalid_account_kind",
                    "challenge accounts require an MT5 account")
            binding = self._binding(login, server)
            if binding is None:
                raise OnboardingError(
                    "challenge_requires_binding", "challenge_requires_binding",
                    "a challenge account needs a binding for this login and "
                    "server; a server name is not evidence", status=409)
            effective_provider = str(binding.get("provider") or "").strip()
            if selected_product is not None:
                from providers.fortraders_catalog import is_fortraders_provider

                if not is_fortraders_provider(effective_provider):
                    raise OnboardingError(
                        "provider_product_provider_mismatch",
                        "provider_product_provider_mismatch",
                        "the account is bound to a different provider",
                        status=409,
                    )
            program = str(binding.get("program") or "").strip()
            policy = _policy_in_force(
                self._safe_policies(), provider=effective_provider,
                program=program, server=server)
            if policy is None:
                raise OnboardingError(
                    "challenge_requires_policy", "challenge_requires_policy",
                    "the account binding has no matching policy in force; "
                    "unknown challenge rules remain restrictive", status=409)
            if requested_kind == "challenge":
                kind_basis = "binding+policy"

        try:
            from accounts.registry import AccountRegistry

            registry = AccountRegistry(self._registry)
            account_values = {
                "owner_user_id": owner_user_id,
                "display_name": str(display_name or "").strip(),
                "venue_currency": str(venue_currency or "USD").strip() or "USD",
                "provider": effective_provider,
                "program": program,
                "provider_product_type": (
                    selected_product.id if selected_product is not None else ""),
                "tournament_template_id": (
                    selected_template["id"] if selected_template is not None else ""),
                "binding_source": "direct:unverified_assertion",
            }
            if venue == "mt5":
                account = registry.register(
                    venue=venue, venue_login=login, venue_server=server,
                    **account_values)
            else:
                account = registry.register_cex(
                    venue=venue, venue_login=login, **account_values)
        except PermissionError as exc:
            raise OnboardingError("account_conflict", "account_conflict",
                                  str(exc), status=409) from exc
        except ValueError as exc:
            raise OnboardingError("invalid_account", "invalid_account",
                                  str(exc), status=400) from exc

        # Declared state (step 2): an MT5 identity asserted without
        # credentials is stored_unverified on the row itself --
        # badged, and blocked from consent/worker until the device
        # re-verifies stored credentials. Never a silent middle state.
        if venue == "mt5":
            from accounts import verification as verification_state

            record = verification_state.stored_unverified_record(
                verification_state.REASON_DIRECT_REGISTRATION)
            if verification_state.persist(
                    self._registry, account["account_id"], record):
                account = {**account, "verification": record}

        return {
            "ok": True,
            "account": account,
            "account_kind": requested_kind or "unknown",
            "kind_basis": kind_basis,
            "verification": "unverified",
            "credentials_stored": False,
            "baseline_created": False,
            "arms_trading": False,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    # -- approve --------------------------------------------------------

    def approve(self, *, owner_user_id: str, scan_id: str,
                acknowledge_unverified: bool = False,
                display_name: str = "") -> Dict[str, Any]:
        owner_user_id = self._owner(owner_user_id)
        stored = self._scans.get_scan(scan_id)
        if stored is None:
            raise OnboardingError("unknown_scan", "unknown_scan",
                                  "no such onboarding scan", status=404)
        if stored["owner_user_id"] != owner_user_id:
            raise OnboardingError("not_owner", "not_owner",
                                  "this scan belongs to another user",
                                  status=403)

        report = stored.get("report") or {}
        if stored["status"] == "approved":
            account = self._registry.get(stored.get("approved_account_id") or "")
            return {
                "ok": True, "approved": True, "idempotent": True,
                "scan_id": scan_id, "account": account,
                "credentials_stored": False,
                "message": ("this scan was already approved; no second account "
                            "was created"),
                "is_authorisation": IS_AUTHORISATION,
                "trade_authority": TRADE_AUTHORITY,
            }

        now_ts = datetime.now(timezone.utc).timestamp()
        if stored["status"] == "expired" or now_ts > float(stored.get("expires_at") or 0):
            self._scans.expire_scan(scan_id)
            raise OnboardingError(
                "scan_expired", "scan_expired",
                "this scan has expired; scan again so the report describes "
                "the credentials as they are now", status=410)

        approval = report.get("approval") or {}
        refusals = list(approval.get("refusals") or [])
        if refusals:
            raise OnboardingError(
                "classification_refused", refusals[0],
                self._refusal_detail(refusals[0]), status=409,
                payload={"refusals": refusals})
        if approval.get("requires_acknowledgement") and not acknowledge_unverified:
            raise OnboardingError(
                "acknowledgement_required", "acknowledgement_required",
                "this account was not fully verified; approve it only by "
                "explicitly acknowledging that, or scan again", status=409,
                payload={"uncertainties": report.get("uncertainties") or []})

        # Step 4: onboarding approval creates no MT5 account. Discovery
        # and scan remain a device-operator tool; the account itself is
        # created only through the unified entry, so it passes the
        # same gates (probe, declared verification state, profile and
        # clearance provisioning). CEX approval is unchanged.
        scan_source = str(report.get("source")
                          or stored.get("source") or "").strip().lower()
        scan_venue = str((report.get("identity") or {}).get("venue")
                         or stored.get("venue") or "").strip().lower()
        if scan_source == "mt5" or scan_venue == "mt5":
            raise OnboardingError(
                "mt5_onboarding_approve_closed",
                "mt5_onboarding_approve_closed",
                "onboarding approval no longer creates an MT5 account; "
                "link it through the unified MT5 entry",
                status=410,
                payload={"unified_entry": "POST /accounts/mt5/register"})

        identity = report.get("identity") or {}
        account_kind = str(report.get("account_kind") or "unknown")
        program = str(identity.get("program") or "")
        verification_status = str((report.get("verification") or {}).get("status")
                                  or "unverified")
        if account_kind == "challenge" and program:
            binding_source = "onboarding:challenge_binding"
        elif verification_status == "verified":
            binding_source = "onboarding:verified_scan"
        else:
            binding_source = "onboarding:unverified_acknowledged"
        try:
            account = self._registry.register(
                venue=str(identity.get("venue") or stored.get("venue") or ""),
                venue_login=str(identity.get("venue_login")
                                or stored.get("venue_login") or ""),
                venue_server=str(identity.get("venue_server")
                                 or stored.get("venue_server") or ""),
                owner_user_id=owner_user_id,
                display_name=str(display_name or identity.get("display_name") or ""),
                venue_currency=str(identity.get("currency") or "USD") or "USD",
                provider=str(identity.get("provider") or ""),
                program=program,
                provider_product_type=str(
                    identity.get("provider_product_type") or ""),
                tournament_template_id=str(
                    identity.get("tournament_template_id") or ""),
                binding_source=binding_source,
            )
        except PermissionError as exc:
            raise OnboardingError("account_conflict", "account_conflict",
                                  str(exc), status=409)
        except ValueError as exc:
            raise OnboardingError("invalid_account", "invalid_account",
                                  str(exc), status=400)

        # Only a genuinely verified pair becomes durable discovery memory. The
        # memory is a fact about the server, not about this user's credentials.
        if verification_status == "verified":
            try:
                self._memory.remember_server(
                    source=str(report.get("source") or stored.get("source") or ""),
                    venue=str(identity.get("venue") or ""),
                    provider=str(identity.get("provider") or ""),
                    server=str(identity.get("venue_server") or ""),
                    account_kind=account_kind,
                    connector=str(report.get("connector") or ""),
                )
            except Exception:  # noqa: BLE001 - memory is an optimisation
                log.warning("provider/server memory write failed",
                            extra={"venue": identity.get("venue")})

        self._scans.mark_approved(scan_id, account["account_id"])
        return {
            "ok": True,
            "approved": True,
            "idempotent": False,
            "scan_id": scan_id,
            "account": account,
            "account_kind": account_kind,
            "verification": verification_status,
            # Onboarding deliberately does not write the vault. Credentials are
            # enrolled through `PUT /accounts/{id}/credentials`, which carries
            # its own entitlement gate -- approving an account must not become
            # a second, ungated way to store an exchange key.
            "credentials_stored": False,
            "next_actions": ["set_credentials", "arm_live_trading_separately"],
            "arms_trading": False,
            "message": ("account added; credentials are enrolled separately and "
                        "live trading remains off until it is armed through the "
                        "Risk Governor"),
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    # -- read surfaces --------------------------------------------------

    def policy(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "sources": [
                {"id": source, **{k: v for k, v in meta.items() if k != "id"}}
                for source, meta in SOURCES.items()
            ],
            "account_kinds": list(ACCOUNT_KINDS),
            "tournament_templates": list_tournament_templates(),
            "scan_ttl_seconds": self.ttl_seconds,
            "probe_environment": {
                "mt5_enabled": bool(getattr(self._probes.get("mt5"), "enabled", False)),
                "cex_enabled": self._probes.get("cex") is not None,
            },
            "guarantees": {
                "challenge_requires_binding_and_policy": True,
                "approval_arms_trading": False,
                "report_contains_credentials": False,
                "memory_stores_credentials": False,
                "unverified_approval_requires_acknowledgement": True,
                "mt5_account_creation": "unified_entry_only",
                "mt5_onboarding_discovery": "device_operator_only",
                "tournament_template_creates_event_binding": False,
                "tournament_template_creates_baseline": False,
            },
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    def servers(self, *, source: str = "", hint: str = "",
                limit: int = 100) -> Dict[str, Any]:
        rows = self._memory.list_memory(source=source, limit=limit)
        if hint:
            needle = str(hint).casefold()
            rows = [row for row in rows
                    if needle in " ".join((row.get("provider") or "",
                                           row.get("server") or "",
                                           row.get("venue") or "")).casefold()]
        return {
            "ok": True,
            "servers": rows,
            "count": len(rows),
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    # -- internals ------------------------------------------------------

    def _source(self, source: str) -> str:
        value = str(source or "").strip().lower()
        if value not in SOURCES:
            raise OnboardingError(
                "invalid_source", "invalid_source",
                f"source must be one of {', '.join(SOURCES)}; got {value!r}")
        return value

    def _kind(self, kind: str) -> str:
        value = str(kind or "").strip().lower()
        if value not in ACCOUNT_KINDS:
            raise OnboardingError(
                "invalid_account_kind", "invalid_account_kind",
                f"account kind must be one of {', '.join(ACCOUNT_KINDS)}; "
                f"got {value!r}")
        return value

    def _owner(self, owner_user_id: str) -> str:
        value = str(owner_user_id or "").strip()
        if not value:
            raise OnboardingError(
                "no_owner", "no_owner",
                "no acting principal could be resolved, so there is no owner "
                "to add the account for; sign in first", status=409)
        return value

    def _binding(self, login: str, server: str) -> Optional[Mapping[str, Any]]:
        try:
            bindings = self._challenges.load_program_bindings()
        except Exception:  # noqa: BLE001 - no evidence is not evidence
            log.warning("challenge binding lookup failed")
            return None
        return find_binding(bindings, login, server)

    def _safe_policies(self) -> List[Dict[str, Any]]:
        try:
            return self._challenges.load_policies()
        except Exception:  # noqa: BLE001
            log.warning("challenge policy lookup failed")
            return []

    @staticmethod
    def _classify(*, requested_kind: str, result: ProbeResult,
                  binding: Optional[Mapping[str, Any]],
                  policy: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
        if requested_kind == "challenge":
            if binding is None:
                return {
                    "account_kind": "unknown", "confirmed": False,
                    "basis": "no_binding",
                    "reason": ("no challenge_program_bindings row matches this "
                               "login and server; a server name is not evidence "
                               "of a challenge programme"),
                    "refusals": ["challenge_requires_binding"],
                }
            if policy is None:
                return {
                    "account_kind": "unknown", "confirmed": False,
                    "basis": "binding_without_policy",
                    "reason": ("a binding names a program, but no matching "
                               "policy is in force; the account cannot be "
                               "graded against unknown terms"),
                    "refusals": ["challenge_requires_policy"],
                }
            return {
                "account_kind": "challenge", "confirmed": True,
                "basis": "binding+policy",
                "reason": ("a recorded binding and an in-force policy both "
                           "identify this account as a challenge account"),
                "refusals": [],
            }

        if result.trade_mode is not None:
            detected = {MT5_TRADE_MODE_DEMO: "demo",
                        MT5_TRADE_MODE_CONTEST: "challenge",
                        MT5_TRADE_MODE_REAL: "real"}.get(result.trade_mode,
                                                         "unknown")
            if detected == "challenge":
                return {
                    "account_kind": "unknown", "confirmed": False,
                    "basis": f"probe:trade_mode={result.trade_mode}",
                    "reason": ("the terminal reports contest mode; a contest "
                               "account needs a recorded binding before it can "
                               "be called a challenge account"),
                    "refusals": ["challenge_requires_binding"],
                }
            if detected == requested_kind:
                return {
                    "account_kind": detected, "confirmed": True,
                    "basis": f"probe:trade_mode={result.trade_mode}",
                    "reason": "the terminal's trade mode matches the declaration",
                    "refusals": [],
                }
            return {
                "account_kind": detected, "confirmed": False,
                "basis": f"probe:trade_mode={result.trade_mode}",
                "reason": (f"the terminal reports {detected}, not the declared "
                           f"{requested_kind}; the evidence wins"),
                "refusals": [],
            }

        # No probe evidence: the kind is the user's declaration and is labelled
        # as such. It is still approvable, but only with an acknowledgement.
        return {
            "account_kind": requested_kind, "confirmed": False,
            "basis": "asserted",
            "reason": ("no read-only evidence of the account kind was "
                       "available; this is the user's declaration"),
            "refusals": [],
        }

    @staticmethod
    def _verification(result: ProbeResult) -> Dict[str, Any]:
        if result.ok:
            status = "verified"
        elif result.probe_available:
            status = "failed"
        else:
            status = "unverified"
        return {
            "status": status,
            "credentials_verified": bool(result.ok),
            "probe_available": bool(result.probe_available),
            "reason": result.reason,
            "detail": result.detail,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _uncertainties(*, result: ProbeResult, classification: Mapping[str, Any],
                       requested_kind: str, venue_login: str,
                       effective_login: str, policy: Optional[Mapping[str, Any]],
                       requested_server: str,
                       effective_server: str) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        if not result.probe_available:
            out.append({"code": "probe_unavailable",
                        "detail": result.detail or "no read-only probe ran"})
        elif not result.ok:
            out.append({"code": "credentials_not_verified",
                        "detail": result.detail or result.reason})
        if not classification["confirmed"] and not classification["refusals"]:
            out.append({"code": "account_kind_unconfirmed",
                        "detail": classification["reason"]})
        if classification["refusals"]:
            out.append({"code": classification["refusals"][0],
                        "detail": classification["reason"]})
        elif requested_kind == "challenge" and policy is None:
            out.append({"code": "risk_rules_unknown",
                        "detail": "no in-force policy terms were found"})
        if result.permissions.get("trade") == "unknown":
            out.append({"code": "trade_permission_unknown",
                        "detail": ("the read-only probe cannot say whether this "
                                   "key may trade; that is not a permission "
                                   "granted by onboarding")})
        if venue_login and result.login and result.login != venue_login:
            out.append({"code": "login_corrected_by_probe",
                        "detail": (f"the form said {venue_login} but the venue "
                                   f"reported {result.login}")})
        if requested_server and effective_server and requested_server != effective_server:
            out.append({"code": "server_corrected_by_probe",
                        "detail": (f"the form said {requested_server} but the "
                                   f"venue reported {effective_server}")})
        return out

    @staticmethod
    def _evidence(result: ProbeResult,
                  binding: Optional[Mapping[str, Any]],
                  policy: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        evidence: List[Dict[str, Any]] = []
        if result.ok:
            evidence.append({"kind": "read_only_probe",
                             "source": result.venue,
                             "facts": list(result.evidence)})
        if binding is not None:
            evidence.append({
                "kind": "challenge_binding",
                "source": "challenge_program_bindings",
                "provider": binding.get("provider") or "",
                "program": binding.get("program") or "",
                "binding_source": binding.get("source") or "",
            })
        if policy is not None:
            evidence.append({
                "kind": "challenge_policy",
                "source": "challenge_policies",
                "provider": policy.get("provider") or "",
                "program": policy.get("program") or "",
                "policy_version": policy.get("policy_version") or "",
                "server": policy.get("server") or "",
            })
        return evidence

    @staticmethod
    def _refusal_detail(reason: str) -> str:
        return {
            "challenge_requires_binding": (
                "a challenge account needs a recorded binding that names its "
                "provider and program; a server name alone is not evidence"),
            "challenge_requires_policy": (
                "the binding names a program whose policy is not in force, so "
                "the account would be graded against unknown terms"),
        }.get(reason, "the scan refused this classification")

    @staticmethod
    def _hint_matches(hint: str, provider: Any, server: Any) -> bool:
        needle = str(hint or "").strip().casefold()
        if not needle:
            return True
        haystack = f"{provider or ''} {server or ''}".casefold()
        return needle in haystack

    @staticmethod
    def _add_candidate(store: Dict[Tuple[str, str], Dict[str, Any]],
                       candidate: Dict[str, Any]) -> None:
        provider = str(candidate.get("provider") or "").strip()
        server = str(candidate.get("server") or "").strip()
        if not provider and not server:
            return
        key = (provider.casefold(), server.casefold())
        existing = store.get(key)
        if existing is None:
            store[key] = candidate
            return
        for source in candidate.get("sources") or []:
            if source not in existing["sources"]:
                existing["sources"].append(source)
        rank = {"verified": 0, "policy": 1, "registered": 2}
        if rank.get(candidate.get("confidence"), 3) < rank.get(
                existing.get("confidence"), 3):
            existing["confidence"] = candidate["confidence"]
        if not existing.get("server") and candidate.get("server"):
            existing["server"] = candidate["server"]
        if not existing.get("account_kind") and candidate.get("account_kind"):
            existing["account_kind"] = candidate["account_kind"]
        existing["hits"] = max(int(existing.get("hits") or 0),
                               int(candidate.get("hits") or 0))

    @staticmethod
    def _needs(source: str, requested_kind: str, venue: str,
               candidates: List[Dict[str, Any]]) -> List[str]:
        fields = CredentialService().required_fields(venue or
                                                     ("mt5" if source == "mt5"
                                                      else "binance"))
        needs = list(fields)
        if not any(c.get("server") for c in candidates) and source == "mt5":
            needs.append("discovery:server")
        if source == "cex":
            needs.append("discovery:venue")
        return sorted(set(needs))

    @staticmethod
    def _questions(source: str, requested_kind: str, venue: str,
                   candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        questions: List[Dict[str, Any]] = []
        if source == "cex" and not venue:
            questions.append({
                "field": "venue",
                "reason": "cex_platform_required",
                "options": list(SOURCES["cex"]["venues"]),
            })
        suggested_server = next((c.get("server") for c in candidates
                                 if c.get("server")), "")
        if source == "mt5":
            questions.append({
                "field": "server",
                "reason": ("prefilled_from_memory" if suggested_server
                           else "server_required"),
                "prefill": suggested_server,
            })
        questions.append({"field": "login", "reason": "account_identity"})
        if source == "mt5":
            questions.append({"field": "password", "reason": "credential",
                              "secret": True})
        else:
            questions.append({"field": "api_key", "reason": "credential"})
            questions.append({"field": "api_secret", "reason": "credential",
                              "secret": True})
            if venue == "okx":
                questions.append({"field": "passphrase", "reason": "credential",
                                  "secret": True})
        if requested_kind == "challenge":
            questions.append({
                "field": "challenge_evidence",
                "reason": "binding_and_policy_required",
                "secret": False,
            })
        return questions
