"""Tests for the sync flow of `sync_upstream.py`: merge upstream into a sync branch and strip excluded paths.

Every test starts from the real-life shape: the fork's `master` mirrors upstream, and `my-samples` is `master` plus
one commit that adds the list and deletes the PHP sample.
"""

import json
import os
import shutil
import unittest

from repos import LIST, TODAY, RepoTestCase

PATTERNS = "*.php\n/samples/php/\n"
OLD_PHP = "samples/php/old.php"


class ForkTestCase(RepoTestCase):
    def setUp(self) -> None:
        super().setUp()
        repos = self.repos
        repos.commit_upstream({OLD_PHP: "<?php echo 1;\n", "samples/keep.md": "one\n"}, "add samples")
        repos.git(repos.work, "push", "-q", str(repos.fork), "HEAD:refs/heads/master", "HEAD:refs/heads/my-samples")
        repos.git(repos.clone, "fetch", "-q", "--all")
        repos.git(repos.clone, "reset", "-q", "--hard", "origin/my-samples")
        repos.commit_clone({LIST: PATTERNS, OLD_PHP: None}, "remove php")
        repos.push_clone()
        self.branch = f"chore/sync-upstream-{TODAY}"

    def current_branch(self) -> str:
        return self.repos.git(self.repos.clone, "branch", "--show-current").strip()

    def assert_merged_upstream(self) -> None:
        upstream_tip = self.repos.rev(self.repos.upstream, "master")
        parents = self.repos.git(self.repos.clone, "log", "--format=%P", "--merges", "-1").split()
        self.assertIn(upstream_tip, parents)

    def assert_check_passes(self) -> None:
        result = self.repos.run("--check")
        self.assertEqual((result.code, result.out), (0, ""), result.err)


