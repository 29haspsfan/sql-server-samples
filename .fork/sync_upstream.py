#!/usr/bin/env python3
"""Keep this fork's `my-samples` branch free of excluded paths while it takes upstream's changes.

`.fork/excluded-paths` lists, in gitignore syntax, what the fork removes. See `.fork/README.md` for the branch
model and how to sync.

Exit codes: 0 success or nothing to do, 1 a check failed or a conflict needs a person, 2 bad state or input.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

LIST = ".fork/excluded-paths"


class BadState(Exception):
    """The repository or its input is not in a state the script can work from (exit 2)."""


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise BadState(f"git {' '.join(args)} failed:\n{proc.stderr.strip()}")
    return proc


def repo_root() -> Path:
    proc = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise BadState("not inside a git repository")
    return Path(proc.stdout.strip())


def excluded(root: Path) -> list[str]:
    """Every tracked path the excluded-paths list matches, in index order."""
    if not (root / LIST).is_file():
        raise BadState(f"{LIST} not found in {root}")
    out = git(root, "ls-files", "-z", "--cached", "--ignored", f"--exclude-from={root / LIST}").stdout
    return [path for path in out.split("\0") if path]


def check(root: Path) -> int:
    paths = excluded(root)
    for path in paths:
        print(path)
    if paths:
        print(f"{len(paths)} excluded file(s) are tracked", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--check",
        action="store_true",
        help="list the tracked files the excluded-paths list matches on the current branch; exit 1 if any",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="make no push and open no pull request; print those commands instead",
    )
    args = parser.parse_args(argv)
    try:
        root = repo_root()
        if args.check:
            return check(root)
        raise BadState("sync is not implemented yet")
    except BadState as error:
        print(f"sync_upstream: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
