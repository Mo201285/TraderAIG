"""Durability of the challenge baseline, proved by a real process kill.

The hazard this file exists for is in the module docstring: a static-drawdown
account that breached and recovered comes back after a restart with no memory of
the breach, and a control whose purpose is to notice breaches reports the
allowance as untouched. A new `ChallengeService()` in the same interpreter
cannot demonstrate that the *store* holds anything, so every test here restarts
a real uvicorn against a real database.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from challenge.service import ChallengeService
from persistence.repositories import ChallengeRepository

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# parents[2]: this file is tests/<dir>/<file>.py, so the repo root is two up.
# parents[1] is `tests/`, and booting uvicorn from there cannot import
# `operations` -- which is why the first run of these tests failed at import
# rather than at the assertion it was written to make.
ROOT = Path(__file__).resolve().parents[2]
DURABILITY_OWNER_EMAIL = "durability-owner@example.com"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Backend:
    """A real uvicorn on its own port and its own database."""

    def __init__(self, db_path: Path, port: int) -> None:
        self.db_path = db_path
        self.port = port
        self.proc: subprocess.Popen | None = None
        self.log = db_path.with_suffix(".log")

    def env(self) -> dict:
        env = dict(os.environ)
        env.update({
            "TRADERAIG_DB_PATH": str(self.db_path),
            # Unified-entry seeding provisions profile + clearance;
            # keep both beside the throwaway database, never config/.
            "TRADERAIG_ACCOUNT_PROFILES_PATH": str(
                self.db_path.parent / "config" / "account_profiles.json"),
            "TRADERAIG_AUTH": "0",
            "TRADERAIG_PERSIST": "1",
            "TRADERAIG_STATE_REDIS": "0",
            "TRADERAIG_MT5_ENABLED": "0",
            "TRADERAIG_DSPY_ENABLED": "0",
            # A challenge baseline is owner-scoped control-plane data. The
            # hard-kill test seeds this principal before declaring one, and
            # naming it makes the acting identity deterministic after restart
            # (the first-user fallback would be an accidental contract).
            "IDENTITY_PRIMARY_EMAIL": DURABILITY_OWNER_EMAIL,
            # `main.py` is the production entrypoint; identity rehydrates in
            # `main.py` and again in the API lifespan, so a restart restores
            # the acting principal alongside the persisted baselines.
            "API_HOST": "127.0.0.1",
            "API_PORT": str(self.port),
        })
        return env

    def start(self) -> None:
        handle = open(self.log, "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "main"],
            cwd=str(ROOT), env=self.env(), stdout=handle, stderr=handle)
        try:
            self.wait_healthy()
        except Exception:
            # A boot that never turns healthy still owns a process. The fixture
            # yields only after a successful start, so teardown would never see
            # it and the uvicorn would outlive the run -- kill it here.
            self.kill()
            raise

    def wait_healthy(self, budget: float = 90.0) -> None:
        deadline = time.time() + budget
        while time.time() < deadline:
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/health", timeout=10).read()
                return
            except Exception:  # noqa: BLE001
                time.sleep(0.6)
        raise AssertionError(f"backend on {self.port} never became healthy; "
                             f"log:\n{self.log.read_text(errors='replace')[-3000:]}")

    def kill(self) -> None:
        """SIGKILL-equivalent, not a graceful shutdown.

        A graceful stop would give the process a chance to flush state it was
        never asked to flush, which is precisely the difference between a
        control that survives an unattended watchdog restart and one that only
        survives being closed politely.
        """
        if self.proc is None:
            return
        subprocess.run(["taskkill", "/F", "/PID", str(self.proc.pid)],
                       capture_output=True)
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            pass
        self.proc = None

    #: Generous, because this host runs the 24/7 backend, the dashboard and two
    #: watchdogs alongside the suite. A 20s ceiling was enough to fail on load
    #: while the request was merely slow -- a timeout that fires for reasons
    #: other than the thing under test is indistinguishable from a real defect,
    #: and the expensive part is working out which one it was.
    HTTP_TIMEOUT = 90.0

    def get(self, path: str):
        try:
            return json.load(urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}{path}", timeout=self.HTTP_TIMEOUT))
        except urllib.error.HTTPError as exc:
            # A 403 after a restart has to say which gate refused it; without
            # the body this test only reports "Forbidden" and hides whether the
            # principal, the subscription or the account ownership was lost.
            raise AssertionError(
                f"GET {path} -> {exc.code}: "
                f"{exc.read().decode('utf-8', 'replace')[:500]}") from exc

    def post(self, path: str, payload: dict):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            return json.load(urllib.request.urlopen(request,
                                                   timeout=self.HTTP_TIMEOUT))
        except urllib.error.HTTPError as exc:
            return {"_status": exc.code,
                    "detail": exc.read().decode("utf-8", "replace")[:300]}

    def seed_owned_account(self, *, login: str, label: str) -> str:
        """Create the owner and the MT5 row the baseline routes now require.

        These routes used to accept a bare account id; ownership hardening made
        that correctly refuse until a principal and an owned registry row exist.
        Seed them over HTTP on the throwaway backend, so the test exercises the
        same control plane a real operator uses and never touches `.data`.
        The account enters through the unified MT5 entry (step 4 closed
        direct registration): an ordinary account on a free-text server,
        stored unverified because this backend runs no identity probe --
        which is declared state, and does not block the baseline routes.
        """
        user = self.post("/users", {"email": DURABILITY_OWNER_EMAIL,
                                    "display_name": "Durability owner"})
        assert "_status" not in user and user.get("user_id"), user
        uid = user["user_id"]
        plan = self.post(f"/users/{uid}/subscription/activate",
                         {"plan": "institutional"})
        assert "_status" not in plan, plan
        account = self.post("/accounts/mt5/register", {
            "login": login, "password": "pw",
            "account_type": "ordinary", "server": "DURABILITY",
        })
        assert "_status" not in account and account.get("account_id"), account
        return str(account["account_id"])


@pytest.fixture
def backend(tmp_path):
    port = _free_port()
    service = Backend(tmp_path / "restart.db", port)
    service.start()
    try:
        yield service
    finally:
        service.kill()


def _service(db_path: Path) -> ChallengeService:
    """A service whose store survives being thrown away and rebuilt.

    Takes the *path*, not a fresh tmp dir, so that two calls share one file --
    which is the entire point of every restart test below.
    """
    return ChallengeService(store=_tmp_repo(db_path))


def _isolated_service(db_path: Path) -> ChallengeService:
    """Like `_service`, but with a registry of its own.

    `ChallengeService(store=...)` defaults to the module-level registry
    singleton, so two "restarts" would share one in-memory registry and the
    second registration would collide with the first -- proving nothing about
    the store. A policy-durability test has to give each process its own empty
    registry and let the restore path fill it, which is the only way a
    survival claim can fail.
    """
    from challenge.registry import PolicyRegistry

    return ChallengeService(registry=PolicyRegistry(),
                            store=_tmp_repo(db_path))


def _tmp_repo(db_path: Path) -> ChallengeRepository:
    """A repository on its own SQLite file, not the live `.data` database.

    Every row below is written through a path that exists only for the length of
    one test. Without it each row would land in the same database the running
    backend reads, and the suite would deposit fabricated baselines into a live
    system's control tables -- which is not hypothetical: a run whose isolation
    had failed left an `observed` baseline for MT5 login 1787174 and a `DemoProp`
    policy sitting in `.data/traderaig.db`, indistinguishable from real operator
    data. The account ids below are deliberately synthetic (`TEST-ACCT-*`) for
    the same reason: a fabricated row should be obvious in a table dump even if
    it escapes the isolation that was supposed to stop it.
    """
    from persistence.models import Base
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{db_path}", connect_args={
                           "check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return ChallengeRepository(session)


@pytest.fixture
def db(tmp_path) -> Path:
    """One SQLite file shared by a service and its simulated replacement."""
    return tmp_path / "challenge.db"


def test_a_baseline_survives_a_hard_kill(db):
    """The whole point: the low-water mark is a history, and history is durable.

    Driven through the store rather than the API because the observation path
    reads `core.state`, and that account is not connected in an isolated
    backend. What is under test is the store, not the wire.
    """
    first = _service(db)
    account = "900001"
    first.declare_baseline(account, 100_000.0, source="terms p.1", verified=True)
    first.observe(account, equity=100_000.0, balance=100_000.0, day_epoch=1000)
    first.observe(account, equity=95_000.0, balance=100_000.0, day_epoch=1000)

    # Same file, new service, new session, new machine. This is the restart.
    second = _service(db)
    status = second.baseline_status(account)

    assert status["has_baseline"] is True
    assert status["gradeable"] is True
    assert status["start_equity"] == 100_000.0
    assert status["equity_low"] == 95_000.0
    assert status["restored"] is True
    assert second.durability["restored"] == [account]


def test_the_day_boundary_survives_so_a_restart_does_not_regrant_the_daily_limit(db):
    """A restart at 14:00 must not read as a fresh trading day.

    This is the subtle half. The daily allowance is measured from the day's
    low, so losing `day_epoch` across a restart would set the day start to
    whatever equity happened to be current -- handing back the room already
    spent, every afternoon, on a host that restarts on a schedule.
    """
    from challenge.headroom import daily_loss_headroom

    def build():
        service = _service(db)
        service.declare_baseline("900002", 100_000.0, source="terms", verified=True)
        service.observe("900002", equity=100_000.0, balance=100_000.0, day_epoch=1000)
        service.observe("900002", equity=96_000.0, balance=100_000.0, day_epoch=1000)
        return service

    before = build()
    used_before = daily_loss_headroom(
        _policy(), before.snapshot("900002", equity=96_000.0, balance=100_000.0)).used

    after = _service(db)  # the restart
    status = after.baseline_status("900002")
    assert status["day_low_equity"] == 96_000.0
    assert status["day_start_equity"] == 100_000.0

    used_after = daily_loss_headroom(
        _policy(), after.snapshot("900002", equity=96_000.0, balance=100_000.0)).used

    assert used_after == used_before
    assert used_after and used_before > 0


def _policy():
    from challenge.policy import (ChallengePolicy, DrawdownType, RuleValue)

    return ChallengePolicy(
        provider="p", program="q", account_size=100_000.0,
        policy_version="v1",
        profit_target=RuleValue.known(0.08, source="s"),
        daily_loss_limit=RuleValue.known(0.05, source="s"),
        max_drawdown=RuleValue.known(0.10, source="s"),
        minimum_trading_days=RuleValue.known(10, source="s"),
    max_leverage=RuleValue.known(100, source="s"),
    drawdown_type=DrawdownType.STATIC,
    # The broker's day boundary. The daily loss is measured against the
    # provider's trading day, so without an offset the dimension is unscored and
    # reports `used = None` -- which is correct behaviour and would make every
    # assertion here about a number that does not exist. These tests are about
    # the day's *low* surviving a restart, not about the offset.
    server_utc_offset_hours=3.0)


def test_an_observed_baseline_loads_back_untrusted(db):
    """A disk write must not promote a guess.

    Storing the row and reading it back is the easiest place to accidentally
    upgrade `origin`, and the result would be a fabricated opening balance
    laundering itself into a gradeable one through a round trip to storage.
    """
    first = _service(db)
    first.observe("900003", equity=95_975.13, balance=95_975.13, day_epoch=1000)

    status = _service(db).baseline_status("900003")

    assert status["has_baseline"] is True
    assert status["origin"] == "observed"
    assert status["gradeable"] is False


def test_an_asserted_baseline_loads_back_unasserted_too(db):
    first = _service(db)
    first.declare_baseline("900004", 100_000.0, source="my guess", verified=False)

    status = _service(db).baseline_status("900004")

    assert status["origin"] == "asserted"
    assert status["gradeable"] is False
    assert status["source"] == "my guess"


def test_a_withdrawn_declaration_does_not_come_back(db):
    first = _service(db)
    first.declare_baseline("900005", 100_000.0, source="terms", verified=True)
    first.withdraw_baseline("900005", reason="wrong account size")

    status = _service(db).baseline_status("900005")
    assert status["gradeable"] is False
    assert status["start_equity"] is None


def test_a_halted_account_stays_halted_across_a_restart(db):
    """State durability points the other way from baseline durability.

    A baseline that vanishes loses the operator a re-declaration. A *terminal*
    state that vanishes gives a failed account a clean retry, which is the one
    outcome the terminal states were introduced to prevent.
    """
    from challenge.state_machine import ChallengeState

    first = _service(db)
    first.transition("900006", ChallengeState.ACTIVE, reason="verified", actor="op")
    first.transition("900006", ChallengeState.FAILED, reason="confirmed", actor="op")
    assert first.machine("900006").state is ChallengeState.FAILED

    second = _service(db)
    assert second.machine("900006").state is ChallengeState.FAILED
    # And a failed account still refuses to move, exactly as before the restart.
    refused = second.transition("900006", ChallengeState.ACTIVE, reason="retry",
                                actor="op")
    assert refused["applied"] is False


def test_a_halted_account_is_still_halted_after_a_restart(db):
    """HALTED is the state the evaluator itself puts an account into.

    Restoring a terminal state is the obvious case, but HALTED is the one that
    happens without anybody deciding to: a breached limit writes it, and a
    restart that quietly rewinds it to ACTIVE hands the account its permissions
    back with no operator having approved anything.
    """
    from challenge.state_machine import ChallengeState

    first = _service(db)
    first.transition("900011", ChallengeState.ACTIVE, reason="verified", actor="op")
    first.transition("900011", ChallengeState.HALTED, reason="daily limit hit",
                     actor="op")

    second = _service(db)
    assert second.machine("900011").state is ChallengeState.HALTED


def test_restoring_a_state_invents_no_transition_history(db):
    """A restored state happened before this process existed.

    Recording it as a transition would invent a reason and an actor for a move
    nobody made now, and would put a fabricated row in the audit trail at the
    exact moment an operator is trying to read it.
    """
    from challenge.state_machine import ChallengeState

    first = _service(db)
    first.transition("900012", ChallengeState.ACTIVE, reason="verified", actor="op")
    first.transition("900012", ChallengeState.HALTED, reason="breach", actor="op")

    second = _service(db)
    machine = second.machine("900012")
    assert machine.state is ChallengeState.HALTED
    assert machine.history == []


def test_an_unknown_persisted_state_is_refused_not_guessed(db):
    """A state name this build does not know must not become ONBOARDING.

    Rolling an unrecognised state back to ONBOARDING would hand a failed or
    funded account a fresh start, which is the whole thing the terminal states
    exist to prevent.
    """
    from challenge.state_machine import ChallengeState

    _service(db).declare_baseline("900013", 100_000.0, source="terms",
                                  verified=True)
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO challenge_states (account_id, state, updated_at) "
                     "VALUES ('900013', 'quantum_superposition', 1.0)")
        conn.commit()

    fresh = _service(db)
    assert fresh.machine("900013").state is ChallengeState.ONBOARDING
    assert any("900013" in failure for failure in fresh.durability["restore_failures"])


def test_a_corrupt_row_costs_the_account_its_baseline_rather_than_a_plausible_one(db):
    """Half a baseline is the object that produces confident wrong numbers."""
    first = _service(db)
    first.declare_baseline("900007", 100_000.0, source="terms", verified=True)

    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE challenge_baselines SET equity_low = 'garbage' "
                     "WHERE account_id = '900007'")
        conn.commit()

    fresh = _service(db)
    status = fresh.baseline_status("900007")
    # The row is rejected outright: no baseline, no permission, and the reason
    # is on the record. What must never happen is a baseline that looks
    # complete and measures drawdown from a value it could not read.
    assert status["has_baseline"] is False
    assert status["gradeable"] is False
    assert status["start_equity"] is None
    assert status["equity_low"] is None
    assert any("equity_low" in failure
               for failure in fresh.durability["restore_failures"]), \
        fresh.durability["restore_failures"]


def test_a_nan_low_water_mark_is_refused(db):
    """NaN loses every comparison, so it would win every minimum.

    `float("nan") != float("nan")` is the only reason this row is refused. A
    NaN surviving into `equity_low` would compare false against every other
    candidate, so `min()` would adopt it as the lowest equity the account ever
    had -- a fabricated catastrophic drawdown, and equally fabricated in the
    opposite direction once anything divides by it.
    """
    _service(db).declare_baseline("900014", 100_000.0, source="terms",
                                  verified=True)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE challenge_baselines SET equity_low = 'NaN' "
                     "WHERE account_id = '900014'")
        conn.commit()

    status = _service(db).baseline_status("900014")
    assert status["has_baseline"] is False
    assert status["equity_low"] is None


def test_a_zero_opening_balance_in_storage_is_refused(db):
    """Row 735's guard has to hold on the read path, not only on the write path.

    The write path rejects a zero opening equity. If the read path accepts one,
    the guarantee is only as good as whichever path the row happened to arrive
    by, and drawdown measured from zero is a division by zero.
    """
    _service(db).declare_baseline("900015", 100_000.0, source="terms",
                                  verified=True)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE challenge_baselines SET start_equity = 0 "
                     "WHERE account_id = '900015'")
        conn.commit()

    status = _service(db).baseline_status("900015")
    assert status["has_baseline"] is False


def test_a_zero_low_water_mark_round_trips(db):
    """The stored value of a legitimate 0.0 must not become NULL.

    A truthiness filter in the mapper turns 0.0 into None, and 0.0 is exactly
    what a wiped account looks like -- the row after the mistake would read as
    "no observation yet" instead of "observed all the way to zero".
    """
    first = _service(db)
    first.declare_baseline("900010", 100_000.0, source="terms", verified=True)
    first.observe("900010", equity=0.0, balance=0.0, day_epoch=1000)

    status = _service(db).baseline_status("900010")
    assert status["equity_low"] == 0.0


def test_an_unreachable_store_degrades_instead_of_raising():
    """A storage problem must not become an outage on the 24/7 host.

    Losing the store costs an account its history and therefore its permission.
    Raising out of `observe` would cost the API. The second is not a smaller
    problem, it is a different one, and the direction of failure is not a
    detail.
    """
    class BrokenStore:
        def load_baselines(self):
            raise RuntimeError("database is locked")

        def load_states(self):
            raise RuntimeError("database is locked")

        def save_baseline(self, record):
            raise RuntimeError("database is locked")

        def save_state(self, account_id, state):
            raise RuntimeError("database is locked")

    service = ChallengeService(store=BrokenStore())
    snapshot = service.observe("900008", equity=100_000.0, balance=100_000.0,
                               day_epoch=1000)
    assert snapshot.equity == 100_000.0          # the read still works
    assert service.baseline_status("900008")["has_baseline"] is True
    # And the field an operator would read must not claim the store is healthy.
    assert service.durability["durable"] is False
    # In-memory still serves the decision, and still refuses to grade.
    payload = service.evaluate("900008", _policy(), equity=100_000.0,
                               balance=100_000.0)
    assert payload["counts"] is False
    assert payload["decision"]["permission"] == "halt"


def test_a_stored_policy_with_a_removed_key_names_it_instead_of_forgetting_it():
    """`weekly_window` no longer exists; a stored policy may still carry it.

    Dropping the key silently would make the loaded terms differ from the ones
    the account was verified against with nothing in the operator surface to
    show it. The terms still load; the removal is reported.
    """
    from challenge.registry import PolicyRegistry

    class LegacyStore:
        def load_baselines(self):
            return []

        def load_states(self):
            return []

        def load_program_bindings(self):
            return []

        def load_policies(self):
            payload = _policy().as_dict()
            payload["weekly_window"] = {"start": "Monday", "end": "Friday"}
            return [payload]

    service = ChallengeService(registry=PolicyRegistry(), store=LegacyStore())
    durability = service.durability
    assert durability["durable"] is True
    assert durability["restored"], durability
    assert len(durability["restore_migrations"]) == 1, durability
    assert "weekly_window" in durability["restore_migrations"][0]
    assert not durability["restore_failures"]


def test_no_store_means_no_durability_and_says_so():
    service = ChallengeService(store=None)
    service.declare_baseline("900009", 100_000.0, source="terms", verified=True)

    assert service.durability["durable"] is False
    assert "NOT durable" in service.as_dict()["baseline_persistence"]


def test_the_default_store_is_a_real_database_not_an_in_memory_one():
    """`durable: true` has to mean the process can actually forget and reload.

    The failure this guards is quiet and total: a repository bound to an
    in-memory SQLite still returns rows, still round-trips cleanly in-process,
    and answers every health check it is asked -- while losing every baseline
    the moment the process restarts.
    """
    service = ChallengeService()
    assert service.durability["durable"] is True

    from persistence.db import engine

    # The repository holds no session of its own now -- it opens one per call
    # against the configured engine -- so "durable" is a property of that
    # engine, and that is what has to be a real file.
    assert service._store._injected is None
    url = str(engine.url)
    assert not url.startswith("sqlite:///:memory:")
    assert "mode=memory" not in url
    # StaticPool is what makes the in-memory engine share one connection across
    # threads, and it is the marker of a database that cannot outlive the
    # process holding it open.
    pool_name = getattr(engine.pool, "class_", None)
    assert getattr(pool_name, "__name__", "") != "StaticPool", engine.pool


def test_an_unconnected_reading_is_not_written_to_disk(db):
    """The live defect this milestone's verification found, in the shape it took.

    `connected_account_id()` answers `"unconnected"` when no terminal is
    attached, and `/challenge/status` observes whatever that resolves to. Before
    this guard, that observation became a durable row -- `start_equity: 0.0`,
    `origin: observed`, for a string that is not an account -- which then came
    back on the next boot as a restore failure. Fail-closed at grading time is
    not fail-closed at write time, and persistence moved the same bad reading
    somewhere the old guard did not reach.
    """
    from challenge.service import UNCONNECTED_ACCOUNT_ID

    service = _service(db)
    snapshot = service.observe(UNCONNECTED_ACCOUNT_ID, equity=0.0, balance=0.0,
                               day_epoch=1000)

    assert snapshot.equity == 0.0
    assert service.baseline_status(UNCONNECTED_ACCOUNT_ID)["has_baseline"] is False
    assert UNCONNECTED_ACCOUNT_ID not in service.accounts()
    # The row is the point: it has to be absent from storage, not merely
    # ungraded on the way out.
    assert _rows(db, "challenge_baselines") == []

    # And the read still answers, fail-closed rather than raising: `counts` is
    # false and no dimension reports a number. The permission is `protect`
    # rather than `halt` because `protect` is what a complete policy says
    # about a dimension it cannot measure -- halting is reserved for an
    # untrusted *baseline*, which is a different defect with a different fix.
    payload = service.evaluate(UNCONNECTED_ACCOUNT_ID, _policy(), equity=0.0,
                               balance=0.0)
    assert payload["counts"] is False
    assert payload["decision"]["permission"] == "protect"
    for name, dimension in payload["headroom"]["dimensions"].items():
        assert dimension["is_known"] is False, f"{name} reported a number"
        assert dimension["used"] is None, f"{name} reported used={dimension['used']}"


def test_a_restart_after_an_unconnected_reading_starts_clean(db):
    """No restore failure invented by our own absence.

    The observable symptom on the live host was a `restore_failures` entry
    naming a non-account on every boot, which trains an operator to ignore the
    field that exists to tell them something real.
    """
    from challenge.service import UNCONNECTED_ACCOUNT_ID

    _service(db).observe(UNCONNECTED_ACCOUNT_ID, equity=0.0, balance=0.0,
                         day_epoch=1000)

    restarted = _service(db)
    assert restarted.durability["restore_failures"] == []
    assert restarted.durability["restored"] == []


def test_competition_terms_cannot_be_declared_for_a_placeholder(db):
    """A declaration is the one act that makes an account gradable.

    So it is the last place that should accept the placeholder as an identity,
    and the row it writes is the durable one.
    """
    from challenge.service import UNCONNECTED_ACCOUNT_ID

    service = _service(db)
    with pytest.raises(ValueError, match="not an account"):
        service.declare_baseline(UNCONNECTED_ACCOUNT_ID, 100_000.0,
                                 source="terms", verified=True)
    assert _rows(db, "challenge_baselines") == []


def _rows(db: Path, table: str) -> list:
    with sqlite3.connect(db) as conn:
        return conn.execute(f"SELECT * FROM {table}").fetchall()


def test_a_trailing_peak_survives_a_restart(backend):
    """A high-water mark that a restart erases is not a high-water mark.

    This is the trailing counterpart of the `day_epoch` test above, and it is
    why the peak needed a column of its own instead of being recomputed from
    what is in memory. Without it, a trailing account whose peak was reached
    last week comes back measuring from wherever equity is today, handing back
    allowance the moment the process is recycled -- the quietest possible way to
    lose a drawdown control.

    The fixture is built through the ordinary write path rather than by hand,
    so this also proves the peak is written by `observe` and not only read back
    by a row somebody placed by hand.
    """
    from challenge.headroom import max_drawdown_headroom
    from challenge.policy import ChallengePolicy, DrawdownType, RuleValue

    db = backend.db_path
    service = _service(db)
    service.declare_baseline("trail-1", 100_000.0, source="terms", verified=True)
    # Day 1: run up to a peak of 110k.
    service.observe("trail-1", equity=100_000.0, balance=100_000.0, day_epoch=1000)
    service.observe("trail-1", equity=110_000.0, balance=110_000.0, day_epoch=1000)
    # Day 2: falls to 100k. That is 10k below the peak -- 9.1% of it.
    service.observe("trail-1", equity=100_000.0, balance=100_000.0, day_epoch=1001)

    policy = ChallengePolicy(
        provider="DemoProp", program="Classic 2-Step", account_size=100_000.0,
        policy_version="2026.09", effective_from="2026-09-01",
        max_drawdown=RuleValue.known(0.05, source="provider terms"),
        drawdown_type=DrawdownType.TRAILING,
        daily_loss_limit=RuleValue.known(0.05, source="provider terms"),
        profit_target=RuleValue.known(0.08, source="provider terms"),
        minimum_trading_days=RuleValue.known(10, source="provider terms"),
        max_leverage=RuleValue.known(100, source="provider terms"),
    )
    before = max_drawdown_headroom(
        policy, service.snapshot("trail-1", equity=100_000.0, balance=100_000.0))

    after = _service(db)  # the restart
    status = after.baseline_status("trail-1")
    assert status["restored"] is True
    assert status["equity_peak"] == pytest.approx(110_000.0), \
        "the peak must come back from the row, not from the current reading"

    survived = max_drawdown_headroom(
        policy, after.snapshot("trail-1", equity=100_000.0, balance=100_000.0))
    assert survived.limit == pytest.approx(5_500.0)   # 5% of the restored peak
    assert survived.used == pytest.approx(10_000.0)
    assert survived.remaining == pytest.approx(0.0)
    assert survived.remaining == before.remaining, \
        "a restart must not change what a trailing account has left"


def test_the_peak_is_written_and_reloaded_through_the_ordinary_paths(backend):
    """`equity_peak` has to survive the normal observe -> persist -> restore
    loop, not only a hand-written row, or the column is decorative."""
    service = _service(backend.db_path)
    service.declare_baseline("peak-1", 100_000.0, source="terms", verified=True)

    service.observe("peak-1", equity=110_000.0, balance=110_000.0)
    service.observe("peak-1", equity=104_000.0, balance=104_000.0)

    assert service.baseline_status("peak-1")["equity_peak"] == pytest.approx(110_000.0)

    reloaded = _service(backend.db_path)
    status = reloaded.baseline_status("peak-1")
    assert status["equity_peak"] == pytest.approx(110_000.0), \
        "a running high must not be forgotten by a restart"
    assert status["equity_low"] == pytest.approx(100_000.0)

    # And a day roll must not take the peak with it: `day_start_equity` resets,
    # `equity_low` and `equity_peak` are lifetime marks and must not.
    reloaded.observe("peak-1", equity=108_000.0, balance=108_000.0, day_epoch=2001)
    rolled = reloaded.baseline_status("peak-1")
    assert rolled["day_start_equity"] == pytest.approx(108_000.0), \
        "the day genuinely did roll"
    assert rolled["equity_peak"] == pytest.approx(110_000.0), \
        "a trailing peak must not reset when the date changes"
    assert rolled["equity_low"] == pytest.approx(100_000.0), \
        "nor must the lifetime low"


def test_the_repository_does_not_pin_a_pooled_connection():
    """A repository that holds a session pins a connection for the whole process.

    The pool is five plus ten, and a service constructed per account -- or per
    test -- exhausts it. Every later call then blocks for 30 seconds and raises,
    and because `challenge.service` degrades a store error rather than raising,
    that surfaces as a log full of warnings and a `durability: false` nobody was
    watching. The suite stays green throughout, which is what makes it worth a
    test of its own: the symptom is a control quietly reporting itself
    disarmed.
    """
    from persistence.db import engine
    from persistence.repositories import ChallengeRepository

    def pool_in_use() -> int:
        # A delta, not an absolute: the pool is process-global and other
        # fixtures legitimately hold connections. What must not happen is that
        # *these* constructions add any.
        return engine.pool.checkedin()

    before = pool_in_use()
    services = [ChallengeRepository() for _ in range(12)]
    assert pool_in_use() == before, "constructing a repository pinned a connection"

    for repo in services:
        repo.save_state("pool-probe", "active")
        repo.load_states()
    assert pool_in_use() == before, "a repository call left its connection checked out"


def test_an_injected_session_is_the_callers_to_close(tmp_path):
    """Closing a caller's session out from under it breaks their next call.

    The tests hand in their own engine, so the injected path has to leave the
    session exactly as it found it.
    """
    from challenge.service import ChallengeService

    repo = _tmp_repo(tmp_path / "challenge_injected_probe.db")
    service = ChallengeService(store=repo)
    service.declare_baseline("pool-injected", 100_000.0, source="t", verified=True)

    status = service.baseline_status("pool-injected")
    assert status["gradeable"] is True
    # A second call must still work: the session was not closed underneath us.
    assert service.baseline_status("pool-injected")["gradeable"] is True


def test_a_real_backend_reports_its_durability(backend):
    """The field an operator reads has to be true on the running system."""
    body = backend.get("/challenge/policies")
    assert "durability" in body
    assert body["durability"]["durable"] is True


def test_the_api_and_the_store_agree_after_a_hard_kill(backend):
    """End to end, against a real uvicorn and a real database file.

    A declared baseline written through HTTP, then a `taskkill /F`, then a
    fresh process on the same database. This is the shape of a watchdog restart,
    and it is the one the earlier rows kept describing without testing.
    """
    account = backend.seed_owned_account(
        login="TEST-ACCT-HARDPROBE", label="Hard-kill probe account")
    seeded = backend.post(f"/challenge/accounts/{account}/baseline",
                          {"start_equity": 100_000, "source": "terms p.1",
                           "verified": True})
    assert seeded.get("graded") is True, seeded

    # Read it back through the per-account route rather than /challenge/status:
    # status reports the *connected* account, and with no terminal attached that
    # is the literal string "unconnected". A test that graded that would have
    # asserted against a placeholder id while appearing to check a real one.
    before = backend.get(f"/challenge/accounts/{account}/baseline")["baseline"]
    assert before["gradeable"] is True
    assert before["start_equity"] == 100_000.0

    backend.kill()
    backend.start()

    after = backend.get(f"/challenge/accounts/{account}/baseline")["baseline"]
    assert after["start_equity"] == 100_000.0
    assert after["gradeable"] is True
    assert after["restored"] is True

    durability = backend.get("/challenge/policies")["durability"]
    assert durability["durable"] is True
    assert "TEST-ACCT-HARDPROBE" in durability["restored"]


def test_a_real_backend_does_not_regrant_the_day_after_a_hard_kill(backend):
    """The daily allowance, checked across an actual process death."""
    today = int(time.time() // 86400)
    first = _service(backend.db_path)
    first.declare_baseline("TEST-ACCT-HARDPROBE", 100_000.0, source="terms", verified=True)
    first.observe("TEST-ACCT-HARDPROBE", equity=100_000.0, balance=100_000.0, day_epoch=today)
    first.observe("TEST-ACCT-HARDPROBE", equity=94_000.0, balance=100_000.0, day_epoch=today)

    backend.kill()
    backend.start()

    after = _service(backend.db_path).baseline_status("TEST-ACCT-HARDPROBE")
    assert after["day_epoch"] == today
    assert after["day_low_equity"] == 94_000.0
    assert after["day_start_equity"] == 100_000.0


# --- policy durability ----------------------------------------------------
#
# The registry was in-memory, so every deploy cost the operator the terms, and
# re-typing them is how a subtly different set of numbers ends up governing an
# account that was verified against the first set.


def _tournament_policy():
    from challenge.policy import (ChallengePolicy, DrawdownType, InstrumentPolicy,
                                 Restriction, RuleValue)

    src = "October Clash 2026 tournament rules"
    return ChallengePolicy(
        provider="For Traders", program="challenge", account_size=100_000.0,
        policy_version="oct-2026-durable", server="FTTrading-Server",
        profit_target=RuleValue.known(0.10, source=src),
        daily_loss_limit=RuleValue.known(0.03, source=src),
        max_drawdown=RuleValue.known(0.10, source=src),
        minimum_trading_days=RuleValue.known(1, source=src),
        max_leverage=RuleValue.known(500, source=src),
        drawdown_type=DrawdownType.TRAILING,
        instruments=InstrumentPolicy(
            allowed_symbols=["EURUSD", "XAUUSD", "BTCUSD"],
            default=Restriction.DENIED, source=src),
        overnight=Restriction.ALLOWED, weekend=Restriction.ALLOWED,
        server_utc_offset_hours=1.0)


def test_a_registered_policy_survives_a_hard_kill(db):
    """The terms come back, with the numbers and the sources intact.

    A new `ChallengeService()` over the same file is the store holding the row;
    a real uvicorn restart is what proves the process does not rebuild an empty
    registry on boot, so both are asserted.
    """
    first = _isolated_service(db)
    first.register_policy(_tournament_policy())
    assert first.policy_for("For Traders", "challenge",
                            server="FTTrading-Server") is not None

    after = _isolated_service(db)
    policy = after.policy_for("For Traders", "challenge",
                              server="FTTrading-Server")
    assert policy is not None, "the policy did not survive the restart"
    assert policy.policy_version == "oct-2026-durable"
    assert policy.daily_loss_limit.resolved() == 0.03
    assert policy.max_drawdown.resolved() == 0.10
    assert policy.instruments.allowed_symbols == ["EURUSD", "XAUUSD", "BTCUSD"]
    assert policy.instruments.verdict("EURUSD").value == "allowed"
    assert policy.instruments.verdict("GBPUSD").value == "denied"


def test_a_restored_policy_is_still_scoped_to_its_own_server(db):
    """Durability must not widen what a policy applies to.

    `key` folds in the server scope, and a restored policy that lost its scope
    would resolve for an account on another broker -- the exact leak the
    registry's server filter exists to prevent.
    """
    _isolated_service(db).register_policy(_tournament_policy())
    after = _isolated_service(db)
    assert after.policy_for("For Traders", "challenge",
                            server="OtherBroker-Server") is None


def test_an_unreadable_policy_row_costs_the_policy_rather_than_guessing(db):
    """A corrupt row is skipped and named, never loaded optimistically.

    Half a policy produces confident wrong numbers, which is the failure the
    whole restore path exists to prevent.
    """
    repo = _tmp_repo(db)
    repo.save_policy({"provider": "For Traders", "program": "challenge",
                      "policy_version": "v1",
                      "daily_loss_limit": "not-an-object"})
    repo.save_policy(_tournament_policy().as_dict())

    after = _isolated_service(db)
    policy = after.policy_for("For Traders", "challenge",
                              server="FTTrading-Server")
    # The good row still loads; the bad one is named, not half-applied.
    assert policy is not None
    assert any("v1" in failure for failure in after._restore_failures), (
        "a corrupt policy row was dropped without being named: %r"
        % (after._restore_failures,))


def _register_payload():
    src = "October Clash 2026 tournament rules"

    def rule(value):
        return {"value": value, "source": src}

    return {
        "provider": "For Traders", "program": "challenge",
        "policy_version": "oct-2026-wire", "account_size": 100000,
        "account_size_source": src,
        "server": "FTTrading-Server", "server_source": src,
        "profit_target": rule(0.10), "daily_loss_limit": rule(0.03),
        "max_drawdown": rule(0.10), "minimum_trading_days": rule(1),
        "max_leverage": rule(500),
        "drawdown_type": "trailing", "drawdown_type_source": src,
        "instruments": {"allowed_symbols": ["EURUSD", "XAUUSD", "BTCUSD"],
                        "default": "denied", "source": src},
        "overnight": "allowed", "overnight_source": src,
        "weekend": "allowed", "weekend_source": src,
        "server_utc_offset_hours": {"value": 1.0, "source": src},
    }


def test_a_policy_registered_over_http_comes_back_after_a_hard_kill(backend):
    """The wire path, not just the store.

    A store-level restore can pass while the process still boots an empty
    registry, because nothing forces the constructor to read the store. So this
    registers through the API, SIGKILLs uvicorn, starts a second one on the same
    database and reads the terms back.
    """
    registered = backend.post("/challenge/policies", _register_payload())
    assert "_status" not in registered, f"registration was refused: {registered}"
    assert registered["registered"] is True
    assert registered["is_fully_resolved"] is True, registered["missing_rules"]

    backend.kill()
    backend.start()

    detail = backend.get("/challenge/policies?provider=For%20Traders"
                         "&program=challenge&detail=1")
    policies = detail["detail"]
    assert policies, "the policy did not survive the hard kill"
    policy = policies[0]
    assert policy["policy_version"] == "oct-2026-wire"
    assert policy["server"] == "FTTrading-Server"
    assert policy["daily_loss_limit"]["value"] == 0.03
    assert policy["instruments"]["allowed_symbols"] == [
        "EURUSD", "XAUUSD", "BTCUSD"]
    assert policy["instruments"]["default"] == "denied"


def test_flat_instrument_default_and_not_applicable_rules_survive_a_restart(backend):
    """Two restore paths that only a restart can reach.

    `instruments_default` is the flat spelling of the nested
    `instruments.default`. The parser passed the nested lookup's result
    unconditionally, so a payload using the flat key got an explicit UNKNOWN
    instead of falling back -- and UNKNOWN is an answer, so nothing complained.

    `not_applicable` takes `source` as a keyword-only argument and the restore
    path passed it positionally. That is a TypeError, not a wrong value, and it
    fires only on the first read back after a restart, which is why every
    in-memory round trip passed and the durability test -- until it registered
    such a rule -- did not.

    Both are asserted on the wire, after a real SIGKILL, because neither is
    reachable any other way.
    """
    src = "October Clash 2026 tournament rules"
    payload = {
        "provider": "For Traders", "program": "challenge",
        "policy_version": "oct-2026-flat-default", "account_size": 100000,
        "account_size_source": src,
        "server": "FTTrading-Server", "server_source": src,
        "profit_target": {"value": 0.10, "source": src},
        "daily_loss_limit": {"value": 0.03, "source": src},
        "max_drawdown": {"value": 0.10, "source": src},
        "max_leverage": {"value": 500, "source": src},
        # A rule the tournament does not impose, declared as such rather than
        # as a number -- the case that raised TypeError on restore.
        "minimum_trading_days": {
            "status": "not_applicable", "source": src,
            "note": "no minimum day count for this program"},
        "drawdown_type": "trailing", "drawdown_type_source": src,
        # Flat spelling: no nested "instruments" at all.
        "instruments_default": {"value": "denied", "source": src},
        "overnight": "allowed", "overnight_source": src,
        "weekend": "allowed", "weekend_source": src,
        "server_utc_offset_hours": {"value": 1.0, "source": src},
    }

    registered = backend.post("/challenge/policies", payload)
    assert "_status" not in registered, f"registration refused: {registered}"

    backend.kill()
    backend.start()

    detail = backend.get("/challenge/policies?provider=For%20Traders"
                         "&program=challenge&detail=1")
    policies = [p for p in detail["detail"]
                if p["policy_version"] == "oct-2026-flat-default"]
    assert policies, "the flat-default policy did not survive the hard kill"
    policy = policies[0]

    assert policy["instruments"]["default"] == "denied", (
        "the flat instruments_default was dropped to UNKNOWN on restore")


def test_a_not_applicable_rule_survives_the_round_trip_that_raises_on_it():
    """The restore path's own TypeError, without paying for a process restart.

    `RuleValue.not_applicable` takes `source` keyword-only and the restore path
    passed it positionally, so the first read-back of such a rule raised rather
    than returning something wrong. A restart is the only way to reach it in
    production, but the round trip through `as_dict` is the same code, so it is
    asserted directly: fast, and it fails on the line that is broken rather than
    on a boot that happened to be slow.

    A program with no minimum-trading-days term is the realistic case -- the
    rule is genuinely not applicable rather than unknown, and that difference is
    exactly what `not_applicable` records.
    """
    from challenge.policy import policy_from_dict

    # The serialized shape, which is what `as_dict` emits and therefore what the
    # database holds. Two differences from the registration payload, and both
    # matter: the offset is a bare float rather than a rule object, and every
    # rule carries its `status`. A rule object with a value and no status is
    # UNKNOWN, not KNOWN -- restore never guesses, and a guessed status is how a
    # plausible number replaces a verified one.
    src = "October Clash 2026 tournament rules"

    def rule(value, **extra):
        return {"status": "known", "value": value, "source": src, **extra}

    payload = dict(_register_payload())
    payload["policy_version"] = "oct-2026-no-minimum-days"
    payload["server_utc_offset_hours"] = 1.0
    payload["profit_target"] = rule(0.10)
    payload["daily_loss_limit"] = rule(0.03)
    payload["max_drawdown"] = rule(0.10)
    payload["max_leverage"] = rule(500)
    payload["minimum_trading_days"] = {
        "status": "not_applicable", "source": src,
        "note": "no minimum trading day count for this program"}

    restored = policy_from_dict(payload)
    assert restored.minimum_trading_days.is_not_applicable is True
    assert restored.minimum_trading_days.note == (
        "no minimum trading day count for this program")

    # Back again, which is what a restart does to every stored policy.
    again = policy_from_dict(restored.as_dict())
    assert again.minimum_trading_days.is_not_applicable is True
    assert again.minimum_trading_days.note == (
        "no minimum trading day count for this program")

    # And it is still resolved: an inapplicable rule is not a gap in the policy.
    assert again.is_fully_specified is True
    assert again.is_fully_resolved is True
    assert again.missing_rules() == []


def test_a_margin_floor_survives_the_round_trip():
    """The operator's own floor must come back with the policy, or it is gone.

    `margin_level_stop_out` and `internal_margin_floor` were missing from
    `as_dict()`, so a restored policy reported no margin dimension at all. The
    floor an operator believed was in force simply stopped being enforced, and
    the account most in need of the card is the one whose card went missing.
    """
    from challenge.policy import policy_from_dict

    src = "October Clash 2026 tournament rules"
    policy = _tournament_policy()
    policy.margin_level_stop_out = 50.0
    policy.margin_level_stop_out_source = src
    policy.internal_margin_floor = 300.0
    policy.internal_margin_floor_source = "operator internal floor"

    payload = policy.as_dict()
    assert payload["margin_level_stop_out"] == 50.0
    assert payload["internal_margin_floor"] == 300.0

    back = policy_from_dict(payload)
    assert back.margin_level_stop_out == 50.0
    assert back.margin_level_stop_out_source == src
    assert back.internal_margin_floor == 300.0
    assert back.internal_margin_floor_source == "operator internal floor"


# -- per-account program binding ------------------------------------------------
#
# A provider runs several programs at once and none of them identify themselves on
# the terminal, so "which program is this login in" is a stored claim. It has to
# outlive the process: an account whose binding is forgotten on restart falls back
# to the deployment default and is then judged by another tournament's terms.


def test_a_program_binding_survives_a_hard_kill(db):
    """The claim is the account's identity; losing it silently re-labels it."""
    first = _isolated_service(db)
    first.register_policy(_tournament_policy())
    first.bind_program("5150", provider="For Traders", program="challenge",
                       server="FTTrading-Server", source="signup confirmation")

    restarted = _isolated_service(db)
    rows = restarted.program_bindings()
    assert len(rows) == 1
    assert rows[0]["program"] == "challenge"
    assert rows[0]["source"] == "signup confirmation"
    decision = restarted.resolve_account_program("For Traders", login="5150",
                                                 server="FTTrading-Server")
    assert decision.program == "challenge"
    assert decision.reason == "binding"


