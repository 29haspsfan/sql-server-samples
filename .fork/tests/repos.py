"""Throwaway upstream, fork and clone repositories for the sync_upstream tests.

Every repository lives under one temp dir. Git reads no global or system config, so the developer's own
settings (hooks, signing, default branch) cannot change a result. The clone's remotes carry GitHub-style URLs,
mapped to the local bare repositories with `url.<path>.insteadOf`, so the script sees what it sees in real use.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "sync_upstream.py"
FORK_URL = "git@github.com:tester/sql-server-samples.git"
UPSTREAM_URL = "git@github.com:microsoft/sql-server-samples.git"
LIST = ".fork/excluded-paths"
TODAY = "2001-02-03"
# Runs the script with its date pinned, so a test that crosses midnight still knows the sync branch's name.
PINNED_RUN = f"""
import datetime, runpy, sys
class PinnedDate(datetime.date):
    @classmethod
    def today(cls):
        return cls.fromisoformat({TODAY!r})
datetime.date = PinnedDate
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def lines(self) -> list[str]:
        return self.out.splitlines()


class Repos:
    """A bare upstream, a bare fork with `master` and `my-samples`, and a clone of the fork on `my-samples`."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="sync-upstream-test-")
        self.root = Path(self._tmp.name)
        config = self.root / "gitconfig"
        config.write_text("")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_GLOBAL=str(config),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.upstream = self.root / "upstream.git"
        self.fork = self.root / "fork.git"
        self.work = self.root / "upstream-work"
        self.clone = self.root / "clone"

        self.git(self.root, "init", "-q", "--bare", "-b", "master", str(self.upstream))
        self.git(self.root, "init", "-q", "-b", "master", str(self.work))
        self.git(self.work, "remote", "add", "origin", str(self.upstream))
        self.commit_upstream({"README.md": "samples\n"}, "initial")
        self.git(self.root, "clone", "-q", "--bare", str(self.upstream), str(self.fork))
        self.git(self.fork, "branch", "my-samples", "master")
        self.git(self.root, "clone", "-q", "-b", "my-samples", str(self.fork), str(self.clone))
        self.git(self.clone, "remote", "set-url", "origin", FORK_URL)
        self.git(self.clone, "config", f"url.{self.fork}.insteadOf", FORK_URL)
        self.git(self.clone, "remote", "add", "upstream", UPSTREAM_URL)
        self.git(self.clone, "config", f"url.{self.upstream}.insteadOf", UPSTREAM_URL)
        self.git(self.clone, "config", "remote.upstream.pushurl", "DISABLED-read-only-upstream")
        self.git(self.clone, "fetch", "-q", "--all")

    def cleanup(self) -> None:
        self._tmp.cleanup()

    def git(self, cwd: Path, *args: str, check: bool = True) -> str:
        proc = subprocess.run(["git", *args], check=False, cwd=cwd, env=self.env, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed in {cwd}:\n{proc.stdout}{proc.stderr}")
        return proc.stdout

    def write(self, repo: Path, files: dict[str, str | None]) -> None:
        """Write and stage each file; a None content removes the file."""
        for name, content in files.items():
            if content is None:
                self.git(repo, "rm", "-q", "--", name)
                continue
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            self.git(repo, "add", "--", name)

    def commit_upstream(self, files: dict[str, str | None], message: str = "upstream change") -> None:
        self.write(self.work, files)
        self.git(self.work, "commit", "-q", "-m", message)
        self.git(self.work, "push", "-q", "origin", "HEAD:master")

    def commit_clone(self, files: dict[str, str | None], message: str = "fork change") -> None:
        self.write(self.clone, files)
        self.git(self.clone, "commit", "-q", "-m", message)

    def push_clone(self, branch: str = "my-samples") -> None:
        self.git(self.clone, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")

    def rev(self, repo: Path, ref: str) -> str:
        return self.git(repo, "rev-parse", ref).strip()

    def tracked(self, ref: str = "HEAD") -> list[str]:
        return self.git(self.clone, "ls-tree", "-r", "--name-only", ref).splitlines()

    def fake_gh(self, logged_in: bool = True) -> tuple[dict[str, str], Path]:
        """An env whose `gh` logs each call to a file and succeeds, except `auth status` without
        `--hostname github.com`, which fails as it does when some other host's login is broken. With
        `logged_in=False` every `auth status` fails."""
        bindir = self.root / "fake-bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "gh-calls.log"
        gh = bindir / "gh"
        gh.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"open({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "args = sys.argv[1:]\n"
            f"if args[:2] == ['auth', 'status'] and ('github.com' not in args or not {logged_in}):\n"
            "    sys.exit(1)\n"
        )
        gh.chmod(0o755)
        return dict(self.env, PATH=f"{bindir}{os.pathsep}{self.env['PATH']}"), log

    def run(self, *args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> Result:
        proc = subprocess.run(
            [sys.executable, "-c", PINNED_RUN, str(SCRIPT), *args],
            check=False,
            cwd=cwd or self.clone,
            env=env or self.env,
            capture_output=True,
            text=True,
        )
        return Result(proc.returncode, proc.stdout, proc.stderr)


class RepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repos = Repos()
        self.addCleanup(self.repos.cleanup)
