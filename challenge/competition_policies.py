"""Competition policy builders: Wednesday Clash and the monthly Clash.

One place that turns a competition's published terms into a
``ChallengePolicy`` the registry can hold, so the registration script
and the Host's managed list never re-derive the same numbers in two
places and drift.

Four competition types, and the distinction is load-bearing:

* ``monthly`` -- the month-named tournament (October Clash, November
  Clash, December Clash, ...). Its terms are the November Clash
  policy (2026-11-v4) carried forward: trailing drawdown, 3% daily,
  10% max, and the template's own account size. Only the month name,
  the account login, and the password change. The builder therefore
  resolves the November Clash template from the registry and replaces
  the program, version, and window -- it never re-types the numbers,
  so a correction to v4 flows forward. An explicit size overrides the
  template's size. One exception, by standing owner rule (2026-12-01):
  the SYMBOLS never come from the template. A monthly competition
  always activates Forex + indices + crypto + metal from the fixed
  pairs provider (``operations/pairs.yaml``) -- the template's
  BTCUSD/XAUUSD list is superseded for symbols only. Metal (XAUUSD)
  is in the monthly set by the owner's 2026-12-01 addition.
* ``wednesday`` -- Wednesday Clash, Forex-only, 10% max drawdown,
  every Wednesday year-round. Its terms are built explicitly from
  the provider's tournament card and help article 10066978, because
  there is no earlier Wednesday Clash policy to carry forward.
  Rules the provider does not publish stay UNKNOWN (never
  defaulted); rules the provider establishes do not exist are
  NOT_APPLICABLE with the document cited. The starting balance
  resolves from `WEDNESDAY_EVENT_SIZES` by event date -- the three
  published events are recorded there as sourced facts -- and an
  unlisted event still refuses rather than defaulting.
* ``the5ers`` -- The5ers, the decided second live account: a funded
  program, Forex-only, monitoring-only. Its terms are built
  explicitly by `build_the5ers_policy`: every numeric rule UNKNOWN
  (no The5ers terms are recorded in TraderAIG yet), an empty
  allow-list with default DENIED, and a broker-neutral policy
  (server None) because the MT5 server is unknown until the Hub
  credentials appear on Dec 2. The account size is 0.0 with its
  source stating it is unknown, never a guessed number.
* ``24/7`` -- 24/7 Clash, the weekly For Traders tournament branch
  (7-day cycles, a fresh MT5 account per cycle, same terms as the
  monthly: $100,000, 10% max drawdown, the 31 symbols from the
  provider). Its terms are built explicitly by
  `build_247_clash_policy`: the size resolves from
  `TWENTYFOUR_SEVEN_EVENT_SIZES` by cycle start date, and the policy
  version is per-cycle (`YYYY-MM-DD-v1`) so consecutive cycles never
  collide on the policy key (challenge/policy.py:593 has no window
  in the key). This is a free tournament, NOT the paid 24/7 Trading
  challenge (10% target, 5% static max drawdown, 3% daily) -- no
  rule from that product is imported here.

The opening balance is dynamic per competition, never a hardcoded
default: it resolves from the competition's own policy -- the
monthly builder takes the November template's size, the Wednesday
builder takes the size from the competition's published tournament
card (the operator passes it at registration). Earlier Wednesdays
were $10,000; the Dec 2 and Dec 9 Wednesday Clashes are $100,000
(Dec 9 confirmed from the Hub 2026-12-03 -- see
WEDNESDAY_EVENT_SIZES). An explicit ``--account-size`` always
overrides the resolved size.

The default competition type is ``monthly``: when no type is given,
a registration is a monthly competition (Forex + indices + crypto
+ metal, always).

Nothing here grants live consent or promotes a strategy. A policy
is terms, not authorisation: a Forex-only account governed by a
Wednesday Clash policy stays in monitoring until a Forex strategy
is promoted through governance, because no Forex strategy is
promotion-cleared.
"""
from __future__ import annotations

import dataclasses
from typing import Any, Dict, List, Optional

from challenge.policy import (
    ChallengePolicy,
    DrawdownType,
    InstrumentPolicy,
    Restriction,
    RuleValue,
)

