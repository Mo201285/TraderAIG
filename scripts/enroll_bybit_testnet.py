"""Enrol Bybit TESTNET keys into the bybit-demo vault slots, masked.

Run on the device, inside the live checkout, by the account owner:

    python scripts/enroll_bybit_testnet.py           # enrol (masked prompts)
    python scripts/enroll_bybit_testnet.py --check   # read-only status

The key and secret are read with getpass: they never echo, never
appear in argv, shell history, or output. Only character counts and
set/unset flags are printed. Writes ONLY the two demo slots
(``cex.bybit.demo_api_key`` / ``cex.bybit.demo_api_secret``) that the
``bybit-demo`` profile reads; the live slots are never touched, so
enrolling testnet keys cannot arm the live account. The site form
creates a new registry account with its own slots and does not fill
these, which is why this script exists.

Keys must come from testnet.bybit.com (Spot Trade, read-write, no
wallet/withdraw/transfer). Demo Trading keys (api-demo.bybit.com)
are a different system and will not authenticate here.
"""
from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

KEY_SLOT = "cex.bybit.demo_api_key"
SECRET_SLOT = "cex.bybit.demo_api_secret"
SLOTS = (KEY_SLOT, SECRET_SLOT)


def _clean(raw: str) -> str:
    return "".join(str(raw or "").split())


def status(vault, out: Callable[..., None] = print) -> int:
    out("vault backend:", vault.backend_name())
    out("vault persistable:", vault.is_persistable())
    for slot in SLOTS:
        out("slot", slot, "set:", vault.exists(slot))
    return 0


def enroll(vault,
           prompt: Callable[[str], str] = getpass.getpass,
           confirm: Callable[[str], str] = input,
           out: Callable[..., None] = print) -> int:
    """Masked enrolment. Returns 0 only when both slots are written."""
    status(vault, out)
    if not vault.is_persistable():
        out("ABORT: vault cannot persist on this host; nothing written.")
        return 1
    if any(vault.exists(slot) for slot in SLOTS):
        answer = confirm(
            "Testnet slots already set. Type YES to overwrite: ")
        if answer.strip() != "YES":
            out("ABORT: existing slots left unchanged.")
            return 1
    key = _clean(prompt(
        "Paste the Bybit TESTNET API KEY (masked), then Enter: "))
    out(f"read API key: {len(key)} characters.")
    secret = _clean(prompt(
        "Paste the Bybit TESTNET API SECRET (masked), then Enter: "))
    out(f"read API secret: {len(secret)} characters.")
    if not key or not secret:
        out("ABORT: empty key or secret; nothing written.")
        return 1
    if key == secret:
        out("ABORT: key and secret are identical; nothing written.")
        return 1
    previous = {slot: vault.read(slot) for slot in SLOTS}
    try:
        vault.set(KEY_SLOT, key)
        vault.set(SECRET_SLOT, secret)
    except Exception as exc:  # noqa: BLE001 - rollback, name the failure
        for slot in SLOTS:
            try:
                if previous[slot]:
                    vault.set(slot, previous[slot])
                elif vault.exists(slot):
                    vault.delete(slot)
            except Exception:  # noqa: BLE001 - best-effort rollback
                pass
        out(f"ABORT: write failed ({type(exc).__name__}); "
            "previous slots restored.")
        return 1
    for slot in SLOTS:
        out("slot", slot, "set:", vault.exists(slot))
    out("Done. Values were never printed. Restart the backend so its "
        "vault singleton re-loads, then verify read-only with the CEX "
        "probe: bybit-demo should show a readable balance instead of "
        "401. Enrolment grants no clearance and no execution.")
    return 0


def main(argv: list[str] | None = None) -> int:
    from core.secrets_vault import SecretsVault  # noqa: PLC0415

    args = list(sys.argv[1:] if argv is None else argv)
    if args not in ([], ["--check"]):
        print("usage: enroll_bybit_testnet.py [--check]")
        print("keys are only ever read from masked prompts, never argv")
        return 2
    vault = SecretsVault()
    if args == ["--check"]:
        return status(vault)
    return enroll(vault)


if __name__ == "__main__":
    raise SystemExit(main())
