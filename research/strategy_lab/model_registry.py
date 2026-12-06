"""Model Registry (machine-learning-integration bundle §3.5).

A model is governed exactly like a strategy, but it never trades: it only
ranks the Strategy Lab queue. The registry mirrors
:class:`research.strategy_lab.registry.StrategyRegistry` on purpose, so the
same :class:`operations.quality.ReviewLoop` state machine (promote / demote /
quarantine, behind the same engine guard) applies to models with no change
to the loop itself.

Stage meaning for a model (bundle §3.5): ``production`` means "allowed to
rank the queue", never "allowed to trade". One model is active at a time:
promoting a model to PRODUCTION steps any other PRODUCTION model down to
PAPER (history ``superseded#<model_id>``).

Hard rules, all fail-closed:
* ``training_snapshot_hash`` is mandatory at registration -- no hash, no
  model. A model that cannot name the frozen snapshot it trained on cannot
  be proven, so it cannot exist.
* Promotion to VALIDATED (and anything above it) requires accepted
  out-of-sample metrics (``oos_metrics["accepted"] is True``).
* A failing evaluation attached to a VALIDATED-or-above model quarantines
  it in the same write, mirroring ``StrategyRegistry.attach_validation``.
* A (model_id, version) pair is immutable: re-registering the same version
  raises instead of silently overwriting it.
* This registry NEVER writes to the strategy registry, never changes a
  strategy stage, and never touches the engine, the rail flag, live
  authorization, or the cloud. It lives on the device only.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, List, Optional

from .contracts import PromotionStage

MODEL_ID = "candidate-ranker"

# Stages at which a failing OOS evaluation quarantines the model in the
# same write (mirrors the strategy registry's VALIDATED/PAPER/PRODUCTION).
_LIVE_MODEL_STAGES = (
    PromotionStage.VALIDATED,
    PromotionStage.PAPER,
    PromotionStage.PRODUCTION,
)

_NEXT_STAGE = {
    PromotionStage.RESEARCH: PromotionStage.CANDIDATE,
    PromotionStage.CANDIDATE: PromotionStage.VALIDATED,
    PromotionStage.VALIDATED: PromotionStage.PAPER,
    PromotionStage.PAPER: PromotionStage.PRODUCTION,
}

_PREV_STAGE = {
    PromotionStage.PRODUCTION: PromotionStage.PAPER,
    PromotionStage.PAPER: PromotionStage.VALIDATED,
    PromotionStage.VALIDATED: PromotionStage.CANDIDATE,
    PromotionStage.CANDIDATE: PromotionStage.RESEARCH,
}


def _fsync_directory(directory: str) -> None:
    """Best-effort fsync of a directory entry; never raises.

    On Windows a directory cannot be opened for fsync, so this is a
    no-op there (the OSError is swallowed). The rename below is
    already atomic without it; the directory fsync only hardens the
    entry against an OS crash on platforms that support it.
    """
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


#: Bounded retry policy for the Windows sharing-violation helpers below:
#: 12 attempts, first delay 0.1s, doubling to a 2.0s cap -- up to ~17s
#: of total waiting. Cycle 1 of the lab auto-generation run (2026-12-06)
#: proved the old 20 x 50ms = 1s bound too short: a sharing violation
#: held the destination for over a second (a scanner locking the
#: freshly rewritten ~1MB registry, most likely) and all 20 attempts
#: failed. The bound stays finite and the failure still raises loudly.
_RETRY_ATTEMPTS = 12
_RETRY_INITIAL_DELAY = 0.1
_RETRY_BACKOFF = 2.0
_RETRY_MAX_DELAY = 2.0


def _replace_with_retry(src: str, dst: str, attempts: int = _RETRY_ATTEMPTS,
                        initial_delay: float = _RETRY_INITIAL_DELAY,
                        backoff: float = _RETRY_BACKOFF,
                        max_delay: float = _RETRY_MAX_DELAY) -> None:
    """os.replace with a bounded retry on Windows sharing violations.

    On Windows a replace fails with PermissionError while another
    process holds the destination open (a reader mid-load, or a
    scanner locking a freshly rewritten file). The hold can last
    seconds, so the retry backs off exponentially up to ~17s total;
    after the bound it still raises loudly, exactly as a failed write
    did. Only PermissionError is retried -- any other failure raises at
    once, and the caller still unlinks the temp file.
    """
    last_error = None
    delay = initial_delay
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
            delay = min(delay * backoff, max_delay)
    raise last_error


def _read_json_with_retry(path: str, attempts: int = _RETRY_ATTEMPTS,
                          initial_delay: float = _RETRY_INITIAL_DELAY,
                          backoff: float = _RETRY_BACKOFF,
                          max_delay: float = _RETRY_MAX_DELAY) -> list:
    """Read and parse a JSON file, retrying transient Windows opens.

    On Windows, opening a file mid-rename (another process's
    os.replace) fails with PermissionError, and a scanner can hold a
    freshly rewritten file for seconds. The retry backs off
    exponentially up to ~17s total; after the bound it still raises
    loudly, exactly as a plain open did. Only PermissionError is
    retried -- a missing file, a torn JSON document, or any other
    failure raises at once.
    """
    last_error = None
    delay = initial_delay
    for _ in range(attempts):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
            delay = min(delay * backoff, max_delay)
    raise last_error


def _atomic_write_json(path: str, payload: list) -> None:
    """Write JSON atomically: temp file in the same directory, flush +
    fsync, then os.replace() onto the target.

    A crash (or an exception) mid-write leaves the previous file
    intact and parseable -- the torn write only ever touches the temp
    file, which is removed on failure. A write failure still raises
    loudly, exactly as the old direct write did; nothing is swallowed
    except the directory fsync, which is best-effort by design.

    This guarantees the file always parses.

    Mirrors the same helper in registry.py -- the two
    registries deliberately share no imports. It does NOT serialize
    concurrent updates: two processes saving different states can
    still lose one update (last-writer-wins). A lock is a separate
    decision.
    """
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json",
                                    dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    _fsync_directory(directory)


@dataclass
class ModelRegistryEntry:
    """One trained model version, with its provenance attached."""

    model_id: str
    version: str
    training_snapshot_hash: str
    features: List[str] = field(default_factory=list)
    feature_importances: Dict[str, float] = field(default_factory=dict)
    oos_metrics: Dict = field(default_factory=dict)
    stage: PromotionStage = PromotionStage.RESEARCH
    history: List[str] = field(default_factory=list)
    bar_source: str = "mt5"
    sklearn_version: str = ""
    created_at: str = ""

    @property
    def key(self) -> str:
        return f"{self.model_id}@{self.version}"

    @property
    def strategy_id(self) -> str:
        """ReviewLoop identifier: the loop's queue items name entries by
        ``strategy_id``. A model entry is identified by its key
        (``model_id@version``); the loop never interprets the value, it
        only carries it into the queue item and back into ``apply``."""
        return self.key

    @property
    def asset(self) -> str:
        """ReviewLoop reads ``entry.asset``; a model ranks every asset, so
        it has no single asset. The model engine guard (see
        :func:`model_engine_guard`) answers the any-engine question
        instead of the asset-scoped one."""
        return ""

    @property
    def validation(self) -> SimpleNamespace:
        """ReviewLoop shape: ``entry.validation.passed``. For a model the
        passing report is its accepted out-of-sample evaluation."""
        return SimpleNamespace(passed=bool((self.oos_metrics or {}).get("accepted")))

    def as_dict(self) -> Dict:
        return {
            "model_id": self.model_id,
            "version": self.version,
            "training_snapshot_hash": self.training_snapshot_hash,
            "features": list(self.features),
            "feature_importances": dict(self.feature_importances),
            "oos_metrics": dict(self.oos_metrics),
            "stage": self.stage.value,
            "history": list(self.history),
            "bar_source": self.bar_source,
            "sklearn_version": self.sklearn_version,
            "created_at": self.created_at,
        }


def model_engine_guard() -> bool:
    """True when ANY live engine is running.

    A model ranks the queue for every asset, so the asset-scoped guard
    (``default_engine_guard(asset)``) cannot answer the question: there is
    no single asset under execution. The conservative reading of the bundle
    rule -- "no transition while live execution is on the asset in
    question" -- is that any running engine defers a model transition.
    Same engine status probes as ``default_engine_guard``, without the
    asset filter.
    """
    for module_name, attr in (("operations.live_engine", "live_engine"),
                              ("operations.cex_engine", "cex_live_engine")):
        try:
            module = __import__(module_name, fromlist=[attr])
            engine = getattr(module, attr)
            if engine.status().get("running"):
                return True
        except Exception:
            pass
    return False


class ModelRegistry:
    """Promotion state machine for ranker models (bundle §3.5, §4.4)."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self._entries: Dict[str, ModelRegistryEntry] = {}

    # ------------------------------------------------------------------
    def register(self, model_id: str, version: str,
                 training_snapshot_hash: str,
                 features: Optional[List[str]] = None,
                 feature_importances: Optional[Dict[str, float]] = None,
                 oos_metrics: Optional[Dict] = None,
                 bar_source: str = "mt5",
                 sklearn_version: str = "",
                 created_at: str = "",
                 ) -> ModelRegistryEntry:
        if not (training_snapshot_hash or "").strip():
            raise ValueError(
                "refusing to register a model without a training snapshot "
                "hash: no hash, no model (bundle §3.5)")
        key = f"{model_id}@{version}"
        if key in self._entries:
            raise ValueError(
                f"model version {key} already exists; a version is "
                "immutable and is never silently overwritten")
        entry = ModelRegistryEntry(
            model_id=model_id,
            version=version,
            training_snapshot_hash=training_snapshot_hash.strip(),
            features=list(features or []),
            feature_importances=dict(feature_importances or {}),
            oos_metrics=dict(oos_metrics or {}),
            stage=PromotionStage.RESEARCH,
            history=[f"registered#research#{version}"],
            bar_source=bar_source,
            sklearn_version=sklearn_version,
            created_at=created_at,
        )
        self._entries[key] = entry
        self._save()
        return entry

    def get(self, key: str) -> Optional[ModelRegistryEntry]:
        return self._entries.get(key)

    def get_model(self, model_id: str,
                  version: str) -> Optional[ModelRegistryEntry]:
        return self._entries.get(f"{model_id}@{version}")

    def list(self, stage: Optional[PromotionStage] = None
             ) -> List[ModelRegistryEntry]:
        entries = list(self._entries.values())
        if stage is not None:
            entries = [e for e in entries if e.stage is stage]
        return entries

    def active_model(self) -> Optional[ModelRegistryEntry]:
        """The ONE model allowed to rank the queue: the PRODUCTION-stage
        entry, latest version wins. None when no model is production."""
        production = self.list(PromotionStage.PRODUCTION)
        if not production:
            return None
        return sorted(production, key=lambda e: e.version)[-1]

    # ------------------------------------------------------------------
    def promote(self, key: str,
                validation: Optional[SimpleNamespace] = None) -> bool:
        """Move one stage up. VALIDATED (and anything above it) requires
        accepted out-of-sample metrics -- the model's passing report."""
        entry = self._entries.get(key)
        if entry is None:
            return False
        if entry.stage is PromotionStage.PRODUCTION:
            return False
        nxt = _NEXT_STAGE.get(entry.stage)
        if nxt is None:
            return False
        if self.promotion_block_reason(key):
            return False
        if nxt is PromotionStage.VALIDATED:
            passed = validation.passed if validation is not None else None
            if passed is None:
                passed = entry.validation.passed
            if not passed:
                return False
        entry.stage = nxt
        entry.history.append(f"promote#{nxt.value}")
        if nxt is PromotionStage.PRODUCTION:
            self._supersede_others(entry)
        self._save()
        return True

    def promotion_block_reason(self, key: str) -> Optional[str]:
        """Return the registry's explicit veto for the next stage, if any."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.stage is PromotionStage.QUARANTINED:
            target = self._last_promoted_stage(entry)
        else:
            target = _NEXT_STAGE.get(entry.stage)
        if target in (PromotionStage.VALIDATED, PromotionStage.PAPER,
                      PromotionStage.PRODUCTION):
            if not entry.validation.passed:
                return "oos_not_accepted"
        return None

    def demote(self, key: str, reason: str) -> bool:
        """Demote any stage straight into QUARANTINED (governed sink)."""
        entry = self._entries.get(key)
        if entry is None or entry.stage is PromotionStage.QUARANTINED:
            return False
        entry.stage = PromotionStage.QUARANTINED
        entry.history.append(f"quarantine#{reason}")
        self._save()
        return True

    def step_down(self, key: str, reason: str) -> bool:
        """Move exactly one stage down (never into QUARANTINED)."""
        entry = self._entries.get(key)
        if entry is None:
            return False
        prev = _PREV_STAGE.get(entry.stage)
        if prev is None:
            return False
        entry.stage = prev
        entry.history.append(f"demote#{prev.value}")
        self._save()
        return True

    def reinstate(self, key: str,
                  validation: Optional[SimpleNamespace] = None) -> bool:
        """Restore a quarantined model to the stage it actually held, on
        accepted out-of-sample metrics only."""
        entry = self._entries.get(key)
        if entry is None or entry.stage is not PromotionStage.QUARANTINED:
            return False
        passed = validation.passed if validation is not None else None
        if passed is None:
            passed = entry.validation.passed
        if not passed:
            return False
        target = self._last_promoted_stage(entry)
        if target is None:
            return False
        if self.promotion_block_reason(key):
            return False
        entry.stage = target
        entry.history.append(f"reinstate#{target.value}")
        self._save()
        return True

    def attach_evaluation(self, key: str, oos_metrics: Dict) -> bool:
        """Attach a fresh out-of-sample evaluation.

        A failing evaluation must never coexist with a live stage: a
        VALIDATED-or-above model whose new evaluation is not accepted is
        quarantined in the same write, mirroring
        ``StrategyRegistry.attach_validation``.
        """
        entry = self._entries.get(key)
        if entry is None:
            return False
        entry.oos_metrics = dict(oos_metrics)
        if (not oos_metrics.get("accepted")
                and entry.stage in _LIVE_MODEL_STAGES):
            entry.stage = PromotionStage.QUARANTINED
            entry.history.append("quarantine#oos_evaluation_failed")
        self._save()
        return True

    # ------------------------------------------------------------------
    def _supersede_others(self, promoted: ModelRegistryEntry) -> None:
        """One active model at a time: a promotion to PRODUCTION steps any
        other PRODUCTION model down to PAPER."""
        for other in self.list(PromotionStage.PRODUCTION):
            if other.key == promoted.key:
                continue
            other.stage = PromotionStage.PAPER
            other.history.append(f"superseded#{promoted.key}")

    @staticmethod
    def _last_promoted_stage(entry: ModelRegistryEntry
                             ) -> Optional[PromotionStage]:
        for tag in reversed(entry.history):
            if tag.startswith("promote#"):
                try:
                    return PromotionStage(tag.split("#", 1)[1])
                except ValueError:
                    continue
        return None

    # ------------------------------------------------------------------
    def load(self, path: Optional[str] = None) -> int:
        self.path = path or self.path
        if not self.path or not os.path.exists(self.path):
            return 0
        data = _read_json_with_retry(self.path)
        for d in data:
            entry = ModelRegistryEntry(
                model_id=d["model_id"],
                version=d["version"],
                training_snapshot_hash=d["training_snapshot_hash"],
                features=list(d.get("features", [])),
                feature_importances=dict(d.get("feature_importances", {})),
                oos_metrics=dict(d.get("oos_metrics", {})),
                stage=PromotionStage(d["stage"]),
                history=list(d.get("history", [])),
                bar_source=d.get("bar_source", "mt5"),
                sklearn_version=d.get("sklearn_version", ""),
                created_at=d.get("created_at", ""),
            )
            if not entry.training_snapshot_hash.strip():
                raise ValueError(
                    f"model registry file holds {entry.key} without a "
                    "training snapshot hash; refusing to load it")
            self._entries[entry.key] = entry
        return len(data)

    def _save(self) -> None:
        if not self.path:
            return
        _atomic_write_json(
            self.path, [e.as_dict() for e in self._entries.values()])