from operations.pairs_provider import pairs_by_class

PROVIDER = "For Traders"
SERVER = "FTTrading-Server"
HELP_ARTICLE_URL = (
    "https://help.fortraders.com/en/articles/10066978-"
    "tournaments-for-traders"
)

DEFAULT_COMPETITION_TYPE = "monthly"
COMPETITION_TYPES = ("monthly", "wednesday", "the5ers", "24/7")

MONTHLY_TEMPLATE_PROGRAM = "November Clash"
MONTHLY_TEMPLATE_VERSION = "2026-11-v4"

#: The5ers program identity. The5ers is the decided second live account
#: (2026-11-27): a funded program, not a For Traders tournament. Its Hub
#: credentials (round 261202) appear only on the start day, Wed Dec 2, so
#: no account number or server is known here -- and none is invented.
THE5ERS_PROVIDER = "The5ers"
THE5ERS_PROGRAM = "The5ers"
#: The The5ers start day, as published: Hub credentials appear Dec 2.
THE5ERS_START = "2026-12-02T14:00"

#: Wednesday Clash starting balances, per published event. The size is
#: dynamic per competition and is never defaulted: the operator used to
#: pass it on every invocation, but the published events are now
#: recorded here as sourced provider facts (same class as the 10%
#: drawdown and the Forex-only rule in `build_wednesday_clash_policy`),
#: so the website form -- which may never accept a size from the
#: browser -- can resolve it server-side. An event date that is not
#: listed here still refuses rather than defaulting: a Wednesday size
#: nobody published is a guess about a real balance.
#: Source: the live For Traders Wednesday Clash tournament page,
#: verified 2026-11-30 (Nov 25 event $10,000; Dec 2 event $100,000).
#: The Dec 9 size ($100,000) was confirmed from the Tournaments Hub
#: by the operator on 2026-12-03 (the provider's help article defers
#: per-event sizes to the Hub; public search only shows the stale
#: $10,000 figure).
WEDNESDAY_EVENT_SIZES: Dict[str, float] = {
    "2026-11-25": 10000.0,
    "2026-12-02": 100000.0,
    "2026-12-09": 100000.0,
}


def wednesday_size_for_event(effective_from: Optional[str]) -> Optional[float]:
    """The published starting balance for a Wednesday Clash event.

    Resolved from the event's start date, never defaulted: an event
    that is not in `WEDNESDAY_EVENT_SIZES` returns None so the caller
    refuses instead of registering a policy with a guessed size.
    """
    raw = str(effective_from or "").strip()
    if len(raw) < 10:
        return None
    return WEDNESDAY_EVENT_SIZES.get(raw[:10])

#: 24/7 Clash starting balances, per published weekly cycle. The size
#: is dynamic per competition and is never defaulted: the four
#: confirmed cycles (Dec 7, 14, 21, 28) are $100,000 each, recorded
#: here as sourced facts from the user (2026-12-03, same terms as the
#: monthly). An event date that is not listed here still refuses
#: rather than defaulting: a 24/7 size nobody published is a guess
#: about a real balance. The cycles are 7 days, 02:01 -> 02:01; the
#: timezone of 02:01 is a working assumption (EET, i.e. 00:01 UTC),
#: to confirm from the tournament card / Hub before the first
#: registration -- see build_247_clash_policy.
TWENTYFOUR_SEVEN_EVENT_SIZES: Dict[str, float] = {
    "2026-12-07": 100000.0,
    "2026-12-14": 100000.0,
    "2026-12-21": 100000.0,
    "2026-12-28": 100000.0,
}


def twentyfour_seven_size_for_event(
        effective_from: Optional[str]) -> Optional[float]:
    """The published starting balance for a 24/7 Clash cycle.

    Resolved from the cycle's start date, never defaulted: a cycle
    that is not in `TWENTYFOUR_SEVEN_EVENT_SIZES` returns None so
    the caller refuses instead of registering a policy with a
    guessed size.
    """
    raw = str(effective_from or "").strip()
    if len(raw) < 10:
        return None
    return TWENTYFOUR_SEVEN_EVENT_SIZES.get(raw[:10])

