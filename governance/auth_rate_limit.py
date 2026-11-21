"""Abuse limiter for the public authentication endpoints.

`POST /auth/login`, `POST /auth/firebase` and `POST /auth/password/recover` are
the only doors into this control plane that need no session. Brute force and
credential stuffing are therefore a first-class risk there, and "no limiter at
all" is not a neutral default -- it lets an attacker grind indefinitely against
a real account that also holds trading authority. This module is the smallest
backstop that makes repeated failure expensive and observable.

Design properties:

* **Failures only, sliding window.** A successful login clears the *target*
  key so a legitimate owner is never locked out by an attacker's earlier
  failures. The source-IP key is deliberately NOT cleared on success, so one
  host cannot spray many accounts by alternating a few correct logins.
* **Two keys per attempt.** Every check is keyed by the source IP and, where it
  is known before verification, the target identifier (email). The caller is
  refused if *either* budget is spent: per-IP stops spraying, per-identifier
  stops a distributed attack grinding one account. Firebase tokens are verified
  before a uid is trusted, so that seam is keyed by source IP.
* **Fail closed on configuration errors.** Non-positive or non-finite limits are
  rejected at construction; a malformed environment override falls back to the
  protective default rather than disabling the limiter.
* **Shared when the store is healthy.** The production singleton is composed
  with a DB-backed failure ledger so every worker sees one failure budget. The
  in-process counter is kept as a backstop: if the shared store is unreachable,
  limiter operations degrade to local-only rather than locking every legitimate
  user out of login, and `policy()` reports that degradation instead of quietly
  claiming a distributed guarantee that is no longer in force. A directly
  constructed limiter with no store stays purely in-process -- that determinism
  is what the route tests inject.
* **Honest scope.** Even the shared store is an abuse backstop, not an edge/WAF
  and not an authority decision. It counts failed attempts only; no value here
  grants a trade, a token or an entitlement. `policy()` states the enforcement
  mode and last-observed store health so an operator never assumes protection
  that is not actually active.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Protocol, runtime_checkable

log = logging.getLogger(__name__)

DEFAULT_MAX_ATTEMPTS = 10
DEFAULT_WINDOW_SECONDS = 300.0


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _positive_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) and value > 0 else default


@runtime_checkable
class AuthAttemptStore(Protocol):
    """The four operations the limiter needs from a shared failure ledger.

    Kept deliberately small so a DB repository and an in-memory test double are
    interchangeable. Every method may raise; the limiter treats that as a lost
    shared check and degrades to its in-process backstop rather than refusing
    authentication outright.
    """

    def add(self, key: str, at: float) -> None: ...

    def count_since(self, key: str, cutoff: float) -> tuple: ...

    def clear(self, key: str) -> None: ...

    def reset(self) -> None: ...


class AuthAttemptLimiter:
    """A thread-safe sliding-window counter keyed by arbitrary strings.

    The limiter knows nothing about HTTP, identity or entitlements; callers pass
    it the keys to check and it returns either ``None`` (proceed) or a retry
    hint in seconds (refuse). Keeping it dumb is what makes the same backstop
    usable at the login, Firebase and recovery seams without trusting any one
    of them to implement its own arithmetic.

    When ``shared_store`` is supplied, failures are mirrored to it and its count
    is authoritative on every check, so the budget is shared across workers. The
    in-process counter is kept updated as the fallback when the shared store is
    down. A limiter built without a store is purely in-process (the route-test
    injection contract).
    """

    def __init__(self, *, max_attempts: int = DEFAULT_MAX_ATTEMPTS,
                 window_seconds: float = DEFAULT_WINDOW_SECONDS,
                 shared_store: Optional[AuthAttemptStore] = None) -> None:
        if not isinstance(max_attempts, int) or max_attempts <= 0:
            raise ValueError("max_attempts must be a positive integer")
        window_seconds = float(window_seconds)
        if not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError("window_seconds must be a positive finite number")
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()
        self._store = shared_store
        # Last-observed shared-store health. A successful op clears it; a raised
        # op sets it. Reported by policy() so a degraded deployment is visible.
        self._shared_degraded = False

    def _prune(self, key: str, now: float) -> Optional[Deque[float]]:
        queue = self._attempts.get(key)
        if queue is None:
            return None
        cutoff = now - self.window_seconds
        while queue and queue[0] <= cutoff:
            queue.popleft()
        if not queue:
            self._attempts.pop(key, None)
            return None
        return queue

    def is_limited(self, *keys: str, now: Optional[float] = None) -> Optional[float]:
        """Return the longest retry hint across spent keys, else ``None``.

        ``None`` means the caller may proceed. A float means at least one key has
        spent its budget and the caller must refuse with that many seconds as a
        hint. The largest hint is returned so a refusal is never optimistic
        about when the caller may try again.

        When the shared store is healthy its count is authoritative, so a worker
        that saw no failures itself still honours a budget spent elsewhere -- and
        a success that clears the target on one worker is honoured by all. Only
        when a shared read fails does the in-process counter take over: that is
        a fail-open degradation (auth keeps working per-process), never an auth
        outage.
        """
        moment = time.time() if now is None else float(now)
        cutoff = moment - self.window_seconds
        longest = 0.0
        limited = False
        with self._lock:
            for key in keys:
                queue = self._prune(key, moment)
                count = len(queue) if queue is not None else 0
                oldest = queue[0] if queue is not None else None
                if self._store is not None:
                    try:
                        count, shared_oldest = self._store.count_since(key, cutoff)
                        oldest = (float(shared_oldest)
                                  if shared_oldest is not None else None)
                        self._shared_degraded = False
                    except Exception as exc:  # noqa: BLE001 - fail open, loudly
                        self._shared_degraded = True
                        log.warning("auth rate shared store read failed: %s", exc)
                if count >= self.max_attempts and oldest is not None:
                    limited = True
                    longest = max(longest, self.window_seconds - (moment - oldest))
        return max(0.0, longest) if limited else None

    def record_failure(self, *keys: str, now: Optional[float] = None) -> None:
        moment = time.time() if now is None else float(now)
        with self._lock:
            for key in keys:
                self._attempts.setdefault(key, deque()).append(moment)
                if self._store is not None:
                    try:
                        self._store.add(key, moment)
                        self._shared_degraded = False
                    except Exception as exc:  # noqa: BLE001 - local still counts
                        self._shared_degraded = True
                        log.warning("auth rate shared store write failed: %s", exc)

    def clear(self, *keys: str) -> None:
        """Forget the named keys (used to clear a target after a real success)."""
        with self._lock:
            for key in keys:
                self._attempts.pop(key, None)
                if self._store is not None:
                    try:
                        self._store.clear(key)
                        self._shared_degraded = False
                    except Exception as exc:  # noqa: BLE001 - local still cleared
                        self._shared_degraded = True
                        log.warning("auth rate shared store clear failed: %s", exc)

    def reset(self) -> None:
        """Forget every key. Test isolation only; never call from a route."""
        with self._lock:
            self._attempts.clear()
            if self._store is not None:
                try:
                    self._store.reset()
                    self._shared_degraded = False
                except Exception as exc:  # noqa: BLE001 - local still cleared
                    self._shared_degraded = True
                    log.warning("auth rate shared store reset failed: %s", exc)

    def policy(self) -> Dict[str, object]:
        """A read-only, secret-free description of the enforcement in force."""
        shared = self._store is not None
        note = ("a success clears the target key but not the source-IP key; "
                "failures are mirrored to a durable ledger shared by workers")
        if not shared:
            note = ("a success clears the target key but not the source-IP key; "
                    "state is in-process only, so a multi-worker deployment "
                    "must add a shared edge limiter")
        elif self._shared_degraded:
            note += ("; WARNING: the shared store last failed, so enforcement "
                     "has degraded to the in-process backstop")
        return {
            "max_attempts": self.max_attempts,
            "window_seconds": self.window_seconds,
            "enforcement": ("shared_db_with_in_process_backstop" if shared
                            else "in_process"),
            "durable": shared,
            "distributed": shared,
            "shared_store": shared,
            "degraded": bool(shared and self._shared_degraded),
            "counts": "failed_attempts_only",
            "note": note,
        }


def _production_auth_attempt_store() -> Optional[AuthAttemptStore]:
    """The durable shared failure ledger for the real public-auth seams.

    Imported lazily so the governance module does not pull persistence in at
    load time. Construction is cheap (the repository opens a session per
    operation), so a live database is not contacted here. If construction does
    fail, return ``None``: the singleton then stays in-process and says so in
    ``policy()`` rather than advertising a shared guarantee it cannot keep.
    """
    try:
        from persistence.repositories_auth import AuthRateAttemptRepository
        return AuthRateAttemptRepository()
    except Exception as exc:  # noqa: BLE001
        log.error("shared auth attempt store unavailable: %s", exc)
        return None


# The process singleton. Configured with protective defaults; a malformed
# environment value falls back to them rather than disabling enforcement. A
# healthy shared store makes the failure budget common to every worker; the
# in-process counter remains as the fail-open backstop.
auth_attempt_limiter = AuthAttemptLimiter(
    max_attempts=_positive_int_env(
        "TRADERAIG_AUTH_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS),
    window_seconds=_positive_float_env(
        "TRADERAIG_AUTH_WINDOW_SECONDS", DEFAULT_WINDOW_SECONDS),
    shared_store=_production_auth_attempt_store(),
)
