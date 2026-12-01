# How this fork works

This is a fork of [microsoft/sql-server-samples](https://github.com/microsoft/sql-server-samples) that keeps taking
Microsoft's changes but never carries the content listed in [`excluded-paths`](excluded-paths) (all PHP today).
Nothing here is ever pushed to Microsoft's repository.

## Branches

| Branch         | What it is                                      | What changes it                    |
| -------------- | ----------------------------------------------- | ---------------------------------- |
| `master`       | An exact copy of Microsoft's `master`           | The sync script, fast-forward only |
| `my-samples`   | This fork's own content, and its default branch | Merged pull requests only          |
| `chore/<slug>` | One change or one sync, PR'd into `my-samples`  | You, an agent, or the sync script  |

Never commit to `master`. `git diff master my-samples` then shows exactly what this fork changed, and nothing else.

## Syncing with Microsoft

Run, from anywhere in a clean clone:

    .fork/sync_upstream.py

It fetches both remotes, fast-forwards the fork's `master` to Microsoft's, merges that into a new branch
`chore/sync-upstream-<date>` made from `my-samples`, deletes everything `excluded-paths` matches, checks that nothing
matched is left, pushes the branch and opens a pull request into `my-samples` on this fork. Review that pull request,
then merge it **with a merge commit**.

Never squash or rebase a sync pull request. Both drop Microsoft's commits as a parent of the merge, so the next sync
merges the same commits again and repeats every conflict, and the script can never tell that `my-samples` is up to
date. Squash and rebase merging are turned off on the fork for this reason.

GitHub's "Sync fork" button is fine on `master`, which is a plain copy. Do not use it on `my-samples`: it merges
without the removal step, so new PHP would come in.

`--dry-run` does everything locally but pushes nothing and opens no pull request; it prints those commands instead.
`--check` only lists the tracked files on the current branch that `excluded-paths` matches.

## When the script stops

| Exit | Meaning                                      | What to do                                           |
| ---- | -------------------------------------------- | ---------------------------------------------------- |
| 0    | Synced, or already up to date                | Review and merge the pull request, if one was opened |
| 1    | A conflict needs a person, or a check failed | See below                                            |
| 2    | Bad state or input                           | Fix what the message names, then run it again        |

Exit 2 names one of: uncommitted changes, a `master` changed by hand, no `my-samples` on the fork, `gh` missing or
not logged in, today's sync branch already existing, or an `origin` that is not this fork.

A conflict on an excluded file is settled automatically by deleting it. Any other conflict stops the script with exit
1, the conflicted paths printed and the merge left in progress. Resolve those files, `git add` them, `git commit`,
then run `.fork/sync_upstream.py` again while still on the sync branch. It removes anything the merge brought in that
`excluded-paths` matches, in a separate commit, and opens the pull request.

## Removing more content

On a `chore/<slug>` branch, add a line to [`excluded-paths`](excluded-paths) in gitignore syntax (`/some/folder/`
for a folder from the repo root, `*.ext` for a file type anywhere). `.fork/sync_upstream.py --check` lists what it
matches; `git rm` those files, then open a pull request into `my-samples`. Every later sync keeps them out.

## Safety

- The clone's `upstream` remote has the push URL `DISABLED-read-only-upstream`, so a push to it fails.
- The script reads the fork from `remote.origin.url` and refuses to run if that names `microsoft`.
- On a fork, `gh pr create` opens the pull request against the parent repository unless told otherwise. The script
  always passes `--repo <this fork> --base my-samples`; do the same by hand.

## Tests

    python3 -m unittest discover -s .fork/tests

They build throwaway repositories under a temp dir and never touch the network or GitHub.