#: Asset classes a monthly competition always activates, per the
#: standing owner rule of 2026-12-01 ("activate Forex, indices and
#: crypto in the monthly competitions, always"), extended the same day
#: by the owner to add metal (XAUUSD). The set is read from the fixed
#: pairs provider at build time, never typed here and never inherited
#: from the November template: the template's BTCUSD/XAUUSD list is
#: superseded for symbols only, and its other terms (drawdown, daily
#: loss, leverage, ...) still carry forward unchanged. The rule is
#: stable across months: every monthly competition, December or any
#: later month, gets the same four classes from the provider as it
#: stands at registration time.
MONTHLY_CLASSES = ("forex", "indices", "crypto", "metal")


def monthly_symbols() -> List[str]:
    """The symbols a monthly competition always activates.

    The provider's Forex + indices + crypto + metal classes, in that
    order, de-duplicated. A monthly policy never inherits the November
    template's symbol list.
    """
    out: List[str] = []
    for cls in MONTHLY_CLASSES:
        for sym in pairs_by_class(cls):
            if sym not in out:
                out.append(sym)
    return out

WEDNESDAY_PROGRAM = "Wednesday Clash"
TWENTYFOUR_SEVEN_PROGRAM = "24/7 Clash"

#: Per-type facts the registration script and the operator surface
#: read instead of re-deriving them. ``symbols`` is the explicit
#: allow-list for the type; an empty list means the provider
#: publishes no pair list, so nothing is allow-listed (fail-closed).
#: There is deliberately no default account size here: the opening
#: balance is dynamic per competition (monthly: the November
#: template's size; Wednesday: the published tournament card).
#: The monthly entry carries no static symbol list: its symbols are
#: the provider's Forex + indices + crypto + metal, resolved from
#: ``operations/pairs.yaml`` by ``competition_type_info`` at read
#: time, so a versioned provider change reaches registrations
#: without a second edit here.
COMPETITION_TYPE_INFO: Dict[str, Dict[str, Any]] = {
    "monthly": {
        "label": "Monthly Clash",
        "symbols_note": (
            "Forex + indices + crypto + metal, always -- the "
            "provider's four classes (standing owner rule 2026-12-01); "
            "never the November template's BTCUSD/XAUUSD list"),
    },
    "wednesday": {
        "label": "Wednesday Clash",
        "symbols": [],
        "symbols_note": (
            "Forex only; the provider publishes no pair list, so no "
            "symbol is allow-listed and every symbol is refused until "
            "one is published"),
    },
    "24/7": {
        "label": "24/7 Clash",
        "symbols_note": (
            "Forex + indices + crypto + metal, always -- the "
            "provider's four classes (same as monthly); resolved "
            "from the fixed pairs provider at read time, never a "
            "stale static copy"),
    },
    "the5ers": {
        "label": "The5ers",
        "symbols": [],
        "symbols_note": (
            "Forex only; no pair list is published to TraderAIG yet, so "
            "no symbol is allow-listed until the Hub allow-list is "
            "recorded (Phase C gate 4)"),
    },
}


def competition_type_info(competition_type: str) -> Dict[str, Any]:
    """The per-type facts for ``competition_type``.

    The monthly and 24/7 symbols are resolved from the fixed pairs
    provider at read time (``monthly_symbols``), never a stale static
    copy; Wednesday's and The5ers' lists are static empty lists
    (Forex-only, no published pair list). Raises ValueError on an
    unknown type rather than defaulting: a registration that names a
    type nobody defined is a guess about which terms govern a real
    balance.
    """
    key = str(competition_type or "").strip().lower()
    if key not in COMPETITION_TYPE_INFO:
        raise ValueError(
            f"unknown competition type {competition_type!r}; known types "
            f"are {sorted(COMPETITION_TYPE_INFO)}")
    info = dict(COMPETITION_TYPE_INFO[key])
    if key in ("monthly", "24/7"):
        info["symbols"] = monthly_symbols()
    else:
        info["symbols"] = list(COMPETITION_TYPE_INFO[key]["symbols"])
    return info


