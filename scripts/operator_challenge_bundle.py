"""Operator bundle: resolve the November Clash challenge policy (v4).

WHAT THIS IS
    A review-first bundle, in the same pattern as operator_live_bundle.py.
    The registered November Clash policy (2026-11-v3) is provider-verified
    except for exactly two rules its own record lists as missing:

        missing_rules(v3) == ["drawdown_type", "instruments.default"]

    For Traders' public documents were re-checked on 2026-11-22 (the
    tournament page's Basic/Additional Rules, help article 10066978, and
    the Tournaments Terms & Conditions). They state "Max Drawdown 10%"
    without specifying the measurement basis, and they publish no
    instrument list for this tournament ("It may include all forex
    instruments or only selected pairs"). Neither rule can therefore be
    provider-verified from public sources.

    This bundle registers v4 = v3 plus two OPERATOR DETERMINATIONS,
    recorded as such in the policy's source fields (never dressed as
    provider terms):

    1. drawdown_type = TRAILING -- the strictest basis. If the provider
       measures statically, trailing enforcement only costs opportunity;
       if the provider measures trailing, a static assumption would let
       the desk breach while believing itself safe. Supporting precedent:
       this provider's October Clash 2026 policy, verified from provider
       documents and registered in this system, uses trailing.
    2. instruments: allowed = [BTCUSD, XAUUSD], default = DENIED -- the
       two symbols this account is provisioned and strategy-validated
       for, with everything else refused; the same structure as the
       provider-verified October Clash instrument policy.

    Residual risk the operator accepts with (2): if the provider scores
    only forex instruments in this tournament, BTCUSD/XAUUSD results may
    not count toward the ranking. Drawdown safety is unaffected.

USAGE
    python -m scripts.operator_challenge_bundle           # dry-run (default)
    python -m scripts.operator_challenge_bundle --apply   # register v4

    Registration persists a new policy row. The running backend loads
    policies at startup, so a backend restart (Host cycle) is required
    before the live desk resolves v4; this script does not restart
    anything.
"""
from __future__ import annotations

import dataclasses
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

PROVIDER = "For Traders"
PROGRAM = "November Clash"
ACCOUNT_SIZE = 100000.0
SERVER = "FTTrading-Server"
NEW_VERSION = "2026-11-v4"

DRAWDOWN_SOURCE = (
    "OPERATOR DETERMINATION 2026-11-22: For Traders' public November Clash "
    "documents state 'Max Drawdown 10%' without specifying the measurement "
    "basis (tournament page Basic/Additional Rules; help article 10066978; "
    "Tournaments Terms & Conditions -- all re-checked 2026-11-22). The "
    "operator adopts TRAILING, the strictest basis, so the desk halts before "
    "a breach under either reading. Precedent: the provider's October Clash "
    "2026 policy, verified from provider documents and registered in this "
    "system, uses drawdown_type=trailing. Yields to any provider document "
    "that states the basis."
)

INSTRUMENTS_SOURCE = (
    "OPERATOR DETERMINATION 2026-11-22: the November Clash page publishes no "
    "instrument list ('It may include all forex instruments or only selected "
    "pairs'); the Tournaments Terms & Conditions say permitted instruments "
    "primarily consist of FOREX unless otherwise specified. The operator "
    "restricts this desk to BTCUSD and XAUUSD -- the symbols tournament MT5 "
    "account 1394844 is provisioned and strategy-validated for in this "
    "system -- with default DENIED for every other symbol, mirroring the "
    "provider-verified October Clash instrument policy structure. Residual "
    "risk accepted by the operator: if the provider scores only forex "
    "instruments, BTCUSD/XAUUSD results may not count toward the ranking; "
    "drawdown safety is unaffected."
)


def build_v4():
    from challenge.policy import DrawdownType, InstrumentPolicy, Restriction
    from challenge.service import challenge_service

    current = challenge_service.policy_for(
        PROVIDER, PROGRAM, account_size=ACCOUNT_SIZE, server=SERVER)
    if current is None:
        raise SystemExit("no policy currently resolves for "
                         f"{PROVIDER}/{PROGRAM}/{ACCOUNT_SIZE}/{SERVER}")
    v4 = dataclasses.replace(
        current,
        policy_version=NEW_VERSION,
        drawdown_type=DrawdownType.TRAILING,
        drawdown_type_source=DRAWDOWN_SOURCE,
        instruments=InstrumentPolicy(
            allowed_symbols=["BTCUSD", "XAUUSD"],
            denied_symbols=[],
            default=Restriction.DENIED,
            source=INSTRUMENTS_SOURCE,
        ),
    )
    return current, v4


def main() -> int:
    apply = "--apply" in sys.argv[1:]
    current, v4 = build_v4()

    print(f"current policy : {current.policy_version} "
          f"(fully_resolved={current.is_fully_resolved})")
    print(f"current missing: {current.missing_rules()}")
    print(f"proposed       : {v4.policy_version} "
          f"(fully_resolved={v4.is_fully_resolved})")
    print(f"proposed missing: {v4.missing_rules()}")
    print("changes vs current:")
    print(f"  drawdown_type : {current.drawdown_type} -> {v4.drawdown_type}")
    print(f"  instruments   : default={current.instruments.default!r} "
          f"allowed={current.instruments.allowed_symbols} -> "
          f"default='denied' allowed=['BTCUSD', 'XAUUSD']")
    if v4.missing_rules():
        print("REFUSING: v4 still has missing rules; nothing to register.")
        return 1
    if not apply:
        print("DRY-RUN: nothing registered. Re-run with --apply to register "
              f"{NEW_VERSION} (a backend restart is then needed for the "
              "running desk to resolve it).")
        return 0

    from challenge.service import challenge_service
    result = challenge_service.register_policy(v4)
    print(f"registered: {result}")
    after = challenge_service.policy_for(
        PROVIDER, PROGRAM, account_size=ACCOUNT_SIZE, server=SERVER)
    print(f"resolves now   : {after.policy_version} "
          f"missing={after.missing_rules()} "
          f"fully_resolved={after.is_fully_resolved}")
    return 0 if after.policy_version == NEW_VERSION else 1


if __name__ == "__main__":
    raise SystemExit(main())