class SyncTest(ForkTestCase):
    def test_a_new_php_file_from_upstream_is_removed(self) -> None:
        self.repos.commit_upstream({"samples/new.php": "<?php\n", "samples/keep.md": "two\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(self.current_branch(), self.branch)
        self.assert_merged_upstream()
        self.assertNotIn("samples/new.php", self.repos.tracked())
        self.assertEqual((self.repos.clone / "samples/keep.md").read_text(), "two\n")
        self.assert_check_passes()

    def test_a_new_php_file_under_a_name_with_spaces_is_removed(self) -> None:
        name = "samples/tutorials 2/Get Started/test.php"
        self.repos.commit_upstream({name: "<?php\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertNotIn(name, self.repos.tracked())
        self.assert_check_passes()

    def test_an_upstream_edit_to_a_deleted_php_file_stays_deleted(self) -> None:
        self.repos.commit_upstream({OLD_PHP: "<?php echo 2;\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assert_merged_upstream()
        self.assertNotIn(OLD_PHP, self.repos.tracked())
        self.assert_check_passes()

    def test_an_unrelated_conflict_exits_1_with_the_merge_in_progress(self) -> None:
        self.repos.commit_clone({"samples/keep.md": "fork\n"})
        self.repos.push_clone()
        self.repos.commit_upstream({"samples/keep.md": "upstream\n", "samples/new.php": "<?php\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 1, result.err)
        self.assertIn("samples/keep.md", result.lines)
        self.repos.git(self.repos.clone, "rev-parse", "--verify", "--quiet", "MERGE_HEAD")

    def test_rerun_after_resolving_a_conflict_removes_matches_in_a_separate_commit(self) -> None:
        self.repos.commit_clone({"samples/keep.md": "fork\n"})
        self.repos.push_clone()
        self.repos.commit_upstream({"samples/keep.md": "upstream\n", "samples/new.php": "<?php\n"})
        self.assertEqual(self.repos.run("--dry-run").code, 1)
        self.repos.write(self.repos.clone, {"samples/keep.md": "resolved\n"})
        self.repos.git(self.repos.clone, "commit", "-q", "--no-edit")
        merge = self.repos.rev(self.repos.clone, "HEAD")

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(self.repos.rev(self.repos.clone, "HEAD~1"), merge)
        self.assertNotIn("samples/new.php", self.repos.tracked())
        self.assertIn("samples/new.php", self.repos.tracked(merge))
        self.assert_check_passes()

    def test_a_hand_changed_master_exits_2(self) -> None:
        repos = self.repos
        repos.git(repos.clone, "switch", "-q", "--detach", "origin/master")
        repos.git(repos.clone, "commit", "-q", "--allow-empty", "-m", "hand change")
        repos.git(repos.clone, "push", "-q", "origin", "HEAD:refs/heads/master")
        repos.git(repos.clone, "switch", "-q", "my-samples")
        repos.commit_upstream({"samples/keep.md": "two\n"})

        result = repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn("changed by hand", result.err)

    def test_an_uncommitted_change_exits_2(self) -> None:
        (self.repos.clone / "samples/keep.md").write_text("dirty\n")

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn("uncommitted changes", result.err)

    def test_an_origin_owned_by_microsoft_exits_2(self) -> None:
        self.repos.git(
            self.repos.clone, "config", "remote.origin.url", "git@github.com:microsoft/sql-server-samples.git"
        )

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn("microsoft", result.err)

    def test_a_push_url_owned_by_microsoft_exits_2(self) -> None:
        # The https form: the test clone maps the ssh one to a local path.
        microsoft = "https://github.com/microsoft/sql-server-samples.git"
        settings = {
            "remote.origin.pushurl": microsoft,
            f"url.{microsoft}.pushInsteadOf": "git@github.com:tester/sql-server-samples.git",
        }
        for key, value in settings.items():
            with self.subTest(key):
                self.repos.git(self.repos.clone, "config", key, value)

                result = self.repos.run("--dry-run")

                self.repos.git(self.repos.clone, "config", "--unset", key)
                self.assertEqual(result.code, 2, result.err)
                self.assertIn("microsoft", result.err)

    def test_without_git_exits_2_with_a_message(self) -> None:
        bindir = self.repos.root / "empty-bin"
        bindir.mkdir()

        result = self.repos.run("--check", env=dict(self.repos.env, PATH=str(bindir)))

        self.assertEqual(result.code, 2, result.err)
        self.assertIn("sync_upstream: ", result.err)
        self.assertNotIn("Traceback", result.err)

    def test_a_non_github_origin_exits_2(self) -> None:
        self.repos.git(self.repos.clone, "config", "remote.origin.url", str(self.repos.fork))

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn("not a GitHub repository", result.err)

    def test_up_to_date_exits_0(self) -> None:
        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertIn("already up to date", result.out)
        self.assertEqual(self.current_branch(), "my-samples")

    def test_run_from_a_subdirectory_works_as_from_the_root(self) -> None:
        self.repos.commit_upstream({"samples/new.php": "<?php\n"})

        result = self.repos.run("--dry-run", cwd=self.repos.clone / "samples")

        self.assertEqual(result.code, 0, result.err)
        self.assertNotIn("samples/new.php", self.repos.tracked())

    def test_a_missing_my_samples_on_origin_exits_2(self) -> None:
        self.repos.git(self.repos.fork, "branch", "-D", "my-samples")

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn("one-time setup", result.err)

    def test_an_existing_sync_branch_exits_2(self) -> None:
        self.repos.git(self.repos.clone, "branch", self.branch, "origin/my-samples")
        self.repos.commit_upstream({"samples/keep.md": "two\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2)
        self.assertIn(self.branch, result.err)

    def test_a_sync_branch_only_on_origin_exits_2(self) -> None:
        self.repos.push_clone(self.branch)
        self.repos.commit_upstream({"samples/keep.md": "two\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2, result.out)
        self.assertIn(self.branch, result.err)
        self.assertEqual(self.current_branch(), "my-samples")

    def test_without_gh_exits_2_before_any_push(self) -> None:
        bindir = self.repos.root / "bin"
        bindir.mkdir()
        git = shutil.which("git")
        assert git is not None
        os.symlink(git, bindir / "git")
        self.repos.commit_upstream({"samples/keep.md": "two\n"})
        fork_master = self.repos.rev(self.repos.fork, "master")

        result = self.repos.run(env=dict(self.repos.env, PATH=str(bindir)))

        self.assertEqual(result.code, 2)
        self.assertIn("gh", result.err)
        self.assertEqual(self.repos.rev(self.repos.fork, "master"), fork_master)

    def test_dry_run_prints_both_pushes_and_a_pr_against_the_fork(self) -> None:
        self.repos.commit_upstream({"samples/keep.md": "two\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertIn("git push origin refs/remotes/upstream/master:refs/heads/master", result.out)
        self.assertIn(f"git push -u origin {self.branch}", result.out)
        self.assertIn("gh pr create --repo tester/sql-server-samples --base my-samples", result.out)


class RealRunTest(ForkTestCase):
    """Runs without --dry-run against a fake gh, and the sequences a person meets across several runs."""

    def gh_calls(self, log) -> list[list[str]]:
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def assert_pr_opened(self, log) -> None:
        creates = [call for call in self.gh_calls(log) if call[:2] == ["pr", "create"]]
        self.assertEqual(len(creates), 1, self.gh_calls(log))
        flags = " ".join(creates[0])
        self.assertIn("--repo tester/sql-server-samples --base my-samples", flags)
        self.assertIn(f"--head {self.current_branch()}", flags)

    def test_a_real_run_mirrors_master_pushes_the_branch_and_opens_the_pr(self) -> None:
        env, log = self.repos.fake_gh()
        self.repos.commit_upstream({"samples/new.php": "<?php\n"})

        result = self.repos.run(env=env)

        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(self.repos.rev(self.repos.fork, "master"), self.repos.rev(self.repos.upstream, "master"))
        self.assertEqual(self.repos.rev(self.repos.fork, self.branch), self.repos.rev(self.repos.clone, "HEAD"))
        self.assert_pr_opened(log)

    def test_a_logged_out_gh_exits_2_before_any_push(self) -> None:
        env, _ = self.repos.fake_gh(logged_in=False)
        self.repos.commit_upstream({"samples/keep.md": "two\n"})
        fork_master = self.repos.rev(self.repos.fork, "master")

        result = self.repos.run(env=env)

        self.assertEqual(result.code, 2, result.out)
        self.assertIn("not logged in", result.err)
        self.assertEqual(self.repos.rev(self.repos.fork, "master"), fork_master)

    def test_a_finishing_rerun_names_the_merged_commit_not_the_newer_upstream_tip(self) -> None:
        self.repos.commit_upstream({"samples/keep.md": "two\n"})
        self.assertEqual(self.repos.run("--dry-run").code, 0)
        merged = self.repos.git(self.repos.upstream, "rev-parse", "--short", "master").strip()
        self.repos.commit_upstream({"samples/keep.md": "three\n"})

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertIn(f"`upstream/master` ({merged})", result.out)

    def test_a_real_run_after_a_dry_run_still_mirrors_master(self) -> None:
        env, log = self.repos.fake_gh()
        self.repos.commit_upstream({"samples/new.php": "<?php\n"})
        self.assertEqual(self.repos.run("--dry-run").code, 0)

        result = self.repos.run(env=env)

        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(self.repos.rev(self.repos.fork, "master"), self.repos.rev(self.repos.upstream, "master"))
        self.assert_pr_opened(log)

    def test_a_later_sync_from_an_old_merged_sync_branch_merges_the_new_upstream_commits(self) -> None:
        repos = self.repos
        repos.commit_upstream({"samples/keep.md": "two\n"})
        repos.git(repos.clone, "fetch", "-q", "--all")
        repos.git(repos.clone, "switch", "-q", "-c", "chore/sync-upstream-2000-01-01", "origin/my-samples")
        repos.git(repos.clone, "merge", "-q", "--no-ff", "-m", "old sync", "upstream/master")
        repos.push_clone("my-samples")
        repos.commit_upstream({"samples/new.php": "<?php\n", "samples/keep.md": "three\n"})

        result = repos.run("--dry-run")

        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(self.current_branch(), self.branch)
        self.assert_merged_upstream()
        self.assertEqual((repos.clone / "samples/keep.md").read_text(), "three\n")
        self.assertNotIn("samples/new.php", repos.tracked())

    def test_a_merge_git_refuses_leaves_no_sync_branch_behind(self) -> None:
        self.repos.commit_upstream({"samples/new.md": "upstream\n"})
        (self.repos.clone / "samples/new.md").write_text("local, untracked\n")

        refused = self.repos.run("--dry-run")
        (self.repos.clone / "samples/new.md").unlink()
        retried = self.repos.run("--dry-run")

        self.assertEqual(refused.code, 2, refused.err)
        self.assertEqual(retried.code, 0, retried.err)
        self.assert_merged_upstream()

    def test_a_rerun_after_an_aborted_merge_exits_2_naming_the_branch(self) -> None:
        self.repos.commit_clone({"samples/keep.md": "fork\n"})
        self.repos.push_clone()
        self.repos.commit_upstream({"samples/keep.md": "upstream\n"})
        self.assertEqual(self.repos.run("--dry-run").code, 1)
        self.repos.git(self.repos.clone, "merge", "--abort")

        result = self.repos.run("--dry-run")

        self.assertEqual(result.code, 2, result.out)
        self.assertIn(self.branch, result.err)
        self.assertNotIn("gh pr create", result.out)


if __name__ == "__main__":
    unittest.main()