def symbols_for_competition_type(competition_type: str) -> List[str]:
    """The symbols a competition type trades (the allow-list).

    Monthly: the provider's Forex + indices + crypto + metal
    (standing owner rule 2026-12-01), resolved at read time.
    24/7: the same 31 symbols as monthly, resolved at read time.
    Wednesday: empty --
    Forex-only with no published pair list, so nothing is allow-listed.
    """
    return list(competition_type_info(competition_type)["symbols"])


def build_wednesday_clash_policy(
        *, account_size: Optional[float] = None,
        policy_version: str = "2026-11-v1",
        effective_from: str = "2026-11-25T12:00",
        effective_until: str = "2026-11-26T12:00",
        server: str = SERVER) -> ChallengePolicy:
    """The Wednesday Clash policy, from the provider's published terms.

    Verified provider facts (tournament card + help article 10066978,
    re-checked 2026-11-25): max drawdown 10%, instruments Forex, one
    account per player, fee free, fixed start/end, open strategy
    (trade anytime, any strategy, including around news), 18+,
    hedging / margin-release techniques prohibited. This event:
    Start Nov 25, 12:00 -> End Nov 26, 12:00 (24h).

    The starting balance is per-competition, never a default: the
    Nov 25 event was $10,000 and the Dec 2 event is $100,000. The
    Dec 9 event is $100,000, confirmed from the Hub 2026-12-03 (see
    WEDNESDAY_EVENT_SIZES).
    An explicit size always wins; otherwise it resolves from
    `WEDNESDAY_EVENT_SIZES` by the event's start date. A size for an
    event nobody published refuses rather than defaulting.

    Rules the provider does not publish stay UNKNOWN, never
    defaulted: ``max_leverage`` is unknown because the provider
    terms state no leverage cap, so ``is_fully_specified`` is False
    and ``missing_rules()`` is exactly ``["max_leverage"]``. That is
    the honest report, not a gap to paper over: the account cannot
    be graded on a leverage rule nobody published, and it stays in
    monitoring regardless, because no Forex strategy is cleared.

    Two operator determinations, recorded as such (never dressed as
    provider terms): drawdown_type TRAILING (the provider states
    "Max Drawdown 10%" without specifying the basis; TRAILING is the
    strictest, matching the November Clash v4 precedent) and the
    instrument policy (Forex-only with no published pair list, so
    no symbol is allow-listed and default DENIED refuses everything).
    """
    if account_size is None:
        resolved = wednesday_size_for_event(effective_from)
        if resolved is None:
            raise ValueError(
                "a Wednesday Clash size is never defaulted: it changes "
                "per competition, and no published size is recorded for "
                "this event date -- pass the size from the "
                "competition's published tournament card")
        account_size = resolved
    return ChallengePolicy(
        provider=PROVIDER,
        program=WEDNESDAY_PROGRAM,
        account_type="tournament",
        account_size=float(account_size),
        policy_version=policy_version,
        server=server,
        server_source=(
            "the account's MT5 server, verified from the terminal"),
        effective_from=effective_from,
        effective_until=effective_until,
        effective_window_source=(
            HELP_ARTICLE_URL + " (tournament card: Start Nov 25, 12:00 "
            "-> End Nov 26, 12:00, 24h)"),
        account_size_source=HELP_ARTICLE_URL,
        profit_target=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("a tournament ranks on balance; there is no profit "
                  "target to pass")),
        daily_loss_limit=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("no daily loss limit is published for this "
                  "tournament")),
        max_drawdown=RuleValue.known(0.10, source=HELP_ARTICLE_URL),
        minimum_trading_days=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("a tournament ranks on balance; there is no "
                  "minimum-days rule")),
        max_leverage=RuleValue.unknown(
            note=("the provider terms state no leverage cap for this "
                  "tournament; never defaulted")),
        drawdown_type=DrawdownType.TRAILING,
        drawdown_type_source=(
            "OPERATOR DETERMINATION 2026-11-25: For Traders' public "
            "Wednesday Clash documents state 'Max Drawdown 10%' without "
            "specifying the measurement basis (tournament card; help "
            "article 10066978). The operator adopts TRAILING, the "
            "strictest basis, so the desk halts before a breach under "
            "either reading. Precedent: the provider's November Clash "
            "2026 policy, verified from provider documents and "
            "registered in this system, uses drawdown_type=trailing. "
            "Yields to any provider document that states the basis."),
        margin_level_stop_out=95.0,
        margin_level_stop_out_source=HELP_ARTICLE_URL,
        instruments=InstrumentPolicy(
            allowed_symbols=[],
            denied_symbols=[],
            default=Restriction.DENIED,
            source=(
                "OPERATOR DETERMINATION 2026-11-25: the provider states "
                "the tournament is Forex-only ('It may include all forex "
                "instruments or only selected pairs') and publishes no "
                "pair list, so no symbol is allow-listed; default DENIED "
                "refuses every symbol until a pair list is published. "
                "A Forex-only account stays in monitoring until a Forex "
                "strategy is promoted through governance."),
        ),
        overnight=Restriction.ALLOWED,
        overnight_source=HELP_ARTICLE_URL,
        weekend=Restriction.ALLOWED,
        weekend_source=HELP_ARTICLE_URL,
        notes=(
            "Wednesday Clash (Forex-only, $10,000, 10% max drawdown). "
            "Built explicitly from the provider's tournament card and "
            "help article 10066978; no earlier Wednesday Clash policy "
            "exists to carry forward. A Forex-only account governed by "
            "this policy stays in monitoring -- no live trading -- until "
            "a Forex strategy is promoted through governance."),
    )


