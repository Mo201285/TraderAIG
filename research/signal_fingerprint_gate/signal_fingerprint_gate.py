#!/usr/bin/env python3
"""Signal-fingerprint gate for BrightFunded sealed generation.

Rejects, BEFORE sealing or trial registration, any candidate card whose
canonical signal specification (or any effective variant specification)
exactly matches a previously sealed card/variant. Exactness is decided by
SHA-256 over a normalized canonical JSON encoding of the specification:
key order, 1 vs 1.0, symbol casing/whitespace, and direction/direction_sign
aliasing do not create a "new" signal. Near matches (same symbol + rule +
direction) are reported as warnings and require a written distinct
mechanism; they do not pass silently.

Two fingerprints are checked (2026-12-23 tightening after run174, where
BF6232 exploitation and BF6247 exploration shared the identical canonical
signal XAGUSD H1 ref_h10/entry12/move_k0.4 under different family names
and passed on the rule-name difference alone):

1. Full-spec fingerprint: the whole specification as written (unchanged
   historical behaviour; the sealed index keeps these fingerprints).
2. Canonical-signal fingerprint: built from the actual signal components
   only. Narrative name fields (slot, family, mechanism, ...) never enter
   it. ``rule`` and ``*_mech`` are also stripped whenever the specification
   carries explicit computation components (``*_kind`` / ``*_params``),
   because the engine then dispatches on kind+params and the rule/mech
   strings are family labels, not computation. In legacy specifications
   with no explicit computation components the rule name IS the computation
   identifier (the engine dispatches on it), so it stays in the tuple;
   stripping it there would merge thousands of genuinely different
   computations that share only an execution shape. New cards must carry
   explicit computation components in ``canonical``; a name-only
   specification is not a distinct signal.

A match on either fingerprint against a prior sealed card/variant, or
against another card in the same candidate batch (any slot), is
REJECT_duplicate_signal before sealing, registration, or data.

Shadow/research only. live_effect: none. No orders, clearance, or consent.

Usage:
  signal_fingerprint_gate.py check CANDIDATE.json [--prior-dir DIR]
  signal_fingerprint_gate.py index [--prior-dir DIR] [--out FILE]
Exit codes: 0 = pass, 2 = duplicate rejected, 1 = usage/IO error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALIASES = {"direction_sign": "direction"}
SYMBOL_KEYS = {"symbol", "signal_symbol", "symbols", "symbols_traded"}
# Narrative/label fields: never part of the signal computation.
NAME_ONLY_KEYS = {
    "slot", "family", "family_class", "mechanism", "name", "label",
    "description", "counterparty", "why_persists", "death_condition",
    "eligibility", "asset_class", "card_id", "id",
}


def normalize(value, key=None):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            nk = ALIASES.get(k, k)
            out[nk] = normalize(v, nk)
        return dict(sorted(out.items()))
    if isinstance(value, list):
        items = [normalize(v, key) for v in value]
        if key in SYMBOL_KEYS:
            items = sorted(items)
        return items
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        f = float(value)
        return int(f) if f.is_integer() else f
    if isinstance(value, str):
        s = " ".join(value.split())
        if key in SYMBOL_KEYS:
            s = s.upper()
        return s
    return value


def fingerprint(spec) -> str:
    blob = json.dumps(normalize(spec), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def has_explicit_computation(spec) -> bool:
    """True when the spec itself carries the computation (kind/params),
    so rule/*_mech strings are narrative family labels, not dispatch keys."""
    return isinstance(spec, dict) and any(
        k.endswith("_kind") or (k.endswith("_params") and isinstance(v, dict))
        for k, v in spec.items())


def canonical_signal_spec(spec):
    """Actual signal components only: narrative name fields removed;
    rule/*_mech removed too when explicit computation components are
    present (see module docstring for the legacy exception)."""
    if not isinstance(spec, dict):
        return spec
    strip_rule_names = has_explicit_computation(spec)

    def clean(value):
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if k in NAME_ONLY_KEYS:
                    continue
                if strip_rule_names and (k == "rule" or k.endswith("_mech")):
                    continue
                out[k] = clean(v)
            return out
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value

    return clean(spec)


def signal_fingerprint(spec) -> str:
    return fingerprint(canonical_signal_spec(spec))


def extract_cards(doc):
    """Yield (card_id, canonical_spec, variants_dict) from any sealed file shape."""
    if isinstance(doc, dict):
        if "cards" in doc and isinstance(doc["cards"], list):
            for card in doc["cards"]:
                yield from extract_cards(card)
            return
        spec = doc.get("canonical") or doc.get("canonical_rule")
        cid = doc.get("card_id") or doc.get("id")
        if spec is not None and cid:
            variants = doc.get("variants") if isinstance(doc.get("variants"), dict) else {}
            yield str(cid), spec, variants
            return
        for v in doc.values():
            yield from extract_cards(v)
    elif isinstance(doc, list):
        for v in doc:
            yield from extract_cards(v)


def effective_specs(card_id, spec, variants):
    """Canonical plus each variant override merged onto canonical."""
    yield card_id, "canonical", spec
    for name, override in sorted((variants or {}).items()):
        if name == "canonical" or not isinstance(override, dict) or not override:
            continue
        merged = dict(spec)
        merged.update(override)
        yield card_id, f"variant:{name}", merged


def _load_prior_all(prior_dir: Path, exclude: Path | None = None):
    """Full-spec index, canonical-signal index, and card list."""
    index: dict[str, list[dict]] = {}
    signal_index: dict[str, list[dict]] = {}
    cards = []
    for path in sorted(prior_dir.glob("*sealed*.json")):
        if exclude is not None and path.resolve() == exclude.resolve():
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        for cid, spec, variants in extract_cards(doc):
            cards.append((cid, spec))
            for ecid, kind, espec in effective_specs(cid, spec, variants):
                entry = {"card_id": ecid, "kind": kind, "file": path.name}
                index.setdefault(fingerprint(espec), []).append(entry)
                signal_index.setdefault(signal_fingerprint(espec),
                                        []).append(entry)
    return index, signal_index, cards


def load_prior(prior_dir: Path, exclude: Path | None = None):
    """Map fingerprint -> list of {card_id, kind, file}; also card list."""
    index, _signal_index, cards = _load_prior_all(prior_dir, exclude)
    return index, cards


def near_key(spec):
    if not isinstance(spec, dict):
        return None
    n = normalize(spec)
    symbol = n.get("symbol") or n.get("symbols") or n.get("symbols_traded")
    if isinstance(symbol, list):
        symbol = tuple(symbol)
    rule = n.get("rule")
    direction = n.get("direction")
    if symbol is None or rule is None or direction is None:
        return None
    return (str(symbol), str(rule), str(direction))


def check_candidate(candidate_path: Path, prior_dir: Path) -> dict:
    index, signal_index, prior_cards = _load_prior_all(
        prior_dir, exclude=candidate_path)
    near = {}
    for cid, spec in prior_cards:
        k = near_key(spec)
        if k:
            near.setdefault(k, []).append(cid)
    doc = json.loads(candidate_path.read_text(encoding="utf-8"))
    seen_in_batch: dict[str, str] = {}
    seen_signal_in_batch: dict[str, str] = {}
    results = []
    rejected = False
    for cid, spec, variants in extract_cards(doc):
        for ecid, kind, espec in effective_specs(cid, spec, variants):
            fp = fingerprint(espec)
            sfp = signal_fingerprint(espec)
            dup_prior = index.get(fp, [])
            # Canonical-signal match: same actual signal under any
            # family/rule/slot name (run174 BF6232/BF6247 hole).
            dup_signal_prior = [e for e in signal_index.get(sfp, [])
                                if e not in dup_prior]
            dup_batch = seen_in_batch.get(fp)
            dup_signal_batch = seen_signal_in_batch.get(sfp)
            seen_in_batch.setdefault(fp, f"{ecid}/{kind}")
            seen_signal_in_batch.setdefault(sfp, f"{ecid}/{kind}")
            # A card's own variants legitimately share its batch slot;
            # only a canonical spec colliding with an earlier card (any
            # slot) or any spec colliding with a prior sealed card counts.
            batch_hit = dup_batch if dup_batch is not None else dup_signal_batch
            is_dup = (bool(dup_prior) or bool(dup_signal_prior)
                      or (batch_hit is not None and kind == "canonical"))
            if is_dup:
                rejected = True
            results.append({
                "card_id": ecid, "kind": kind, "fingerprint": fp,
                "signal_fingerprint": sfp,
                "duplicate_of_prior": dup_prior,
                "duplicate_signal_of_prior": dup_signal_prior,
                "duplicate_in_batch": batch_hit if kind == "canonical" else None,
                "verdict": "REJECT_duplicate_signal" if is_dup else "pass",
            })
        k = near_key(spec)
        warnings = [c for c in near.get(k, []) if c != cid] if k else []
        if warnings:
            results.append({"card_id": cid, "kind": "near_proximity_warning",
                            "same_symbol_rule_direction_as": warnings,
                            "verdict": "warn_requires_written_distinct_mechanism"})
    return {"candidate": candidate_path.name, "prior_cards": len(prior_cards),
            "prior_fingerprints": len(index),
            "prior_signal_fingerprints": len(signal_index),
            "rejected": rejected,
            "results": results, "live_effect": "none"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("candidate")
    c.add_argument("--prior-dir", default=str(HERE))
    i = sub.add_parser("index")
    i.add_argument("--prior-dir", default=str(HERE))
    i.add_argument("--out")
    args = ap.parse_args(argv)
    prior_dir = Path(args.prior_dir)
    if args.cmd == "index":
        index, signal_index, cards = _load_prior_all(prior_dir)
        groups = {fp: v for fp, v in index.items()
                  if len({x["card_id"] for x in v if x["kind"] == "canonical"}) > 1}
        signal_groups = {
            fp: v for fp, v in signal_index.items()
            if len({x["card_id"] for x in v if x["kind"] == "canonical"}) > 1}
        payload = {"prior_cards": len(cards), "fingerprints": len(index),
                   "signal_fingerprints": len(signal_index),
                   "duplicate_canonical_groups": groups,
                   "duplicate_signal_canonical_groups": signal_groups,
                   "live_effect": "none"}
        text = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    report = check_candidate(Path(args.candidate), prior_dir)
    print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    return 2 if report["rejected"] else 0


if __name__ == "__main__":
    sys.exit(main())
