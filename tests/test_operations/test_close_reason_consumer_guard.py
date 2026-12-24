"""Consumer guard for the stored ``deals.close_reason`` label.

Rows ingested before 2026-12-24 00:12:40 EET carry an INVERTED label
(stored ``so`` means SL, ``rollover`` means TP, ``tp`` means expert, ...)
with ``close_reason_raw IS NULL``; later rows carry the correct label plus
the raw MT5 reason code. Reading the stored label directly therefore
silently inverts history. The only sanctioned readers are
``operations.management_proof.interpret_stored_close_reason`` (era-aware)
and, for SQL, the ``deals_close_reason_corrected`` view.

This guard turns that discipline from memory into a CI gate: any direct
read of the stored label in production Python outside the named allowlist
fails the suite. Writes, dict keys, keyword arguments and parameter names
are not reads and are not flagged; ``close_reason_raw`` is the era
discriminator and reading it is always fine.

Design: files/execution-quality-measurement/
close-reason-relabel-audit-design-2026-12-24.md (option C-1 + guard).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Directories that are not production Python: tests (fixtures legitimately
# construct/inspect stored labels), VCS/venv/cache, vendored skills, the
# dashboard tree, MT5 portable installs and runtime/data output.
EXCLUDE_DIRS = {
    ".git",
    ".github",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "tests",
    "TAIG Dash",
    "mt5-dev",
    "mt5-portable",
    "logs",
    "_runtime",
    "_llm",
    ".data",
    ".proofs",
    ".pytest_cache",
}

# Files allowed to read the stored label directly, each with its reason.
# Inventory verified 2026-12-24 against main 2b49f65 (132 close_reason
# hits tree-wide): the writers (execution/mt5_adapter.py,
# execution/trade_persistence.py), schema (persistence/models_trades.py,
# persistence/db.py), operations/close_measurement.py (classifies from the
# raw code; label arrives as a parameter), operations/learning_core.py
# (calls the interpreter) and challenge/{headroom,weekend}.py (unrelated
# policy dict keys) contain no direct-read pattern, so they need — and
# get — no allowlist entry: a future direct read there will fail here.
ALLOWLIST: dict[str, str] = {
    "operations/management_proof.py": (
        "the interpreter itself (interpret_stored_close_reason) plus its "
        "audit passthrough close_reason_stored beside the interpreted label"
    ),
    "operations/per_execution_learning.py": (
        "reads exit_deal.close_reason only to feed "
        "interpret_stored_close_reason together with close_reason_raw"
    ),
    "persistence/repositories_trades.py": (
        "writer: payload.get('close_reason') is the ingestion value being "
        "stored on the row, not a read of stored history"
    ),
}

_SQL_READ = re.compile(
    r"\bclose_reason\b", re.IGNORECASE
)
_SQL_CONTEXT = re.compile(
    r"\b(select|from\s+deals|update\s+deals|deals\s*\.)\b", re.IGNORECASE
)


def _is_label_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == "close_reason"


def find_direct_reads(source: str) -> list[str]:
    """Return ``line:pattern`` for every direct stored-label read."""
    tree = ast.parse(source)
    hits: list[str] = []
    for node in ast.walk(tree):
        # obj.close_reason (load only; assignment is a write)
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "close_reason"
            and isinstance(node.ctx, ast.Load)
        ):
            hits.append(f"{node.lineno}:attribute .close_reason")
        # mapping["close_reason"] (load only)
        elif (
            isinstance(node, ast.Subscript)
            and _is_label_constant(node.slice)
            and isinstance(node.ctx, ast.Load)
        ):
            hits.append(f"{node.lineno}:subscript ['close_reason']")
        elif isinstance(node, ast.Call):
            func = node.func
            # mapping.get("close_reason", ...)
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "get"
                and node.args
                and _is_label_constant(node.args[0])
            ):
                hits.append(f"{node.lineno}:.get('close_reason')")
            # getattr(obj, "close_reason", ...)
            elif (
                isinstance(func, ast.Name)
                and func.id == "getattr"
                and len(node.args) >= 2
                and _is_label_constant(node.args[1])
            ):
                hits.append(f"{node.lineno}:getattr(..., 'close_reason')")
        # SQL text selecting the stored column from deals
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _SQL_READ.search(node.value) and _SQL_CONTEXT.search(node.value):
                # The corrected view is the sanctioned SQL surface.
                if "deals_close_reason_corrected" not in node.value:
                    hits.append(f"{node.lineno}:SQL deals.close_reason")
    return hits


def scan_production_tree(root: Path = REPO_ROOT) -> dict[str, list[str]]:
    """Map repo-relative posix path -> direct-read hits, production only."""
    found: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        try:
            # utf-8-sig: several production files carry a BOM, which
            # ast.parse rejects as U+FEFF when read as plain utf-8.
            source = path.read_text(encoding="utf-8-sig", errors="strict")
        except (OSError, UnicodeDecodeError) as exc:
            found[rel.as_posix()] = [f"unreadable: {exc}"]
            continue
        try:
            hits = find_direct_reads(source)
        except SyntaxError as exc:
            found[rel.as_posix()] = [f"unparseable: {exc}"]
            continue
        if hits:
            found[rel.as_posix()] = hits
    return found


def test_no_direct_stored_close_reason_reads_outside_allowlist() -> None:
    found = scan_production_tree()
    violations = {
        rel: hits for rel, hits in found.items() if rel not in ALLOWLIST
    }
    assert not violations, (
        "direct reads of stored deals.close_reason bypass the era-aware "
        "interpreter (pre-2026-12-24 labels are inverted); route through "
        "operations.management_proof.interpret_stored_close_reason or the "
        "deals_close_reason_corrected view, or add a named-reason "
        f"allowlist entry: {violations}"
    )


def test_allowlist_entries_are_live_and_reasoned() -> None:
    """A stale allowlist entry must fail, not silently widen the gate."""
    found = scan_production_tree()
    for rel, reason in ALLOWLIST.items():
        assert reason.strip(), f"allowlist entry without reason: {rel}"
        assert (REPO_ROOT / rel).is_file(), f"allowlisted file gone: {rel}"
        assert found.get(rel), (
            f"allowlist entry {rel} no longer contains a direct read; "
            "remove it so the gate stays exact"
        )


def test_guard_flags_synthetic_bypasses() -> None:
    bypasses = {
        "attribute": "reason = deal.close_reason\n",
        "subscript": "reason = deal['close_reason']\n",
        "get": "reason = deal.get('close_reason')\n",
        "getattr": "reason = getattr(deal, 'close_reason', None)\n",
        "sql": "q = 'SELECT close_reason FROM deals WHERE id = ?'\n",
        "sql_qualified": "q = 'SELECT d.close_reason FROM deals d'\n",
    }
    for name, source in bypasses.items():
        assert find_direct_reads(source), f"guard missed synthetic {name}"


def test_guard_ignores_writes_keys_params_and_raw() -> None:
    clean = (
        "metadata['close_reason'] = name\n"
        "row.close_reason = value\n"
        "payload = {'close_reason': name, 'close_reason_raw': raw}\n"
        "def classify(close_reason=None, close_reason_raw=None):\n"
        "    return close_reason_raw\n"
        "raw = deal.close_reason_raw\n"
        "raw = deal.get('close_reason_raw')\n"
        "label = interpret_stored_close_reason(deal)\n"
        "q = 'SELECT close_reason_corrected FROM deals_close_reason_corrected'\n"
        "policy = {'close_reason': 'policy states no weekend behaviour'}\n"
    )
    assert find_direct_reads(clean) == []


def test_interpreter_feed_is_allowlisted_by_file_not_by_pattern() -> None:
    """The per_execution_learning feed shape is still a direct read.

    It passes only because that file is allowlisted with a named reason;
    copying the same shape into a new module must fail the guard.
    """
    feed = (
        "label = interpret_stored_close_reason({\n"
        "    'close_reason': exit_deal.close_reason,\n"
        "    'close_reason_raw': getattr(exit_deal, 'close_reason_raw', None)})\n"
    )
    assert find_direct_reads(feed), "feed shape must register as a read"
    assert "operations/per_execution_learning.py" in ALLOWLIST