def build_247_clash_policy(
        *, account_size: Optional[float] = None,
        policy_version: str = "2026-12-07-v1",
        effective_from: str = "2026-12-07T02:01",
        effective_until: str = "2026-12-14T02:01",
        server: str = SERVER) -> ChallengePolicy:
    """The 24/7 Clash policy, from the provider's published terms.

    The weekly For Traders tournament branch (7-day cycles, a fresh
    MT5 account per cycle), same terms as the monthly Clash:
    $100,000 starting balance, 10% max drawdown, free, one account
    per player, no re-join after drawdown, hedging / margin-release
    techniques prohibited, open strategy. The allow-list is the
    monthly 31 symbols (Forex + indices + crypto + metal from the
    fixed pairs provider), resolved at build time so a governance
    production increase reaches registrations without a second edit.

    This is a FREE tournament, NOT the paid 24/7 Trading challenge
    (10% profit target, 5% static max drawdown, 3% daily loss):
    no rule from that product is imported here -- there is no profit
    target to pass and no daily loss limit published for this
    tournament.

    The starting balance is per-cycle, never a default: the four
    confirmed cycles (Dec 7, 14, 21, 28) are $100,000 each. An
    explicit size always wins; otherwise it resolves from
    `TWENTYFOUR_SEVEN_EVENT_SIZES` by the cycle's start date. A
    size for a cycle nobody published refuses rather than
    defaulting.

    The cycle window is 02:01 -> 02:01 (7 days exactly). The timezone
    of 02:01 is a WORKING ASSUMPTION (EET, i.e. 00:01 UTC),
    consistent with the user's reading of every earlier Clash time
    (14:00 EET) -- it is NOT a verified provider fact; confirm it
    from the tournament card / Hub before the first registration.

    Rules the provider does not publish stay UNKNOWN, never
    defaulted: ``max_leverage`` is unknown because the provider
    terms state no leverage cap, so ``is_fully_specified`` is False
    and ``missing_rules()`` is exactly ``["max_leverage"]``. The
    margin stop-out level is not recorded for this tournament
    (``margin_level_stop_out`` stays None) rather than copied from
    another program's card.

    Two operator determinations, recorded as such (never dressed as
    provider terms): drawdown_type TRAILING (the provider states
    "Max Drawdown 10%" without specifying the basis; TRAILING is the
    strictest, matching the November Clash v4 precedent) and the
    instrument policy (the 31 symbols with default DENIED, so a
    symbol outside the provider's four classes is refused).
    """
    if account_size is None:
        resolved = twentyfour_seven_size_for_event(effective_from)
        if resolved is None:
            raise ValueError(
                "a 24/7 Clash size is never defaulted: it changes "
                "per competition, and no published size is recorded for "
                "this cycle start date -- pass the size from the "
                "competition's published tournament card")
        account_size = resolved
    symbols = monthly_symbols()
    if not symbols:
        raise ValueError(
            "no 24/7 symbols resolve from the fixed pairs provider "
            "(operations/pairs.yaml unreadable?); a 24/7 policy is "
            "never registered with an empty allow-list -- fix the "
            "provider file first")
    return ChallengePolicy(
        provider=PROVIDER,
        program=TWENTYFOUR_SEVEN_PROGRAM,
        account_type="tournament",
        account_size=float(account_size),
        policy_version=policy_version,
        server=server,
        server_source=(
            "the account's MT5 server, verified from the terminal"),
        effective_from=effective_from,
        effective_until=effective_until,
        effective_window_source=(
            "the 24/7 Clash weekly cycle, 02:01 -> 02:01 (7 days); "
            "timezone working assumption EET -- confirm from the "
            "tournament card / Hub before the first registration"),
        account_size_source=(
            "the 24/7 Clash cycle's published starting balance "
            "($100,000 per confirmed cycle, user 2026-12-03)"),
        profit_target=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("a tournament ranks on balance; there is no profit "
                  "target to pass")),
        daily_loss_limit=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("no daily loss limit is published for this "
                  "tournament")),
        max_drawdown=RuleValue.known(0.10, source=HELP_ARTICLE_URL),
        minimum_trading_days=RuleValue.not_applicable(
            source=HELP_ARTICLE_URL,
            note=("a tournament ranks on balance; there is no "
                  "minimum-days rule")),
        max_leverage=RuleValue.unknown(
            note=("the provider terms state no leverage cap for this "
                  "tournament; never defaulted")),
        drawdown_type=DrawdownType.TRAILING,
        drawdown_type_source=(
            "OPERATOR DETERMINATION 2026-12-03: For Traders' public "
            "tournament documents state 'Max Drawdown 10%' without "
            "specifying the measurement basis. The operator adopts "
            "TRAILING, the strictest basis, so the desk halts before "
            "a breach under either reading. Precedent: the provider's "
            "November Clash 2026 policy, verified from provider "
            "documents and registered in this system, uses "
            "drawdown_type=trailing. Yields to any provider document "
            "that states the basis."),
        instruments=InstrumentPolicy(
            allowed_symbols=symbols,
            denied_symbols=[],
            default=Restriction.DENIED,
            source=(
                "STANDING OWNER RULE 2026-12-01 (monthly) applied to "
                "24/7 Clash by the user 2026-12-03: a 24/7 competition "
                "always activates Forex + indices + crypto + metal from "
                "the fixed pairs provider (operations/pairs.yaml); the "
                "set grows as governance produces more. Default DENIED "
                "refuses every symbol outside the provider's four "
                "classes."),
        ),
        overnight=Restriction.ALLOWED,
        overnight_source=HELP_ARTICLE_URL,
        weekend=Restriction.ALLOWED,
        weekend_source=HELP_ARTICLE_URL,
        notes=(
            "24/7 Clash (weekly tournament, $100,000, 10% max "
            "drawdown, the 31 symbols). Built explicitly from the "
            "monthly terms as confirmed by the user 2026-12-03; not "
            "the paid 24/7 Trading challenge (no profit target, no "
            "5% static cap, no daily loss). A 24/7 account stays in "
            "monitoring -- no live trading -- until a strategy is "
            "promoted through governance and the owner grants live "
            "consent."),
    )


