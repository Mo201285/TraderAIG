"""Minimal SRE shadow layer (WP-5): SLOs, error budget, deploy parity,
and a timed isolated recovery drill.

Shadow/measurement only: every verdict carries ``live_effect: "none"``.
Nothing here deploys, restarts, trades, grants clearance/consent, or
freezes changes by itself -- an exhausted error budget only *recommends*
a change freeze to governance, which decides. Pure stdlib so it can run
on a degraded box before dependencies exist.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from operations.dr import backup, restore, verify

LIVE_EFFECT = "none"


@dataclass(frozen=True)
class SLO:
    """One user-facing service-level objective.

    ``kind`` is ``ratio`` (good/total events) or ``zero_tolerance``
    (any bad event breaches; used for unknown-state orders).
    """

    name: str
    description: str
    target: float  # e.g. 0.995 for 99.5% good events
    window_days: int = 30
    kind: str = "ratio"

    def __post_init__(self) -> None:
        if not 0.0 < self.target <= 1.0:
            raise ValueError(f"slo_target_out_of_range:{self.name}")
        if self.kind not in ("ratio", "zero_tolerance"):
            raise ValueError(f"slo_kind_unknown:{self.name}:{self.kind}")
        if self.window_days <= 0:
            raise ValueError(f"slo_window_invalid:{self.name}")


# Declared SLOs (WP-5 acceptance: SLOs stated in user terms, incl.
# zero tolerance for unknown-state orders). Targets are governance
# proposals until Mohamed adopts them; measuring against them is shadow.
DEFAULT_SLOS: Sequence[SLO] = (
    SLO("intent_to_ack_latency",
        "Order intent acknowledged by venue within declared budget",
        0.995),
    SLO("reconciliation_break_age",
        "Reconciliation breaks resolved within declared age budget",
        0.99),
    SLO("stale_data_age",
        "Market/account data fresher than declared staleness budget",
        0.995),
    SLO("unknown_state_orders",
        "Orders in unknown state (zero tolerance)",
        1.0, kind="zero_tolerance"),
    SLO("backend_probe_response",
        "Backend probes answered inside their timeout (timeout != down)",
        0.99),
)


def evaluate_slo(slo: SLO, good: int, total: int) -> Dict[str, Any]:
    """Error-budget arithmetic for one SLO over its window.

    No observations is named ``insufficient_data`` -- never success.
    """
    if good < 0 or total < 0 or good > total:
        raise ValueError(f"slo_counts_invalid:{slo.name}")
    base: Dict[str, Any] = {
        "name": slo.name, "kind": slo.kind, "target": slo.target,
        "window_days": slo.window_days, "good": good, "total": total,
        "live_effect": LIVE_EFFECT,
    }
    if total == 0:
        return {**base, "status": "insufficient_data",
                "observed_ratio": None, "error_budget_remaining": None,
                "budget_consumed_ratio": None}
    bad = total - good
    allowed_bad = (1.0 - slo.target) * total
    if slo.kind == "zero_tolerance":
        breached = bad > 0
        return {**base,
                "status": "breached" if breached else "within_budget",
                "observed_ratio": good / total,
                "error_budget_remaining": 0 if breached else 0,
                "budget_consumed_ratio": None if not breached else float("inf")}
    remaining = allowed_bad - bad
    consumed = (bad / allowed_bad) if allowed_bad > 0 else (
        float("inf") if bad else 0.0)
    if remaining < 0:
        status = "breached"
    elif consumed >= 0.75:
        status = "budget_low"
    else:
        status = "within_budget"
    return {**base, "status": status, "observed_ratio": good / total,
            "error_budget_remaining": remaining,
            "budget_consumed_ratio": consumed}


def error_budget_report(
    observations: Mapping[str, Any],
    slos: Sequence[SLO] = DEFAULT_SLOS,
) -> Dict[str, Any]:
    """Aggregate report; exhausted budget recommends (never imposes) freeze.

    ``observations`` maps SLO name -> (good, total) or {"good":..,"total":..}.
    Missing SLOs are reported as insufficient_data, not omitted.
    """
    results: List[Dict[str, Any]] = []
    for slo in slos:
        obs = observations.get(slo.name)
        if obs is None:
            results.append(evaluate_slo(slo, 0, 0))
        elif isinstance(obs, Mapping):
            results.append(evaluate_slo(slo, int(obs["good"]), int(obs["total"])))
        else:
            good, total = obs
            results.append(evaluate_slo(slo, int(good), int(total)))
    breached = [r["name"] for r in results if r["status"] == "breached"]
    low = [r["name"] for r in results if r["status"] == "budget_low"]
    unknown = [r["name"] for r in results if r["status"] == "insufficient_data"]
    return {
        "slos": results,
        "breached": breached,
        "budget_low": low,
        "insufficient_data": unknown,
        # Written rule (WP-5): exhausted budget -> recommend change freeze
        # to governance. This module cannot freeze anything itself.
        "change_freeze_recommended": bool(breached),
        "change_freeze_rule": (
            "error budget exhausted -> governance decides change freeze; "
            "reliability fixes exempt; shadow module never enforces"),
        "live_effect": LIVE_EFFECT,
    }


# --------------------------------------------------------------------------
# Deploy parity (Knight lesson): device vs cloud build/config fingerprints.
# Hashes and key *names* only -- never secret values.
# --------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parity_manifest(root: Path, rel_paths: Iterable[str],
                    env_key_names: Iterable[str] = ()) -> Dict[str, Any]:
    """Fingerprint a tree: per-file SHA-256 + sorted env key names."""
    root = Path(root)
    files: Dict[str, Optional[str]] = {}
    for rel in sorted(set(rel_paths)):
        p = root / rel
        files[rel.replace("\\", "/")] = _sha256_file(p) if p.is_file() else None
    return {
        "files": files,
        "env_key_names": sorted(set(env_key_names)),
        "live_effect": LIVE_EFFECT,
    }


def compare_parity(expected: Mapping[str, Any],
                   actual: Mapping[str, Any]) -> Dict[str, Any]:
    """Named parity verdict; missing/mismatched/extra are distinct."""
    exp_files = dict(expected.get("files", {}))
    act_files = dict(actual.get("files", {}))
    missing = sorted(k for k, v in exp_files.items()
                     if v is not None and act_files.get(k) is None)
    mismatched = sorted(k for k, v in exp_files.items()
                        if v is not None and act_files.get(k) not in (None, v))
    extra = sorted(k for k in act_files if k not in exp_files)
    exp_keys = set(expected.get("env_key_names", []))
    act_keys = set(actual.get("env_key_names", []))
    ok = not (missing or mismatched or extra
              or exp_keys != act_keys)
    return {
        "ok": ok,
        "status": "parity_ok" if ok else "parity_break",
        "missing_files": missing,
        "mismatched_files": mismatched,
        "extra_files": extra,
        "missing_env_keys": sorted(exp_keys - act_keys),
        "extra_env_keys": sorted(act_keys - exp_keys),
        "live_effect": LIVE_EFFECT,
    }


# --------------------------------------------------------------------------
# Recovery drill: backup -> verify -> restore into an isolated root, timed.
# Never restores over a live tree: target must differ from source root.
# --------------------------------------------------------------------------

def recovery_drill(source_root: Path, work_dir: Path,
                   sources: Optional[Sequence[str]] = None,
                   note: str = "sre-recovery-drill") -> Dict[str, Any]:
    source_root = Path(source_root).resolve()
    work_dir = Path(work_dir).resolve()
    target = work_dir / "restored"
    if target == source_root or source_root in target.parents:
        return {"ok": False, "status": "refused_target_inside_source",
                "live_effect": LIVE_EFFECT}
    work_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    made = backup(work_dir / "backups", root=source_root,
                  sources=sources, note=note)
    t_backup = time.monotonic()
    chk = verify(Path(made["archive"]))
    t_verify = time.monotonic()
    if not chk["ok"]:
        return {"ok": False, "status": "verify_failed", "backup": made,
                "verify": chk, "live_effect": LIVE_EFFECT}
    done = restore(Path(made["archive"]), target)
    t_restore = time.monotonic()
    ok = bool(done.get("applied")) and not done.get("conflicts")
    return {
        "ok": ok,
        "status": "drill_passed" if ok else "drill_failed",
        "archive": made["archive"],
        "file_count": made["count"],
        "byte_total": made["byte_total"],
        "restored_count": len(done.get("restored", [])),
        "conflicts": done.get("conflicts", []),
        "timings_seconds": {
            "backup": round(t_backup - t0, 3),
            "verify": round(t_verify - t_backup, 3),
            "restore": round(t_restore - t_verify, 3),
            "total": round(t_restore - t0, 3),
        },
        "isolated_target": str(target),
        "live_effect": LIVE_EFFECT,
    }


POSTMORTEM_REQUIRED_FIELDS = (
    "incident", "detected_at", "resolved_at", "user_impact",
    "timeline", "root_cause", "what_went_well", "action_items",
)


def validate_postmortem(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """Blameless postmortem completeness check (names missing fields)."""
    missing = [f for f in POSTMORTEM_REQUIRED_FIELDS
               if not str(doc.get(f, "")).strip()
               and not doc.get(f)]
    return {"ok": not missing, "missing_fields": missing,
            "blameless_rule": "systems and processes, never a person",
            "live_effect": LIVE_EFFECT}
