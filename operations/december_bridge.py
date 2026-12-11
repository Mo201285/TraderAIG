"""December bridge: push December auto recommendations to the cloud register.

The December engine emits a canonical Recommendation on the process-local
bus (``recommendation.issued``) for every approved candidate. Nothing
subscribes to it, so the outcome job (step 4) and the learning link
(step 5) — both of which read the cloud mirror — never see December
recommendations. This module is the subscriber.

Cloud only: the bridge pushes each issued alert (+ its evaluation bars)
to the cloud mirror through ``AlertPusher``. It writes nothing to the
device-local register (fork decision: cloud-only).

Why a queue + a sender thread: the bus is process-local and ``emit()``
runs synchronously on the trading thread (nobody calls ``bind_loop``),
so the handler must do no network inside it — a LiveStateClient call
(default timeout 10s) would stall the engine cycle. The handler only
validates the shape and enqueues; a daemon sender thread does the push.

Fail-closed throughout: no bridge env -> disabled with one log line;
invalid event -> log and skip; transport failure -> log and skip, no
retry in v1 (the chain has the same property: a failed push for an
alert that is never re-issued is lost from the register).

The bridge lives inside the December worker process only (registered
from ``scripts/account_worker.py`` ``_ensure_engine``). The backend and
the Host are separate processes and cannot subscribe. One bridge per
worker account per process; the push state file is per worker account,
because the alert key carries no account — two accounts issuing the
same key would collide in a shared file and the second would be
skipped as ``already_pushed``.
"""

from __future__ import annotations

import pathlib
import queue
import threading
from typing import Any, Dict, Optional

from core.events import EventType, bus
from core.logging import get_logger
from operations.alert_push import AlertPushError, AlertPusher

logger = get_logger("operations.december_bridge")

#: What the mirror records as the publisher of December bridge pushes.
PUBLISHED_BY = "TAIG-December-Bridge"

#: Push-state file name prefix; one file per worker account, under logs/.
STATE_FILENAME_PREFIX = "alert_push_state_"


def _state_path_for(account_id: str,
                    login: Optional[str] = None) -> pathlib.Path:
    """Per-worker push-state file (the alert key carries no account)."""
    root = pathlib.Path(__file__).resolve().parents[1]
    tag = (str(login).strip() if login else "") or str(account_id)[:12]
    return root / "logs" / f"{STATE_FILENAME_PREFIX}{tag}.json"


class DecemberBridge:
    """One worker's subscriber + sender for ``recommendation.issued``."""

    def __init__(self, *, account_id: str, login: Optional[str] = None,
                 pusher: AlertPusher,
                 start_thread: bool = True) -> None:
        self.account_id = str(account_id)
        self.login = str(login).strip() if login else None
        self._pusher = pusher
        self._queue: "queue.Queue[Optional[tuple]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        if start_thread:
            self._start_sender()

    def _start_sender(self) -> None:
        thread = threading.Thread(target=self._send_loop,
                                  name="december-bridge-sender",
                                  daemon=True)
        thread.start()
        self._thread = thread

    # -- bus handler: runs on the trading thread. Enqueue only. --
    def handle(self, event: Any) -> None:
        """Enqueue one issued event for the sender thread.

        Never raises and never blocks: a malformed event is logged and
        skipped, and the queue is unbounded so ``put`` cannot block.
        """
        try:
            payload = getattr(event, "payload", None) or {}
            alert_event = payload.get("alert_event")
            candles = payload.get("candles")
            if not isinstance(alert_event, dict):
                logger.debug(
                    "december_bridge: event without an alert_event; skipped")
                return
            if (self.login is not None
                    and str(alert_event.get("account") or "")
                    != self.login):
                # Another account's event; not this worker's.
                return
            if not candles:
                logger.debug(
                    "december_bridge: alert %s without candles; skipped",
                    alert_event.get("alert_id"))
                return
            self._queue.put((dict(alert_event), list(candles)))
        except Exception:  # noqa: BLE001 -- the handler must never raise
            logger.exception(
                "december_bridge: handler failed; event skipped")

    def _send_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            self._send_one(item)

    def _send_one(self, item: tuple) -> None:
        alert_event, candles = item
        alert_id = str(alert_event.get("alert_id") or "?")
        try:
            receipt = self._pusher.push(alert_event, candles)
        except AlertPushError as exc:
            logger.warning("december_bridge: push refused for %s: %s",
                           alert_id, exc)
        except Exception:  # noqa: BLE001 -- a transport failure is a skip
            logger.exception("december_bridge: push failed for %s",
                             alert_id)
        else:
            if receipt.get("pushed"):
                logger.info("december_bridge: pushed %s (%s bars)",
                            alert_id, receipt.get("window_bars"))
            else:
                logger.info("december_bridge: skipped %s (%s)",
                            alert_id, receipt.get("skipped"))

    def stop(self) -> None:
        """Stop the sender thread (drains the queue first)."""
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    @property
    def queued_count(self) -> int:
        """Events waiting for the sender (test support)."""
        return self._queue.qsize()


_bridges: Dict[str, DecemberBridge] = {}
_disabled: set = set()
_lock = threading.Lock()


def ensure_december_bridge(
        account_id: str, *, login: Optional[str] = None,
        pusher: Optional[AlertPusher] = None,
        state_path: Optional[Any] = None,
        start_thread: bool = True) -> Optional[DecemberBridge]:
    """Subscribe this worker process to ``recommendation.issued``, once.

    Returns the bridge, or None when the bridge is disabled (no bridge
    env: the pusher cannot be built). Disabled is remembered per
    process so a missing env logs exactly once however often the
    worker's engine is (re)ensured. Never raises.
    """
    key = str(account_id or "").strip()
    if not key:
        logger.warning("december_bridge: no account id; bridge disabled")
        return None
    with _lock:
        existing = _bridges.get(key)
        if existing is not None:
            return existing
        if key in _disabled:
            return None
        try:
            if pusher is None:
                path = (state_path if state_path is not None
                        else _state_path_for(key, login))
                pusher = AlertPusher.from_env(
                    published_by=PUBLISHED_BY, state_path=path)
            bridge = DecemberBridge(account_id=key, login=login,
                                    pusher=pusher,
                                    start_thread=start_thread)
        except AlertPushError as exc:
            logger.warning("december_bridge: disabled for %s: %s", key, exc)
            _disabled.add(key)
            return None
        except Exception:  # noqa: BLE001 -- never break the worker
            logger.exception("december_bridge: disabled for %s", key)
            _disabled.add(key)
            return None
        bus.subscribe(EventType.RECOMMENDATION_ISSUED, bridge.handle)
        _bridges[key] = bridge
        logger.info("december_bridge: subscribed for account %s", key)
        return bridge