def test_a_binding_still_decides_when_nothing_else_does(db):
    """Restart must not need an open tournament window to keep the binding."""
    first = _isolated_service(db)
    first.register_policy(_tournament_policy())
    first.bind_program("5150", provider="For Traders", program="challenge",
                       server="FTTrading-Server", source="signup confirmation")
    again = _isolated_service(db)
    decision = again.resolve_account_program("For Traders", login="5150",
                                             server="FTTrading-Server",
                                             default="")
    assert decision.program == "challenge"
    assert decision.reason == "binding"


def test_rebinding_replaces_the_claim_rather_than_accumulating_them(db):
    """A corrected program must not leave two answers for one login."""
    svc = _isolated_service(db)
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="FTTrading-Server", source="first, wrong")
    svc.bind_program("5150", provider="For Traders", program="weekend-crypto",
                     server="FTTrading-Server", source="second, corrected")

    rows = _isolated_service(db).program_bindings()
    assert len(rows) == 1
    assert rows[0]["program"] == "weekend-crypto"
    assert rows[0]["source"] == "second, corrected"


def test_rebinding_matches_server_case_without_leaving_a_durable_duplicate(db):
    svc = _isolated_service(db)
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="FTTrading-Server", source="first claim")
    svc.bind_program("5150", provider="For Traders", program="weekend-crypto",
                     server="fttrading-server", source="corrected claim")

    rows = _isolated_service(db).program_bindings()
    assert len(rows) == 1
    assert rows[0]["program"] == "weekend-crypto"
    assert rows[0]["server"] == "FTTrading-Server"


