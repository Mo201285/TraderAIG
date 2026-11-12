from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from scripts.control_room import validate


def _write_minimal_ledgers(
    root: Path,
    *,
    tasks: list[dict],
    blockers: list[dict] | None = None,
) -> Path:
    control_room = root / "docs" / "control-room"
    (control_room / "ledger").mkdir(parents=True)
    (root / "PROJECT_MAP.md").write_text("## Work\n- Control Room integration\n", encoding="utf-8")
    (control_room / "source.md").write_text("source snapshot\n", encoding="utf-8")
    (root / "evidence.md").write_text("verified evidence\n", encoding="utf-8")
    (control_room / "ledger" / "manifest.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "freshness": "historical_unverified",
                "snapshot_file_count": 0,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (control_room / "ledger" / "snapshot.sha256").write_text("", encoding="utf-8")
    (control_room / "ledger" / "tasks.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "tasks": tasks}, sort_keys=False),
        encoding="utf-8",
    )
    (control_room / "ledger" / "blockers.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "blockers": blockers or []}, sort_keys=False),
        encoding="utf-8",
    )
    return control_room


def _task(
    task_id: str = "T-1",
    *,
    status: str = "pending",
    depends_on: list[str] | None = None,
) -> dict:
    return {
        "id": task_id,
        "title": "Check a task",
        "status": status,
        "pm_ref": "PROJECT_MAP.md::Control Room integration",
        "source": "docs/control-room/source.md",
        "depends_on": depends_on or [],
        "files": ["evidence.md"],
        "acceptance": ["Verify the claim"],
        "evidence": ["evidence.md"] if status == "done" else [],
        "blocked_by": [],
    }


def test_repository_control_room_ledgers_validate() -> None:
    assert validate() == []


def test_done_task_requires_completed_dependencies(tmp_path: Path) -> None:
    control_room = _write_minimal_ledgers(
        tmp_path,
        tasks=[_task("T-1", status="done", depends_on=["T-2"]), _task("T-2")],
    )

    errors = validate(tmp_path, control_room)

    assert any("unfinished dependency T-2" in error for error in errors)


def test_invalid_project_map_reference_is_reported(tmp_path: Path) -> None:
    task = _task()
    task["pm_ref"] = "PROJECT_MAP.md::missing item"
    control_room = _write_minimal_ledgers(tmp_path, tasks=[task])

    errors = validate(tmp_path, control_room)

    assert any("target text not found" in error for error in errors)


def test_dependency_cycle_is_reported(tmp_path: Path) -> None:
    control_room = _write_minimal_ledgers(
        tmp_path,
        tasks=[_task("T-1", depends_on=["T-2"]), _task("T-2", depends_on=["T-1"])],
    )

    errors = validate(tmp_path, control_room)

    assert any("dependency cycle" in error for error in errors)


def test_changed_imported_snapshot_is_detected(tmp_path: Path) -> None:
    control_room = _write_minimal_ledgers(tmp_path, tasks=[_task()])
    snapshot = control_room / "audits" / "audit.md"
    snapshot.parent.mkdir()
    snapshot.write_text("original snapshot\n", encoding="utf-8")
    manifest_path = control_room / "ledger" / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["snapshot_file_count"] = 1
    manifest_path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    relative = snapshot.relative_to(tmp_path).as_posix()
    digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    checksum_path = control_room / "ledger" / "snapshot.sha256"
    checksum_path.write_text(f"{digest}  {relative}\n", encoding="utf-8")

    assert validate(tmp_path, control_room) == []

    snapshot.write_text("edited snapshot\n", encoding="utf-8")
    errors = validate(tmp_path, control_room)

    assert any("snapshot changed" in error for error in errors)
