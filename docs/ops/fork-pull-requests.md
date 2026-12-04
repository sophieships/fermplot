# Landing a pull request from a fork

The merge train lands only branches in this repository. repo-gates' train refuses a
pull request whose head repository is not this one ("its branch is in another
repository"), and the pull request waits in the queue without boarding. A maintainer
therefore carries the fork's commits, unchanged, on a branch here and lands that branch
through the train.

Do not merge a fork pull request by hand: `main` would run its lanes after the merge,
not before. The train does not take fork pull requests directly because its batch run
has the workflow's write token and secrets, and a `queue` label does not show that
anyone read the code.

## What keeps fork code away from tokens and runners

- Every job that a fork's `pull_request` event can start runs on GitHub-hosted runners.
  In `ci.yml`, the `runs-on` anchor of `Detect changed areas` (`&ci-runner`) selects
  `ubuntu-24.04` for a fork, and the Backend and Browser journey jobs read that job's
  `hosted` output. The other `pull_request` workflows use the same test on
  `github.event.pull_request.head.repo.full_name`. A new workflow with a `pull_request`
  trigger copies it.
- GitHub gives a fork's run a read-only token and no secrets. `Detect changed areas`
  skips its "Cancel this pull request's runs for older heads" step for a fork, and
  `Public text` runs the patterns without `REPO_GATES_PRIVATE_TERMS`.
- A label starts the `Merge train` workflow through `pull_request`, and its job skips a
  pull request whose head is in another repository, so a `queue` label on a fork pull
  request runs no train. The train runs only on this repository's events, with the
  workflow from `main` or from a branch here.
- Each workflow run from an outside contributor waits for a maintainer's approval.

## What changes when the commits move

On a branch here, the commits are same-repository code. The repository has no
self-hosted runner and sets `CI_HOSTED=true`, so the carrier's CI and the train's batch
run on GitHub-hosted runners, with the workflow's token and secrets:

- `Detect changed areas` has `actions: write` and runs `scripts/ci_changed.py` and
  `scripts/test_changed.py` from the checkout;
- `CI success` has `issues: write`;
- `Public text` gets `REPO_GATES_PRIVATE_TERMS`.

The review before the push is the boundary. Push nothing that you have not read.
Registering a self-hosted runner to this repository, or deleting `CI_HOSTED`, would put
carried code on that runner too; both are Sophie's decision.

## Checks before the push

Run from a checkout of an up-to-date `main`. `<n>` is the fork pull request, `<sha>` its
head commit, `<login>` the contributor's GitHub login and `<version>` the `version` in
`.repo-gates.toml`.

1. Read the pull request:

   ```bash
   gh pr view <n> --json number,title,author,isCrossRepository,headRefName,headRefOid,commits
   ```

   `isCrossRepository` is `true`. `headRefOid` is `<sha>`.
2. Fetch the head without checking it out:

   ```bash
   git fetch origin main
   ```

   ```bash
   git fetch origin pull/<n>/head
   ```

   ```bash
   git rev-parse FETCH_HEAD
   ```

   The output equals `<sha>`. If it differs, the contributor pushed again: start over.
3. Confirm that `CI success` passed on `<sha>`:

   ```bash
   gh api "repos/{owner}/{repo}/commits/<sha>/check-runs?check_name=CI%20success" --jq '.check_runs[] | [.conclusion, .html_url] | @tsv'
   ```

   The newest run is `success`. A skipped run is not a pass.
4. List the commits and their authors:

   ```bash
   git log --format='%H %an %s' origin/main..<sha>
   ```

   Each subject is a conventional commit (`type(scope): subject`). If one is not, ask the
   contributor to reword it in the fork. Do not rewrite it yourself: a rewrite changes
   every hash, and the fork's run no longer covers the commits you push.
5. Read the whole diff:

   ```bash
   git diff origin/main...<sha>
   ```

6. List the changed files that run in CI and read each change line by line:

   ```bash
   git diff --name-only origin/main...<sha> -- .github Makefile make scripts .githooks docker docker-compose.base.yml docker-compose.dev.yml backend/pyproject.toml backend/uv.lock frontend/package.json frontend/bun.lock '*conftest.py' '*.config.ts' '*.config.js' '*.config.cjs'
   ```

   Stop if the pull request changes a workflow, the Makefile, `make/`, `.githooks/` or a
   lane script and you cannot say what each changed line does on the runner. A test file
   also runs code: read every new or changed test.
7. Check the commits against the private terms. The fork's `Public text` run checked the
   patterns only:

   ```bash
   uvx --from "git+https://github.com/sophieships/repo-gates@<version>" repo-gates public-text --require-terms --range origin/main..<sha>
   ```

   A finding goes back to the contributor, who fixes it in the fork.
8. If the fork's size gate reported more than 1,200 new production lines, the pull
   request needs `size-ok`, which only Sophie applies, or a split.

## Push and open the carrier pull request

1. Push the head commit, unchanged, to a new branch. Never use a `train/` name, and do
   not merge `main` into the branch: the train merges it.

   ```bash
   git push origin <sha>:refs/heads/contrib/<n>
   ```

2. Write the body to `body.md`, check it, then open the pull request. Drop the `Closes`
   line when the fork pull request closes no issue.

   ```markdown
   Carries #<n> by @<login>. The commits are unchanged.

   Closes #<issue>
   ```

   ```bash
   uvx --from "git+https://github.com/sophieships/repo-gates@<version>" repo-gates public-text --file body.md
   ```

   ```bash
   gh pr create --base main --head contrib/<n> --title "<title of #n>" --body-file body.md
   ```

3. When `CI success` passes on the carrier `<m>`, queue it:

   ```bash
   gh pr edit <m> --add-label queue
   ```

4. Close the fork pull request:

   ```bash
   gh pr close <n> --comment "Thank you. Your commits are in #<m> without changes, and you stay their author. They land on main through the merge train."
   ```

## After the carry

- The contributor pushes again before the carrier lands: remove `queue` from the
  carrier, repeat the checks on the new head, push it to the same branch with
  `git push --force origin <new-sha>:refs/heads/contrib/<n>`, then add `queue` again.
- A fix of your own goes on top as a new commit with you as its author. Never amend a
  contributor's commit.
- The train removes `queue` and comments when the carrier fails or conflicts with
  `main`. A conflict goes back to the contributor as a new fork pull request on the
  current `main`, or you resolve it in a merge commit of your own on the carrier branch.