def build_monthly_policy(service: Any, *, program: str,
                         policy_version: str,
                         account_size: Optional[float] = None,
                         effective_from: Optional[str] = None,
                         effective_until: Optional[str] = None,
                         server: str = SERVER) -> ChallengePolicy:
    """A monthly Clash policy, carried forward from November Clash v4.

    The monthly competition is the same data as November Clash with
    only the month name changed (October Clash -> November Clash ->
    December Clash -> ...), so the builder resolves the November
    Clash template from the registry -- ignoring its window, so a
    December registration still finds it after November ends -- and
    replaces only the program, version, and window. Every rule
    value is carried over unchanged, and the account size resolves
    from the template itself unless the caller passes one explicitly
    (an explicit size overrides the template's size).

    One exception: the SYMBOLS. By standing owner rule (2026-12-01)
    a monthly competition always activates Forex + indices + crypto
    + metal from the fixed pairs provider, so the builder replaces the
    template's instrument list with the provider's four classes
    (``monthly_symbols``) and never inherits BTCUSD/XAUUSD.

    Raises ValueError when the template does not resolve, or when the
    provider yields no monthly symbols: a monthly policy is never
    invented from defaults, and an unreadable provider fails closed
    rather than registering a policy that allows nothing. Register
    the November Clash policy first.
    """
    resolution = service.resolve_ex(
        PROVIDER, MONTHLY_TEMPLATE_PROGRAM, server=server,
        ignore_window=True)
    template = getattr(resolution, "policy", None)
    if template is None:
        raise ValueError(
            f"no {MONTHLY_TEMPLATE_PROGRAM} template policy resolves "
            f"for {PROVIDER}/{server}; a monthly policy is never "
            "invented from defaults -- register the November Clash "
            "policy first")
    resolved_size = (float(account_size) if account_size is not None
                     else float(template.account_size))
    symbols = monthly_symbols()
    if not symbols:
        raise ValueError(
            "no monthly symbols resolve from the fixed pairs provider "
            "(operations/pairs.yaml unreadable?); a monthly policy is "
            "never registered with an empty allow-list -- fix the "
            "provider file first")
    return dataclasses.replace(
        template,
        program=program,
        policy_version=policy_version,
        account_size=resolved_size,
        effective_from=effective_from,
        effective_until=effective_until,
        effective_window_source=(
            f"the {program} tournament window in UTC, as published "
            "by the provider"),
        window_utc_offset_hours=0.0,
        window_utc_offset_source=(
            "monthly competition windows are UTC: the provider "
            "publishes the window in EET and this builder stores "
            "the UTC instant"),
        instruments=InstrumentPolicy(
            allowed_symbols=symbols,
            denied_symbols=[],
            default=Restriction.DENIED,
            source=(
                "STANDING OWNER RULE 2026-12-01: a monthly competition "
                "always activates Forex + indices + crypto + metal from "
                "the fixed pairs provider (operations/pairs.yaml); the "
                "November Clash v4 template's BTCUSD/XAUUSD list is "
                "superseded for symbols only -- its other terms carry "
                "forward unchanged."),
        ),
        notes=(
            f"Derived from the {MONTHLY_TEMPLATE_PROGRAM} "
            f"{template.policy_version} template by "
            "challenge.competition_policies.build_monthly_policy; "
            "program, version, size, and window replaced, all rule "
            "values carried over unchanged except the instrument "
            "list, which is the provider's Forex + indices + crypto "
            "+ metal (standing owner rule 2026-12-01)."),
    )


