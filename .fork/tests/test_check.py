"""Tests for `sync_upstream.py --check`: the excluded-paths query against the current branch."""

import unittest

from repos import LIST, RepoTestCase


class CheckTest(RepoTestCase):
    def test_no_match_exits_0_with_no_output(self) -> None:
        self.repos.commit_clone({LIST: "*.php\n", "samples/app.py": "print()\n"})

        result = self.repos.run("--check")

        self.assertEqual((result.code, result.out), (0, ""), result.err)

    def test_matches_exit_1_and_list_each_path_once(self) -> None:
        self.repos.commit_clone(
            {
                LIST: "*.php\n/samples/legacy/\n",
                "a.php": "<?php\n",
                "samples/legacy/b.php": "<?php\n",
                "samples/keep.txt": "keep\n",
            }
        )

        result = self.repos.run("--check")

        self.assertEqual(result.code, 1, result.err)
        self.assertEqual(result.lines, ["a.php", "samples/legacy/b.php"])

    def test_directory_pattern_lists_the_non_php_files_inside_it(self) -> None:
        self.repos.commit_clone(
            {
                LIST: "/samples/laravel/\n",
                "samples/laravel/README.md": "laravel\n",
                "samples/laravel/composer.json": "{}\n",
                "samples/other/README.md": "other\n",
            }
        )

        result = self.repos.run("--check")

        self.assertEqual(result.code, 1, result.err)
        self.assertEqual(result.lines, ["samples/laravel/README.md", "samples/laravel/composer.json"])

    def test_a_name_with_spaces_is_listed_whole(self) -> None:
        name = "samples/php/1.0 PHP Getting Started/test.php"
        self.repos.commit_clone({LIST: "*.php\n", name: "<?php\n"})

        result = self.repos.run("--check")

        self.assertEqual(result.code, 1, result.err)
        self.assertEqual(result.lines, [name])

    def test_run_from_a_subdirectory_lists_paths_from_the_repo_root(self) -> None:
        self.repos.commit_clone({LIST: "*.php\n", "a.php": "<?php\n", "samples/b.php": "<?php\n"})

        result = self.repos.run("--check", cwd=self.repos.clone / "samples")

        self.assertEqual(result.code, 1, result.err)
        self.assertEqual(result.lines, ["a.php", "samples/b.php"])

    def test_a_missing_list_file_exits_2(self) -> None:
        result = self.repos.run("--check")

        self.assertEqual(result.code, 2)
        self.assertIn(LIST, result.err)

    def test_outside_a_git_repo_exits_2(self) -> None:
        result = self.repos.run("--check", cwd=self.repos.root)

        self.assertEqual(result.code, 2)
        self.assertIn("not inside a git repository", result.err)


if __name__ == "__main__":
    unittest.main()
