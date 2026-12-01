"""Fixed pairs provider: the single account-independent pair universe.

The provider reads the static, versioned ``pairs.yaml`` beside this module
and answers one question for the whole desk: "which pairs exist, by asset
class?" It is read-only and knows nothing about accounts, competitions,
strategies, or consent.

Consumers:
- Research first: the Strategy Lab and the research queue generate and test
  strategies on the provider's pairs (`pairs_by_class` / `provider_symbols`).
- The live engine second: `derive_active_symbols` uses the provider as the
  ceiling, so the active set is provider ∩ configured ∩ cleared ∩
  policy-allowed. The per-account configured list can only narrow the
  provider, never widen it.

Fail-closed: a missing or malformed file yields no pairs at all (and a
warning), so the live engine idles rather than trading on a guessed
universe. The file is re-read on every call, so an operator's versioned
change lands without a restart -- the same convention as the strategy
registry.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

import yaml

log = logging.getLogger(__name__)

#: Asset classes the provider classifies. Indices joined 2026-12-01 by
#: standing owner rule (monthly competitions always activate Forex +
#: indices + crypto); the class follows the same fail-closed pattern.
ASSET_CLASSES = ("forex", "crypto", "metal", "indices")

_CONFIG_FILENAME = "pairs.yaml"


def pairs_config_path() -> Path:
    """Path of the versioned pairs file (beside this module).

    Resolved from ``__file__``, never from the working directory, so it
    works from any checkout or worktree. Tests monkeypatch this function,
    the same pattern as ``research.strategy_lab.priors.registry_path_for``.
    """
    return Path(__file__).resolve().parent / _CONFIG_FILENAME


def _valid_symbol(value: object) -> Optional[str]:
    sym = str(value or "").strip().upper()
    if not sym:
        return None
    if not sym.replace(".", "").replace("_", "").replace("-", "").isalnum():
        return None
    return sym


def load_pairs(path: Optional[Path] = None) -> Dict[str, List[str]]:
    """Parse the pairs file into ``{asset_class: [symbols]}``.

    Returns every class as an empty list on any structural failure (missing
    file, malformed YAML, wrong shape): fail-closed. A single bad symbol is
    dropped with a warning; an unknown class is ignored with a warning.
    """
    empty = {cls: [] for cls in ASSET_CLASSES}
    cfg_path = Path(path) if path is not None else pairs_config_path()
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except Exception as exc:  # noqa: BLE001 - unreadable file fails closed
        log.warning("pairs provider: cannot read %s: %s", cfg_path, exc)
        return empty
    if not isinstance(data, dict):
        log.warning("pairs provider: %s is not a mapping; no pairs",
                    cfg_path)
        return empty
    out = {cls: [] for cls in ASSET_CLASSES}
    for cls, symbols in data.items():
        if cls == "version":
            continue
        if cls not in ASSET_CLASSES:
            log.warning("pairs provider: unknown asset class %r ignored",
                        cls)
            continue
        if not isinstance(symbols, list):
            log.warning("pairs provider: class %r is not a list; ignored",
                        cls)
            continue
        for value in symbols:
            sym = _valid_symbol(value)
            if sym is None:
                log.warning("pairs provider: invalid symbol %r in class %r "
                            "ignored", value, cls)
                continue
            if sym not in out[cls]:
                out[cls].append(sym)
    return out


def pairs_by_class(asset_class: str,
                   path: Optional[Path] = None) -> List[str]:
    """Pairs of one asset class, in file order; [] for an unknown class."""
    cls = str(asset_class or "").strip().lower()
    if cls not in ASSET_CLASSES:
        return []
    return list(load_pairs(path).get(cls, []))


def provider_symbols(path: Optional[Path] = None) -> List[str]:
    """The whole provider universe, in file order (forex, crypto, metal,
    indices).

    The canonical ceiling for the desk: research generates on these pairs,
    and the live engine never considers a symbol outside this list.
    """
    pairs = load_pairs(path)
    out: List[str] = []
    for cls in ASSET_CLASSES:
        for sym in pairs.get(cls, []):
            if sym not in out:
                out.append(sym)
    return out
