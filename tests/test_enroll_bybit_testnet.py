"""Masked Bybit testnet enrolment: fake vault, fake values only.

No real key is read or written anywhere in this file. The script
must write exactly the two demo slots, never print a value, refuse
empty/identical input, and leave prior slots intact on failure.
"""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_SPEC = importlib.util.spec_from_file_location(
    "enroll_bybit_testnet",
    Path(__file__).resolve().parents[1]
    / "scripts" / "enroll_bybit_testnet.py")
enroll_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(enroll_mod)

FAKE_KEY = "fake-testnet-key-0001"
FAKE_SECRET = "fake-testnet-secret-0002"


class FakeVault:
    def __init__(self, entries=None, persistable=True, fail_on=None):
        self.entries = dict(entries or {})
        self._persistable = persistable
        self.fail_on = fail_on

    def backend_name(self):
        return "fake"

    def is_persistable(self):
        return self._persistable

    def exists(self, slot):
        return slot in self.entries

    def read(self, slot):
        return self.entries.get(slot)

    def set(self, slot, value):
        if slot == self.fail_on:
            raise RuntimeError("simulated write failure")
        self.entries[slot] = value
        return True

    def delete(self, slot):
        return self.entries.pop(slot, None) is not None


def _run(vault, answers, confirm_answer="YES"):
    prompts = []
    lines = []
    queue = list(answers)

    def prompt(text):
        prompts.append(text)
        return queue.pop(0)

    rc = enroll_mod.enroll(
        vault, prompt=prompt,
        confirm=lambda text: confirm_answer,
        out=lambda *a: lines.append(" ".join(str(x) for x in a)))
    return rc, prompts, "\n".join(lines)


def test_enrolls_exactly_the_two_demo_slots_without_printing_values():
    vault = FakeVault()
    rc, prompts, output = _run(vault, [FAKE_KEY, FAKE_SECRET])
    assert rc == 0
    assert vault.entries == {
        "cex.bybit.demo_api_key": FAKE_KEY,
        "cex.bybit.demo_api_secret": FAKE_SECRET,
    }
    assert FAKE_KEY not in output and FAKE_SECRET not in output
    assert all("masked" in p for p in prompts)


def test_whitespace_is_stripped_from_pasted_values():
    vault = FakeVault()
    rc, _, _ = _run(vault, [f"  {FAKE_KEY}\n", f"\t{FAKE_SECRET} "])
    assert rc == 0
    assert vault.entries["cex.bybit.demo_api_key"] == FAKE_KEY
    assert vault.entries["cex.bybit.demo_api_secret"] == FAKE_SECRET


def test_empty_or_identical_input_writes_nothing():
    for answers in (["", FAKE_SECRET], [FAKE_KEY, "  "],
                    [FAKE_KEY, FAKE_KEY]):
        vault = FakeVault()
        rc, _, _ = _run(vault, answers)
        assert rc == 1
        assert vault.entries == {}


def test_unpersistable_vault_aborts_before_prompting():
    vault = FakeVault(persistable=False)
    rc, prompts, _ = _run(vault, [FAKE_KEY, FAKE_SECRET])
    assert rc == 1
    assert prompts == []
    assert vault.entries == {}


def test_overwrite_requires_yes():
    vault = FakeVault(entries={"cex.bybit.demo_api_key": "old"})
    rc, prompts, _ = _run(vault, [FAKE_KEY, FAKE_SECRET],
                           confirm_answer="no")
    assert rc == 1
    assert prompts == []
    assert vault.entries == {"cex.bybit.demo_api_key": "old"}


def test_failed_second_write_restores_previous_slots():
    vault = FakeVault(
        entries={"cex.bybit.demo_api_key": "old-key",
                 "cex.bybit.demo_api_secret": "old-secret"},
        fail_on="cex.bybit.demo_api_secret")
    rc, _, output = _run(vault, [FAKE_KEY, FAKE_SECRET])
    assert rc == 1
    assert vault.entries == {"cex.bybit.demo_api_key": "old-key",
                             "cex.bybit.demo_api_secret": "old-secret"}
    assert FAKE_KEY not in output and FAKE_SECRET not in output


def test_check_mode_is_read_only_and_argv_keys_are_refused(capsys):
    assert enroll_mod.main(["--check"]) == 0
    assert enroll_mod.main([FAKE_KEY]) == 2
    out = capsys.readouterr().out
    assert FAKE_KEY not in out