def build_the5ers_policy(
        *, policy_version: str = "2026-12-v1",
        effective_from: str = THE5ERS_START,
        effective_until: Optional[str] = None) -> ChallengePolicy:
    """The The5ers policy: Forex-only, monitoring-only, fail-closed.

    The5ers is the decided second live account (2026-11-27), a funded
    program -- not a For Traders tournament. No The5ers terms are
    recorded in TraderAIG yet, so every numeric rule stays UNKNOWN
    (never defaulted) and the policy reports itself restricting: the
    account cannot be graded -- and cannot trade -- until the Hub
    terms are recorded. The instrument policy is Forex-only with an
    empty allow-list and default DENIED, so every symbol is refused
    until the Hub allow-list is recorded (Phase C gate 4).

    The policy is broker-neutral (server None): the MT5 server is
    unknown until the Hub credentials appear on Dec 2, and a policy
    tied to an invented server would silently start deciding another
    broker's account. The account size is 0.0 with its source
    stating it is unknown -- the Hub round 261202 size is not yet
    published, and no size is assumed. The window is open-ended
    (no effective_until): The5ers publishes no end date, and an
    invented one would be a lie in the policy.

    Nothing here grants live consent or promotes a strategy. The
    account stays monitoring-only until the five Phase C gates clear,
    and the EA question is pending in writing -- this builder neither
    answers it nor implies it is answered.
    """
    return ChallengePolicy(
        provider=THE5ERS_PROVIDER,
        program=THE5ERS_PROGRAM,
        account_type="funded",
        account_size=0.0,
        policy_version=policy_version,
        server=None,
        server_source=(
            "broker-neutral: The5ers terms as recorded here are program "
            "terms, not broker terms; the MT5 server is unknown until "
            "the Hub credentials appear (Dec 2)"),
        effective_from=effective_from,
        effective_until=effective_until,
        effective_window_source=(
            "The5ers Hub round 261202 start day (Dec 2); no published "
            "end -- open-ended until the Hub records one"),
        account_size_source=(
            "unknown -- The5ers Hub round 261202 size not yet published "
            "(Hub credentials appear Dec 2); no size assumed"),
        profit_target=RuleValue.unknown(
            note="no The5ers terms recorded in TraderAIG yet"),
        daily_loss_limit=RuleValue.unknown(
            note="no The5ers terms recorded in TraderAIG yet"),
        max_drawdown=RuleValue.unknown(
            note="no The5ers terms recorded in TraderAIG yet"),
        minimum_trading_days=RuleValue.unknown(
            note="no The5ers terms recorded in TraderAIG yet"),
        max_leverage=RuleValue.unknown(
            note="no The5ers terms recorded in TraderAIG yet"),
        drawdown_type=None,
        instruments=InstrumentPolicy(
            allowed_symbols=[],
            denied_symbols=[],
            default=Restriction.DENIED,
            source=(
                "OPERATOR DETERMINATION 2026-12-01: The5ers is Forex-only "
                "under Phase C, and no pair list is published to TraderAIG "
                "yet, so no symbol is allow-listed; default DENIED refuses "
                "every symbol until the Hub allow-list is recorded "
                "(Phase C gate 4)."),
        ),
        notes=(
            "The5ers (funded program, Forex-only, monitoring-only). Built "
            "explicitly by challenge.competition_policies.build_the5ers_"
            "policy; every numeric rule is UNKNOWN until the Hub terms are "
            "recorded, and the allow-list is empty until then. The account "
            "stays in monitoring until the five Phase C gates clear; the "
            "EA question is pending in writing."),
    )