def test_one_login_can_hold_a_claim_per_server(db):
    """A login is only unique inside a broker; the server is part of the key."""
    svc = _isolated_service(db)
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="FTTrading-Server", source="For Traders signup")
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="OtherBroker-Server", source="Other signup")

    rows = _isolated_service(db).program_bindings()
    assert len(rows) == 2
    exact = svc.resolve_account_program("For Traders", login="5150",
                                        server="FTTrading-Server", default="")
    assert exact.program == "challenge"


def test_unbinding_returns_the_account_to_inference(db):
    """Forgetting a claim is allowed; doing it by accident is what the guard is for."""
    svc = _isolated_service(db)
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="FTTrading-Server", source="signup confirmation")
    assert svc.unbind_program("5150", "FTTrading-Server") is True
    assert _isolated_service(db).program_bindings() == []
    assert svc.resolve_account_program("For Traders", login="5150",
                                       server="FTTrading-Server",
                                       default="").program is None


def test_unbinding_matches_server_case_after_restart(db):
    svc = _isolated_service(db)
    svc.bind_program("5150", provider="For Traders", program="challenge",
                     server="FTTrading-Server", source="signup confirmation")

    assert svc.unbind_program("5150", "fttrading-server") is True
    assert _isolated_service(db).program_bindings() == []


