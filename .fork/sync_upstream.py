#!/usr/bin/env python3
"""Keep this fork's `my-samples` branch free of excluded paths while it takes upstream's changes.

`.fork/excluded-paths` lists, in gitignore syntax, what the fork removes. See `.fork/README.md` for the branch
model and how to sync.

Exit codes: 0 success or nothing to do, 1 a check failed or a conflict needs a person, 2 bad state or input.
"""

from __future__ import annotations

import argparse
import re
import shlex
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

LIST = ".fork/excluded-paths"
BASE = "my-samples"
SYNC_PREFIX = "chore/sync-upstream-"
GITHUB = re.compile(r"(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)([^/]+)/([^/]+?)(?:\.git)?/?")


class BadState(Exception):
    """The repository or its input is not in a state the script can work from (exit 2)."""


def git(root: Path, *args: str, check: bool = True, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", *args], check=False, cwd=root, capture_output=True, text=True, input=stdin)
    if check and proc.returncode != 0:
        raise BadState(f"git {' '.join(args)} failed:\n{proc.stderr.strip()}")
    return proc


def ref_exists(root: Path, ref: str) -> bool:
    return git(root, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0


def fork_repo(root: Path) -> str:
    """The fork as owner/name, from the raw origin URL: `git remote get-url` would apply insteadOf rewrites."""
    url = git(root, "config", "--get", "remote.origin.url", check=False).stdout.strip()
    match = GITHUB.fullmatch(url)
    if not match:
        raise BadState(f"origin is not a GitHub repository: {url or '(no remote.origin.url)'}")
    owner, name = match.groups()
    # A push follows pushurl and pushInsteadOf, which the raw URL does not show, so check where it would really go.
    for target in [url, *git(root, "remote", "get-url", "--push", "--all", "origin").stdout.splitlines()]:
        found = GITHUB.fullmatch(target)
        if found and found[1].lower() == "microsoft":
            raise BadState(f"origin points at {target}; this script only writes to your own fork")
    return f"{owner}/{name}"


def ensure_clean(root: Path) -> None:
    if git(root, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise BadState("the working tree has uncommitted changes; commit or discard them first")


def ensure_gh(root: Path) -> None:
    if shutil.which("gh") is None:
        raise BadState("gh (the GitHub CLI) is not on PATH; it opens the pull request")
    # Only github.com's active account matters: a broken login on another host must not block a sync.
    status = ["gh", "auth", "status", "--hostname", "github.com", "--active"]
    if subprocess.run(status, check=False, cwd=root, capture_output=True).returncode != 0:
        raise BadState("gh is not logged in to github.com; run gh auth login")


def repo_root() -> Path:
    proc = subprocess.run(["git", "rev-parse", "--show-toplevel"], check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise BadState("not inside a git repository")
    return Path(proc.stdout.strip())


def excluded(root: Path) -> list[str]:
    """Every tracked path the excluded-paths list matches, in index order."""
    if not (root / LIST).is_file():
        raise BadState(f"{LIST} not found in {root}")
    out = git(root, "ls-files", "-z", "--cached", "--ignored", f"--exclude-from={root / LIST}").stdout
    # A conflicted path has one index entry per stage, so ls-files can name it more than once.
    return list(dict.fromkeys(path for path in out.split("\0") if path))


def check(root: Path) -> int:
    paths = excluded(root)
    for path in paths:
        print(path)
    if paths:
        print(f"{len(paths)} excluded file(s) are tracked", file=sys.stderr)
        return 1
    return 0


def is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    proc = git(root, "merge-base", "--is-ancestor", ancestor, descendant, check=False)
    if proc.returncode > 1:
        raise BadState(f"cannot compare {ancestor} with {descendant}:\n{proc.stderr.strip()}")
    return proc.returncode == 0


def run_or_print(root: Path, dry_run: bool, *command: str) -> None:
    """Run a command that writes to GitHub, or with --dry-run only print it."""
    if dry_run:
        print(f"would run: {shlex.join(command)}")
        return
    proc = subprocess.run(command, check=False, cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        raise BadState(f"{shlex.join(command)} failed:\n{proc.stderr.strip()}")
    print(proc.stdout.strip() or f"ran: {shlex.join(command)}")


def unmerged(root: Path) -> list[str]:
    out = git(root, "diff", "--name-only", "-z", "--diff-filter=U").stdout
    return list(dict.fromkeys(path for path in out.split("\0") if path))


def remove(root: Path, paths: list[str]) -> None:
    """git rm each path literally; NUL-separated stdin copes with spaces and with thousands of paths.

    --force: a file the merge just added is staged, and git rm refuses staged files without it. The tree was
    clean before the merge, so the only staged content is upstream's.
    """
    if paths:
        git(
            root,
            "--literal-pathspecs",
            "rm",
            "--quiet",
            "--force",
            "--pathspec-from-file=-",
            "--pathspec-file-nul",
            stdin="\0".join(paths),
        )


def commit_removal(root: Path, header: str, merging: bool) -> None:
    """Step 8: git rm what the list matches and commit. A merge is always committed, even with nothing removed."""
    paths = excluded(root)
    remove(root, paths)
    if paths or merging:
        note = f"Removed {len(paths)} file(s) that {LIST} matches." if paths else f"No file matched {LIST}."
        git(root, "commit", "--quiet", "-m", header, "-m", note)


def mirror_master(root: Path, dry_run: bool) -> None:
    """Step 4: fast-forward the fork's master to upstream's, refusing if master was changed by hand."""
    if not is_ancestor(root, "refs/remotes/origin/master", "refs/remotes/upstream/master"):
        raise BadState(
            "origin/master has commits upstream/master lacks: master was changed by hand. "
            "master must stay an exact copy of upstream; move those commits to a branch first"
        )
    run_or_print(root, dry_run, "git", "push", "origin", "refs/remotes/upstream/master:refs/heads/master")


def merge_into_sync_branch(root: Path) -> tuple[str, list[str]]:
    """Steps 6 and 7: merge upstream into today's sync branch and settle conflicts on excluded paths.

    Returns the branch and the conflicts a person must resolve.
    """
    branch = SYNC_PREFIX + date.today().isoformat()
    if ref_exists(root, f"refs/heads/{branch}") or ref_exists(root, f"refs/remotes/origin/{branch}"):
        raise BadState(f"branch {branch} already exists; finish it by running this script on it, or delete it")
    git(root, "switch", "--quiet", "--no-track", "--create", branch, f"refs/remotes/origin/{BASE}")
    merge = git(root, "merge", "--no-ff", "--no-commit", "refs/remotes/upstream/master", check=False)
    conflicts = unmerged(root)
    if merge.returncode != 0 and not conflicts:
        # git refused to start the merge (an untracked file in the way, say): leave no sync branch behind, so
        # the run can simply be repeated once the cause is fixed.
        git(root, "checkout", "--quiet", "-")
        git(root, "branch", "--quiet", "-D", branch)
        raise BadState(f"git merge failed:\n{(merge.stderr or merge.stdout).strip()}")
    matched = set(excluded(root))
    remove(root, [path for path in conflicts if path in matched])
    return branch, [path for path in conflicts if path not in matched]


def holds_unsynced_merge(root: Path, branch: str) -> bool:
    """True on a sync branch whose committed merge brought in upstream commits that my-samples does not have yet.

    A stale sync branch (already merged, or with its merge aborted) is not one: the run starts a fresh sync.
    """
    if not branch.startswith(SYNC_PREFIX) or ref_exists(root, "MERGE_HEAD"):
        return False
    merged = git(root, "merge-base", "HEAD", "refs/remotes/upstream/master").stdout.strip()
    return not is_ancestor(root, merged, f"refs/remotes/origin/{BASE}")


def open_pull_request(root: Path, dry_run: bool, fork: str, branch: str) -> None:
    """Step 10: push the sync branch and open its pull request on the fork, never on upstream."""
    # Not upstream's tip: on a finishing rerun upstream may have moved on since the merge.
    merge_base = git(root, "merge-base", "HEAD", "refs/remotes/upstream/master").stdout.strip()
    merged = git(root, "rev-parse", "--short", merge_base).stdout.strip()
    body = (
        f"Merges `upstream/master` ({merged}) into `{BASE}` and removes what `{LIST}` matches.\n\n"
        "Merge this with a merge commit. A squash or rebase drops upstream as a parent, so the next sync would "
        "merge the same commits again and repeat every conflict."
    )
    run_or_print(root, dry_run, "git", "push", "-u", "origin", branch)
    run_or_print(
        root,
        dry_run,
        *("gh", "pr", "create", "--repo", fork, "--base", BASE, "--head", branch),
        *("--title", f"chore: merge upstream master into {BASE}", "--body", body),
    )


def sync(root: Path, dry_run: bool) -> int:
    fork = fork_repo(root)
    ensure_clean(root)
    git(root, "fetch", "--quiet", "upstream")
    git(root, "fetch", "--quiet", "--prune", "origin")
    if not ref_exists(root, f"refs/remotes/origin/{BASE}"):
        raise BadState(f"origin/{BASE} does not exist; do the one-time setup in .fork/README.md first")
    if not dry_run:
        ensure_gh(root)

    mirror_master(root, dry_run)
    branch = git(root, "branch", "--show-current").stdout.strip()
    if holds_unsynced_merge(root, branch):
        # A sync merge already on this branch (a person resolved a conflict, or a dry run made it): finish it.
        commit_removal(root, "chore: remove excluded files after the upstream merge", merging=False)
    else:
        if is_ancestor(root, "refs/remotes/upstream/master", f"refs/remotes/origin/{BASE}"):
            print(f"{BASE} is already up to date with upstream/master")
            return 0
        branch, conflicts = merge_into_sync_branch(root)
        if conflicts:
            for path in conflicts:
                print(path)
            print(
                f"sync_upstream: resolve the conflicts listed above, commit, then run this script again on {branch}",
                file=sys.stderr,
            )
            return 1
        commit_removal(root, f"chore: merge upstream master into {BASE}", merging=True)

    leftover = excluded(root)
    if leftover:
        for path in leftover:
            print(path)
        print(f"sync_upstream: {len(leftover)} excluded file(s) are still tracked on {branch}", file=sys.stderr)
        return 1

    open_pull_request(root, dry_run, fork, branch)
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
        return sync(root, dry_run=args.dry_run)
    except BadState as error:
        print(f"sync_upstream: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - uncaught, it would exit 1: a failed check or a conflict
        print(f"sync_upstream: unexpected {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
