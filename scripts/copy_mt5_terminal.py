"""Copy the pristine MT5 terminal template into a dedicated per-account copy.

WHAT THIS IS
    The operator tool for the terminal-copy step of per-account enrolment:
    one dedicated MT5 terminal copy per trading account. The December
    accounts (1556265, 1848210) each run on their own copy
    (``mt5-dec1556265/``, ``mt5-dec1848210/``), and both copies are
    byte-identical to the pristine template ``mt5-portable/`` -- a plain
    recursive copy, nothing per-account inside the folder. The login,
    server and password live in the vault and the competitions.json
    entry, never in the copy: the engine attaches to the copy by path
    (``MT5_TERMINAL_PATH`` -> ``mt5.initialize(path=...)``) and the
    terminal keeps its live state under %APPDATA%, outside the copy.

    This script performs exactly that copy, in the shape the December
    copies were made by hand: a full recursive copy of the template
    (binaries, Bases, Config, MQL5, Profiles, Sounds), timestamps
    preserved, into ``mt5-<label><login>/`` under the repo root,
    verified file-by-file afterwards. The copy goes through a temp
    sibling directory, so a failed copy never leaves a half-built
    target behind.

WHAT IT NEVER DOES
    It never touches a live account: the target must not exist, and
    the script refuses rather than overwrite. It never copies FROM a
    live terminal -- the backend terminal (``mt5-dev``) carries live
    state, and an existing account copy is a sibling, not a template;
    the only accepted source shape is the pristine template
    (``mt5-portable`` by default). It never enrols a password, never
    edits competitions.json, never grants live consent, and never
    starts a terminal, a worker, or an engine. After the copy it
    prints the exact next operator steps (register with
    ``--terminal-path``); the operator runs those separately.

USAGE
    # Dry-run (default): report exactly what would be copied and where.
    python scripts/copy_mt5_terminal.py --login 1556265 --label dec

    # Apply: create mt5-dec1556265/ from mt5-portable/, then verify.
    python scripts/copy_mt5_terminal.py --apply --login 1556265 --label dec

    # A different cycle label and an explicit template:
    python scripts/copy_mt5_terminal.py --apply --login 1234567 --label 247
    python scripts/copy_mt5_terminal.py --apply --login 1234567 --label dec --source mt5-portable
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

TEMPLATE_FOLDER = "mt5-portable"
TERMINAL_EXE = "terminal64.exe"
# The template's identity file: a terminal copy must carry it.
TERMINAL_CONFIG = Path("Config") / "terminal.ini"
LIVE_BACKEND_FOLDER = "mt5-dev"
# An existing account's copy: mt5-<label><login>, the login being the
# trailing run of 5+ digits. The pristine template (mt5-portable) has
# no trailing digits and never matches.
_ACCOUNT_COPY_RE = re.compile(r"^mt5-[a-z]+\d{5,}$")
_LABEL_RE = re.compile(r"^[a-z0-9]+$")


class CopyRefusal(Exception):
    """A guard refusal: the copy must not run as requested."""


def target_folder_name(label: str, login: str) -> str:
    """The copy folder name for one account: mt5-<label><login>.

    The label is the short cycle label (``dec``, ``247``, ``wed``);
    the login is the MT5 login, digits only. The label is normalised
    to lowercase so the folder name keeps the one convention.
    """
    label = (label or "").strip().lower()
    login = (login or "").strip()
    if not _LABEL_RE.match(label):
        raise CopyRefusal(
            f"bad label {label!r}: a label is lowercase letters/digits "
            "only, e.g. 'dec'"
        )
    if not login.isdigit() or len(login) < 4:
        raise CopyRefusal(
            f"bad login {login!r}: an MT5 login is digits only"
        )
    return f"mt5-{label}{login}"


def validate_source(source: Path) -> list[str]:
    """Guard errors for a copy source; empty means the source is usable."""
    if not source.exists():
        return [f"source does not exist: {source}"]
    if not source.is_dir():
        return [f"source is not a directory: {source}"]
    errors = []
    if source.name == LIVE_BACKEND_FOLDER:
        errors.append(
            "source is the live backend terminal (mt5-dev): it carries "
            "live state -- copy the pristine template (mt5-portable) "
            "instead"
        )
    if _ACCOUNT_COPY_RE.match(source.name):
        errors.append(
            f"source {source.name!r} looks like an existing account's "
            "terminal copy -- copy the pristine template (mt5-portable) "
            "instead, never a sibling account"
        )
    if not (source / TERMINAL_EXE).is_file():
        errors.append(f"source has no {TERMINAL_EXE}: {source}")
    if not (source / TERMINAL_CONFIG).is_file():
        errors.append(f"source has no {TERMINAL_CONFIG}: {source}")
    return errors


def plan_copy(source: Path) -> tuple[list[tuple[Path, int]], int]:
    """The file plan: (relative path, size) for every file under source."""
    files: list[tuple[Path, int]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            size = path.stat().st_size
            files.append((path.relative_to(source), size))
            total += size
    return files, total


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_copy(source: Path, target: Path) -> list[str]:
    """Mismatches between source and target; empty means identical."""
    source_files: dict[Path, Path] = {}
    for dirpath, _dirnames, filenames in os.walk(source):
        for name in filenames:
            path = Path(dirpath) / name
            source_files[path.relative_to(source)] = path
    target_files: dict[Path, Path] = {}
    for dirpath, _dirnames, filenames in os.walk(target):
        for name in filenames:
            path = Path(dirpath) / name
            target_files[path.relative_to(target)] = path
    mismatches = []
    for rel in sorted(set(source_files) - set(target_files)):
        mismatches.append(f"missing in target: {rel}")
    for rel in sorted(set(target_files) - set(source_files)):
        mismatches.append(f"unexpected in target: {rel}")
    for rel in sorted(set(source_files) & set(target_files)):
        if _sha256(source_files[rel]) != _sha256(target_files[rel]):
            mismatches.append(f"content differs: {rel}")
    return mismatches


def check_free_space(parent: Path, needed_bytes: int) -> list[str]:
    """Guard errors when the destination volume cannot hold the copy."""
    free = shutil.disk_usage(parent).free
    if free < needed_bytes:
        return [
            f"not enough free space in {parent}: need "
            f"{needed_bytes} bytes, have {free}"
        ]
    return []


def execute_copy(source: Path, target: Path) -> int:
    """Copy source to target via a temp sibling, then verify.

    The temp sibling means a failed copy never leaves a half-built
    target behind: on any failure the temp directory is removed and
    the target never exists. Returns the number of files copied.
    """
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    if tmp.exists():
        raise CopyRefusal(f"stale temp copy in the way: {tmp}")
    try:
        shutil.copytree(source, tmp, copy_function=shutil.copy2)
    except (OSError, shutil.Error) as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise CopyRefusal(f"copy failed, nothing created: {exc}") from exc
    mismatches = verify_copy(source, tmp)
    if mismatches:
        shutil.rmtree(tmp, ignore_errors=True)
        raise CopyRefusal(
            "verification failed, nothing created: "
            + "; ".join(mismatches[:5])
        )
    os.replace(tmp, target)
    files, _total = plan_copy(target)
    return len(files)


def _print_next_steps(login: str, target: Path) -> None:
    terminal_path = target / TERMINAL_EXE
    print("NEXT STEPS (operator -- this script does none of these):")
    print("1. Register the account with its dedicated terminal "
          "(this enrols the password from stdin and writes the "
          "competitions.json entry):")
    print("     python scripts/register_competition.py --apply "
          f"--program <program> --login {login} "
          "--competition-type <type> "
          f"--terminal-path \"{terminal_path}\"")
    print("   (add --server / --effective-from / --policy-version as the "
          "competition needs; see scripts/register_competition.py --help)")
    print("2. The Host picks the entry up on its next cycle and "
          "supervises the worker on this terminal. Live consent and "
          "the Algo Trading toggle stay manual, per account.")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Copy the pristine MT5 terminal template into a "
                    "dedicated per-account copy (dry-run by default).")
    parser.add_argument("--login", required=True,
                        help="the MT5 login, digits only, e.g. 1556265")
    parser.add_argument("--label", required=True,
                        help="the short cycle label, lowercase "
                             "letters/digits only, e.g. 'dec'")
    parser.add_argument("--source", default=None,
                        help="the template terminal folder (default: "
                             "mt5-portable under the repo root)")
    parser.add_argument("--repo-root", default=None,
                        help="the repo root (default: derived from "
                             "this file)")
    parser.add_argument("--apply", action="store_true",
                        help="write; without it, dry-run only")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point: plan, guard, then dry-run or copy. Returns 0/1."""
    args = _parse_args(argv)
    if args.repo_root:
        repo_root = Path(args.repo_root).resolve()
    else:
        repo_root = Path(__file__).resolve().parents[1]
    try:
        folder = target_folder_name(args.label, args.login)
    except CopyRefusal as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    source = (Path(args.source).resolve() if args.source
              else repo_root / TEMPLATE_FOLDER)
    target = repo_root / folder
    errors = validate_source(source)
    if not repo_root.is_dir():
        errors.append(f"repo root is not a directory: {repo_root}")
    if target.exists():
        errors.append(
            f"target already exists, refusing to overwrite: {target}"
        )
    if source.resolve() in target.resolve().parents or (
            source.resolve() == target.resolve()):
        errors.append(
            f"target {target} lies inside the source {source}: refusing"
        )
    if errors:
        for error in errors:
            print(f"REFUSED: {error}", file=sys.stderr)
        return 1
    files, total = plan_copy(source)
    print(f"source: {source}")
    print(f"target: {target}")
    print(f"files: {len(files)} ({total / 1e6:.1f} MB)")
    if not args.apply:
        print("DRY RUN -- nothing written. "
              "Re-run with --apply to create the copy.")
        _print_next_steps(args.login, target)
        return 0
    space_errors = check_free_space(repo_root, total)
    if space_errors:
        for error in space_errors:
            print(f"REFUSED: {error}", file=sys.stderr)
        return 1
    try:
        count = execute_copy(source, target)
    except CopyRefusal as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"created: {target} ({count} files, {total / 1e6:.1f} MB, "
          "verified identical to source)")
    _print_next_steps(args.login, target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
