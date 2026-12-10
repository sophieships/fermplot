# Merging a pull request from a fork

The merge train merges only branches in this repository. The repo-gates train refuses a
pull request from another head repository ("its branch is in another
repository"). The pull request stays in the queue without joining a batch. A maintainer
carries the fork's commits unchanged on a branch in this repository. The maintainer
merges that branch through the train.

Do not merge a fork pull request by hand: `main` would run its lanes after the merge,
not before. The train skips fork pull requests because its batch run has the workflow's
write token and secrets. A `queue` label does not show that anyone read the code.

## What keeps fork code away from tokens and runners

- All jobs run on GitHub-hosted runners.
- GitHub gives a fork's run a read-only token and no secrets. `Cancel superseded CI
  runs` skips a fork, and `Public text` runs the patterns without
  `REPO_GATES_PRIVATE_TERMS`.
- Every `actions/checkout` sets `persist-credentials: false`, so code from the checkout
  cannot read the job's token from the repository's git configuration.
- A label starts the `Merge train` workflow through `pull_request`. The job skips a
  pull request whose head is in another repository. A `queue` label on a fork pull
  request therefore runs no train. The train runs only on this repository's events, with the
  workflow from `main` or from a branch here.
- Each workflow run from an outside contributor waits for a maintainer's approval.

## What changes when the commits move

The carrier's CI and the train's batch run with the workflow's token and secrets.
Registering a self-hosted runner to this repository would run carried code on it, so
that is Sophie's decision.

- `Detect changed areas` runs `scripts/ci_changed.py` and `scripts/test_changed.py`
  from the checkout with read permissions. `Cancel superseded CI runs` gets its
  own `actions: write` permission and checks out nothing.
- `CI success` has `issues: write`;
- `Public text` gets `REPO_GATES_PRIVATE_TERMS`.

The review before the push is the boundary. Push nothing that you have not read.

## Checks before the push

Run from a checkout of an up-to-date `main`. `<n>` is the fork pull request, `<sha>` its
head commit, `<login>` the contributor's GitHub login and `<version>` the `version` in
`.repo-gates.toml`.

1. Read the pull request:

   ```bash
   gh pr view <n> --json number,title,author,isCrossRepository,headRefName,headRefOid,commits
   ```

2. Check that `isCrossRepository` is `true`.
3. Take `<sha>` from `headRefOid`.
4. Fetch the base branch:

   ```bash
   git fetch origin main
   ```

5. Fetch the fork head without checking it out:

   ```bash
   git fetch origin pull/<n>/head
   ```

6. Read the commit ID of the fetched head:

   ```bash
   git rev-parse FETCH_HEAD
   ```

7. If the output differs from `<sha>`, start over because the contributor pushed again.

A skipped run does not count as a pass.

8. Confirm that the newest `CI success` run on `<sha>` has conclusion `success`:

   ```bash
   gh api "repos/{owner}/{repo}/commits/<sha>/check-runs?check_name=CI%20success" --jq '.check_runs[] | [.conclusion, .html_url] | @tsv'
   ```

9. List the commits and their authors:

   ```bash
   git log --format='%H %an %s' origin/main..<sha>
   ```

10. Check that each subject uses the conventional commit form (`type(scope): subject`).
11. If a subject uses another form, ask the contributor to reword it in the fork.

Do not rewrite the commits yourself. A rewrite changes every hash. The fork's run then
no longer covers the commits you push.

### Review the changed code

1. Read the whole diff:

   ```bash
   git diff origin/main...<sha>
   ```

2. List the changed files that run in CI:

   ```bash
   git diff --name-only origin/main...<sha> -- .github Makefile make scripts .githooks docker docker-compose.base.yml docker-compose.dev.yml backend/pyproject.toml backend/uv.lock frontend/package.json frontend/bun.lock '*conftest.py' '*.config.ts' '*.config.js' '*.config.cjs'
   ```

3. Read each change in these files line by line.

If the pull request changes a workflow, the Makefile, `make/`, `.githooks/` or a lane
script, check each changed line. Stop if you cannot say what each line does on the
runner. A test file also runs code.

4. Read every new or changed test.

### Check the private terms and size gate

The fork's `Public text` run checked the patterns only.

1. Check the commits against the private terms:

   ```bash
   uvx --from "git+https://github.com/sophieships/repo-gates@<version>" repo-gates public-text --require-terms --range origin/main..<sha>
   ```

2. Send any finding to the contributor for a fix in the fork.

If the fork's size gate reported more than 1,200 new production lines, the pull request
needs `size-ok` or a split. Only Sophie applies the label.

## Push and open the carrier pull request

Never use a `train/` name. Do not merge `main` into the branch. The train merges it.

1. Push the head commit unchanged to a new branch:

   ```bash
   git push origin <sha>:refs/heads/contrib/<n>
   ```

2. Write the body to `body.md`:

   ```markdown
   Carries #<n> by @<login>. The commits are unchanged.

   Closes #<issue>
   ```

3. If the fork pull request closes no issue, drop the `Closes` line.
4. Check the body:

   ```bash
   uvx --from "git+https://github.com/sophieships/repo-gates@<version>" repo-gates public-text --file body.md
   ```

5. Open the carrier pull request:

   ```bash
   gh pr create --base main --head contrib/<n> --title "<title of #n>" --body-file body.md
   ```

6. When `CI success` passes on the carrier `<m>`, queue it:

   ```bash
   gh pr edit <m> --add-label queue
   ```

7. Close the fork pull request:

   ```bash
   gh pr close <n> --comment "Thank you. Your commits are in #<m> without changes, and you stay their author. They land on main through the merge train."
   ```

## After the carry

- If the contributor pushes again before the carrier merges, remove `queue` from the
  carrier. Repeat the checks on the new head. Push it to the same branch with
  `git push --force origin <new-sha>:refs/heads/contrib/<n>`. Add `queue` again.
- A fix of your own goes on top as a new commit with you as its author. Never amend a
  contributor's commit.
- The train removes `queue` and comments when the carrier fails or conflicts with
  `main`. For a conflict, ask the contributor for a new fork pull request on current
  `main` or make your own merge commit. Make that merge commit on the carrier branch.