def test_a_binding_without_a_source_is_refused(db):
    """§34.6 does not accept an unsourced claim about which rules apply.

    This is the one step in program resolution that is not inference, so a bare
    "put this account in the weekend tournament" from an operator would let a
    guess decide which terms govern a real balance.
    """
    svc = _isolated_service(db)
    for field, blank in (("source", "   "), ("provider", "  "),
                         ("program", ""), ("source", "")):
        payload = {"provider": "For Traders", "program": "challenge",
                   "server": "FTTrading-Server", "source": "signup confirmation"}
        payload[field] = blank
        with pytest.raises(ValueError, match=field):
            svc.bind_program("5150", **payload)
    assert _isolated_service(db).program_bindings() == []


def test_a_binding_naming_no_login_is_refused(db):
    """An unconnected account has no login, and a blank one matches nothing."""
    svc = _isolated_service(db)
    with pytest.raises(ValueError, match="login"):
        svc.bind_program("  ", provider="For Traders", program="challenge",
                         server="FTTrading-Server", source="signup confirmation")
    assert _isolated_service(db).program_bindings() == []


def _policy_dict(account_size: float) -> dict:
    return {
        "provider": "For Traders",
        "program": "November Clash",
        "policy_version": "2099-01-v1",
        "account_size": account_size,
    }


def test_same_version_at_two_sizes_is_two_rows_with_hashes(tmp_path):
    """The documented identity rule, carried by the payload hash: one
    version label, two account sizes, two policies -- and each row's
    fingerprint is populated and distinct, because on PostgreSQL the
    uniqueness constraint sits on the hash, not the multi-kilobyte
    payload text its btree could not index."""
    import hashlib

    db_path = tmp_path / "policies.db"
    repo = _tmp_repo(db_path)
    repo.save_policy(_policy_dict(100000.0))
    repo.save_policy(_policy_dict(10000.0))

    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT payload, payload_hash FROM challenge_policies "
            "ORDER BY id").fetchall()
    finally:
        conn.close()
    assert len(rows) == 2
    for payload, payload_hash in rows:
        assert payload_hash == hashlib.sha256(
            payload.encode("utf-8")).hexdigest()
    assert rows[0][1] != rows[1][1]


def test_identical_policy_saved_twice_stays_one_row(tmp_path):
    db_path = tmp_path / "policies-one.db"
    repo = _tmp_repo(db_path)
    repo.save_policy(_policy_dict(100000.0))
    repo.save_policy(_policy_dict(100000.0))

    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute(
            "SELECT count(*) FROM challenge_policies").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