def build_policy(service: Any, *, competition_type: str, program: str,
                 policy_version: str, account_size: Optional[float] = None,
                 effective_from: Optional[str] = None,
                 effective_until: Optional[str] = None,
                 server: str = SERVER) -> ChallengePolicy:
    """Build the policy for one competition registration.

    Dispatches on ``competition_type``: ``monthly`` carries the
    November Clash template forward (the size resolves from the
    template unless one is passed explicitly), ``wednesday`` builds
    explicitly from the provider's published terms (the size resolves
    from the published event table and is never defaulted), ``24/7``
    builds explicitly from the monthly terms for one weekly cycle
    (the size resolves from the per-cycle event table and is never
    defaulted), ``the5ers`` builds the Forex-only, monitoring-only
    The5ers policy.
    """
    key = str(competition_type or "").strip().lower()
    if key == "the5ers":
        return build_the5ers_policy(
            policy_version=policy_version,
            effective_from=effective_from or THE5ERS_START,
            effective_until=effective_until)
    if key == "24/7":
        return build_247_clash_policy(
            account_size=account_size, policy_version=policy_version,
            effective_from=effective_from or "2026-12-07T02:01",
            effective_until=effective_until or "2026-12-14T02:01",
            server=server)
    if key == "wednesday":
        return build_wednesday_clash_policy(
            account_size=account_size, policy_version=policy_version,
            effective_from=effective_from or "2026-11-25T12:00",
            effective_until=effective_until or "2026-11-26T12:00",
            server=server)
    if key == "monthly":
        return build_monthly_policy(
            service, program=program, policy_version=policy_version,
            account_size=account_size, effective_from=effective_from,
            effective_until=effective_until, server=server)
    raise ValueError(
        f"unknown competition type {competition_type!r}; known types "
        f"are {sorted(COMPETITION_TYPE_INFO)}")
