"""Validate and operate the repository's tactical Control Room ledger."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
CONTROL_ROOM = ROOT / "docs" / "control-room"
TASK_STATUSES = {"pending", "in_progress", "blocked", "ready_for_review", "done"}
BLOCKER_STATUSES = {"needs_revalidation", "open", "resolved"}


def _read_yaml(path: Path, errors: list[str]) -> dict[str, Any]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        errors.append(f"{path}: cannot read YAML: {exc}")
        return {}
    if not isinstance(value, dict):
        errors.append(f"{path}: expected a YAML mapping")
        return {}
    return value


def _repo_file(root: Path, value: Any, label: str, errors: list[str]) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{label}: expected a non-empty repository-relative path")
        return None
    candidate = (root / value).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        errors.append(f"{label}: path escapes the repository: {value}")
        return None
    if not candidate.exists():
        errors.append(f"{label}: repository path does not exist: {value}")
        return None
    return candidate


def validate(
    root: Path = ROOT,
    control_room: Path = CONTROL_ROOM,
) -> list[str]:
    """Return ledger integrity errors; an empty list means structurally valid."""
    root = root.resolve()
    errors: list[str] = []
    task_path = control_room / "ledger" / "tasks.yaml"
    blocker_path = control_room / "ledger" / "blockers.yaml"
    manifest_path = control_room / "ledger" / "manifest.yaml"
    checksum_path = control_room / "ledger" / "snapshot.sha256"
    tasks_doc = _read_yaml(task_path, errors)
    blockers_doc = _read_yaml(blocker_path, errors)
    manifest = _read_yaml(manifest_path, errors)
    if manifest.get("schema_version") != 1:
        errors.append("manifest.yaml: unsupported or missing schema_version")
    if manifest.get("freshness") != "historical_unverified":
        errors.append("manifest.yaml: imported source must remain marked historical_unverified")
    if tasks_doc.get("schema_version") != 1 or blockers_doc.get("schema_version") != 1:
        errors.append("ledger files: unsupported or missing schema_version")
    try:
        checksum_lines = checksum_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        errors.append(f"{checksum_path}: cannot read snapshot checksums: {exc}")
        checksum_lines = []

    checksums: dict[str, str] = {}
    for line_number, line in enumerate(checksum_lines, start=1):
        digest, separator, relative_path = line.partition("  ")
        if not separator or not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"snapshot.sha256:{line_number}: invalid checksum entry")
            continue
        if relative_path in checksums:
            errors.append(f"snapshot.sha256:{line_number}: duplicate path {relative_path}")
            continue
        snapshot_file = _repo_file(root, relative_path, f"snapshot.sha256:{line_number}", errors)
        if snapshot_file is not None:
            actual_digest = hashlib.sha256(snapshot_file.read_bytes()).hexdigest()
            if actual_digest != digest:
                errors.append(f"snapshot changed: {relative_path}")
            checksums[relative_path] = digest

    snapshot_dirs = ("audits", "specs", "decisions", "gates", "sprints")
    snapshot_files = {
        path.relative_to(root).as_posix()
        for directory in snapshot_dirs
        for path in (control_room / directory).rglob("*.md")
    }
    source_index = control_room / "SOURCE_INDEX.md"
    if source_index.is_file():
        snapshot_files.add(source_index.relative_to(root).as_posix())
    if snapshot_files != set(checksums):
        missing_hashes = sorted(snapshot_files - set(checksums))
        missing_files = sorted(set(checksums) - snapshot_files)
        if missing_hashes:
            errors.append(f"snapshot.sha256: missing snapshot files: {', '.join(missing_hashes)}")
        if missing_files:
            errors.append(f"snapshot.sha256: entries are not imported snapshots: {', '.join(missing_files)}")
    if manifest.get("snapshot_file_count") != len(snapshot_files):
        errors.append("manifest.yaml: snapshot_file_count does not match imported snapshots")
    tasks = tasks_doc.get("tasks")
    blockers = blockers_doc.get("blockers")
    if not isinstance(tasks, list):
        errors.append("tasks.yaml: tasks must be a list")
        tasks = []
    if not isinstance(blockers, list):
        errors.append("blockers.yaml: blockers must be a list")
        blockers = []

    task_by_id: dict[str, dict[str, Any]] = {}
    for index, task in enumerate(tasks):
        label = f"tasks[{index}]"
        if not isinstance(task, dict):
            errors.append(f"{label}: expected a mapping")
            continue
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id:
            errors.append(f"{label}: missing task id")
            continue
        if task_id in task_by_id:
            errors.append(f"{label}: duplicate task id {task_id}")
        task_by_id[task_id] = task
        for field in ("title", "acceptance", "depends_on", "files", "evidence", "blocked_by"):
            if field not in task:
                errors.append(f"{task_id}: missing {field}")
        status = task.get("status")
        if not isinstance(status, str) or status not in TASK_STATUSES:
            errors.append(f"{task_id}: invalid status {status!r}")
        for field in ("depends_on", "files", "acceptance", "evidence", "blocked_by"):
            if not isinstance(task.get(field), list):
                errors.append(f"{task_id}: {field} must be a list")

        source = _repo_file(root, task.get("source"), f"{task_id}.source", errors)
        if source is not None and not source.is_file():
            errors.append(f"{task_id}.source: expected a file")
        for field in ("files", "evidence"):
            values = task.get(field, [])
            if isinstance(values, list):
                for value in values:
                    _repo_file(root, value, f"{task_id}.{field}", errors)

        pm_ref = task.get("pm_ref")
        if not isinstance(pm_ref, str) or "::" not in pm_ref:
            errors.append(f"{task_id}.pm_ref: expected 'path::exact text in source document'")
        else:
            pm_path_text, target_text = pm_ref.split("::", 1)
            pm_path = _repo_file(root, pm_path_text, f"{task_id}.pm_ref", errors)
            if pm_path is not None and target_text not in pm_path.read_text(encoding="utf-8"):
                errors.append(f"{task_id}.pm_ref: target text not found: {target_text}")

        if status == "done" and not task.get("evidence"):
            errors.append(f"{task_id}: done tasks require repository evidence")
        if status == "blocked" and not task.get("blocker_reason"):
            errors.append(f"{task_id}: blocked tasks require blocker_reason")

    blocker_by_id: dict[str, dict[str, Any]] = {}
    for index, blocker in enumerate(blockers):
        label = f"blockers[{index}]"
        if not isinstance(blocker, dict):
            errors.append(f"{label}: expected a mapping")
            continue
        blocker_id = blocker.get("id")
        if not isinstance(blocker_id, str) or not blocker_id:
            errors.append(f"{label}: missing blocker id")
            continue
        if blocker_id in blocker_by_id:
            errors.append(f"{label}: duplicate blocker id {blocker_id}")
        blocker_by_id[blocker_id] = blocker
        if not isinstance(blocker.get("status"), str) or blocker.get("status") not in BLOCKER_STATUSES:
            errors.append(f"{blocker_id}: invalid status {blocker.get('status')!r}")
        _repo_file(root, blocker.get("source"), f"{blocker_id}.source", errors)
        resolution_evidence = blocker.get("resolution_evidence", [])
        if not isinstance(resolution_evidence, list):
            errors.append(f"{blocker_id}.resolution_evidence must be a list")
        else:
            for value in resolution_evidence:
                _repo_file(root, value, f"{blocker_id}.resolution_evidence", errors)
        if blocker.get("status") == "resolved" and not resolution_evidence:
            errors.append(f"{blocker_id}: resolved blockers require repository evidence")
        related = blocker.get("related_tasks", [])
        if not isinstance(related, list):
            errors.append(f"{blocker_id}.related_tasks must be a list")
        else:
            for task_id in related:
                if task_id not in task_by_id:
                    errors.append(f"{blocker_id}: unknown related task {task_id!r}")
                elif (
                    blocker.get("status") == "open"
                    and blocker_id not in task_by_id[task_id].get("blocked_by", [])
                ):
                    errors.append(f"{blocker_id}: task {task_id} does not link back to this blocker")

    for task_id, task in task_by_id.items():
        dependencies = task.get("depends_on", [])
        if not isinstance(dependencies, list):
            continue
        for dependency in dependencies:
            if dependency not in task_by_id:
                errors.append(f"{task_id}: unknown dependency {dependency!r}")
            elif dependency == task_id:
                errors.append(f"{task_id}: cannot depend on itself")
            elif task.get("status") == "done" and task_by_id[dependency].get("status") != "done":
                errors.append(f"{task_id}: done task has unfinished dependency {dependency}")
        blocked_by = task.get("blocked_by", [])
        if isinstance(blocked_by, list):
            for blocker_id in blocked_by:
                if blocker_id not in blocker_by_id:
                    errors.append(f"{task_id}: unknown blocker {blocker_id!r}")
                elif task.get("status") == "done" and blocker_by_id[blocker_id].get("status") != "resolved":
                    errors.append(f"{task_id}: done task has unresolved blocker {blocker_id}")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            errors.append(f"dependency cycle includes {task_id}")
            return
        if task_id in visited:
            return
        visiting.add(task_id)
        task = task_by_id.get(task_id, {})
        for dependency in task.get("depends_on", []):
            if dependency in task_by_id:
                visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in task_by_id:
        visit(task_id)
    return errors


def _load_ledgers() -> tuple[dict[str, Any], dict[str, Any]]:
    errors: list[str] = []
    tasks = _read_yaml(CONTROL_ROOM / "ledger" / "tasks.yaml", errors)
    blockers = _read_yaml(CONTROL_ROOM / "ledger" / "blockers.yaml", errors)
    if errors:
        raise ValueError("\n".join(errors))
    return tasks, blockers


def _write_tasks(tasks: dict[str, Any]) -> None:
    path = CONTROL_ROOM / "ledger" / "tasks.yaml"
    path.write_text(
        yaml.safe_dump(tasks, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )


def _write_blockers(blockers: dict[str, Any]) -> None:
    path = CONTROL_ROOM / "ledger" / "blockers.yaml"
    path.write_text(
        yaml.safe_dump(blockers, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )


def _ready(task: dict[str, Any], task_by_id: dict[str, dict[str, Any]],
           blocker_by_id: dict[str, dict[str, Any]]) -> bool:
    if task.get("status") != "pending":
        return False
    if any(task_by_id[dep].get("status") != "done" for dep in task.get("depends_on", [])):
        return False
    return all(
        blocker_by_id[blocker].get("status") == "resolved"
        for blocker in task.get("blocked_by", [])
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="validate task/blocker ledgers and references")
    commands.add_parser("list", help="list tracked tasks")
    commands.add_parser("next", help="show the first unblocked pending task")
    show = commands.add_parser("show", help="show one task")
    show.add_argument("task_id")
    start = commands.add_parser("start", help="move a ready pending task to in_progress")
    start.add_argument("task_id")
    done = commands.add_parser("done", help="close a task with repository evidence")
    done.add_argument("task_id")
    done.add_argument("--evidence", action="append", default=[],
                      help="repository-relative evidence path; repeat for multiple paths")
    review = commands.add_parser("review", help="mark work ready for review with evidence")
    review.add_argument("task_id")
    review.add_argument("--evidence", action="append", required=True,
                        help="repository-relative evidence path; repeat for multiple paths")
    block = commands.add_parser("block", help="mark a task blocked with a reason")
    block.add_argument("task_id")
    block.add_argument("--reason", required=True)
    block.add_argument("--blocker-id", required=True)
    unblock = commands.add_parser("unblock", help="return a task to pending after blockers resolve")
    unblock.add_argument("task_id")
    resolve = commands.add_parser("resolve-blocker", help="resolve a blocker with repository evidence")
    resolve.add_argument("blocker_id")
    resolve.add_argument("--evidence", action="append", required=True,
                         help="repository-relative evidence path; repeat for multiple paths")
    args = parser.parse_args(argv)

    errors = validate()
    if args.command == "validate":
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print("Control Room ledgers valid.")
        return 0
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    try:
        tasks_doc, blockers_doc = _load_ledgers()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    tasks = tasks_doc["tasks"]
    task_by_id = {task["id"]: task for task in tasks}
    blocker_by_id = {blocker["id"]: blocker for blocker in blockers_doc["blockers"]}

    if args.command == "list":
        for task in tasks:
            print(f"{task['id']}\t{task['status']}\t{task['title']}")
        return 0
    if args.command == "next":
        task = next((item for item in tasks if _ready(item, task_by_id, blocker_by_id)), None)
        if task is None:
            print("No unblocked pending tasks.")
            return 0
        print(f"{task['id']}: {task['title']}")
        for criterion in task.get("acceptance", []):
            print(f"- {criterion}")
        return 0
    if args.command == "show":
        task = task_by_id.get(args.task_id)
        if task is None:
            print(f"Unknown task: {args.task_id}", file=sys.stderr)
            return 1
        print(yaml.safe_dump(task, sort_keys=False, allow_unicode=True, width=100))
        return 0

    if args.command == "resolve-blocker":
        blocker = blocker_by_id.get(args.blocker_id)
        if blocker is None:
            print(f"Unknown blocker: {args.blocker_id}", file=sys.stderr)
            return 1
        evidence_errors = []
        for item in args.evidence:
            _repo_file(ROOT, item, f"{args.blocker_id}.resolution_evidence", evidence_errors)
        if evidence_errors:
            print("\n".join(evidence_errors), file=sys.stderr)
            return 1
        blocker["status"] = "resolved"
        blocker["resolution_evidence"] = list(dict.fromkeys(args.evidence))
        _write_blockers(blockers_doc)
        errors = validate()
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print(f"{args.blocker_id}: resolved")
        return 0

    task = task_by_id.get(args.task_id)
    if task is None:
        print(f"Unknown task: {args.task_id}", file=sys.stderr)
        return 1
    if args.command == "start":
        if not _ready(task, task_by_id, blocker_by_id):
            print(f"Task is not ready to start: {args.task_id}", file=sys.stderr)
            return 1
        task["status"] = "in_progress"
    elif args.command == "review":
        if task.get("status") != "in_progress":
            print("Only an in-progress task can be marked ready for review.", file=sys.stderr)
            return 1
        evidence_errors = []
        for item in args.evidence:
            _repo_file(ROOT, item, f"{args.task_id}.evidence", evidence_errors)
        if evidence_errors:
            print("\n".join(evidence_errors), file=sys.stderr)
            return 1
        task["status"] = "ready_for_review"
        task["evidence"] = list(dict.fromkeys([*task.get("evidence", []), *args.evidence]))
    elif args.command == "done":
        if task.get("status") != "ready_for_review":
            print("Only a ready-for-review task can be closed.", file=sys.stderr)
            return 1
        evidence_errors = []
        for item in args.evidence:
            _repo_file(ROOT, item, f"{args.task_id}.evidence", evidence_errors)
        if evidence_errors:
            print("\n".join(evidence_errors), file=sys.stderr)
            return 1
        if any(task_by_id[dep].get("status") != "done" for dep in task.get("depends_on", [])):
            print("All task dependencies must be done first.", file=sys.stderr)
            return 1
        unresolved = [
            blocker_id for blocker_id in task.get("blocked_by", [])
            if blocker_by_id[blocker_id].get("status") != "resolved"
        ]
        if unresolved:
            print(f"Resolve linked blockers first: {', '.join(unresolved)}", file=sys.stderr)
            return 1
        task["status"] = "done"
        task["evidence"] = list(dict.fromkeys([*task.get("evidence", []), *args.evidence]))
        if not task["evidence"]:
            print("A task must have review evidence before it can be closed.", file=sys.stderr)
            return 1
    elif args.command == "block":
        if not args.reason.strip():
            print("A non-empty blocker reason is required.", file=sys.stderr)
            return 1
        if task.get("status") == "done":
            print("A completed task cannot be blocked.", file=sys.stderr)
            return 1
        blocker = blocker_by_id.get(args.blocker_id)
        if blocker is None:
            blocker = {
                "id": args.blocker_id,
                "title": args.reason.strip(),
                "impact": f"Blocks task {args.task_id}",
                "related_tasks": [args.task_id],
                "status": "open",
                "source": task["source"],
            }
            blockers_doc["blockers"].append(blocker)
            blocker_by_id[args.blocker_id] = blocker
        else:
            blocker["status"] = "open"
            blocker["title"] = args.reason.strip()
            blocker["impact"] = f"Blocks task {args.task_id}"
            blocker.pop("resolution_evidence", None)
            related = blocker.setdefault("related_tasks", [])
            if args.task_id not in related:
                related.append(args.task_id)
        if args.blocker_id not in task["blocked_by"]:
            task["blocked_by"].append(args.blocker_id)
        task["status"] = "blocked"
        task["blocker_reason"] = args.reason.strip()
    elif args.command == "unblock":
        if task.get("status") != "blocked":
            print("Only a blocked task can be unblocked.", file=sys.stderr)
            return 1
        unresolved = [
            blocker_id for blocker_id in task.get("blocked_by", [])
            if blocker_by_id[blocker_id].get("status") != "resolved"
        ]
        if unresolved:
            print(f"Resolve linked blockers first: {', '.join(unresolved)}", file=sys.stderr)
            return 1
        task["status"] = "pending"
        task.pop("blocker_reason", None)

    if args.command == "block":
        _write_blockers(blockers_doc)
    _write_tasks(tasks_doc)
    errors = validate()
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"{args.task_id}: {task['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
