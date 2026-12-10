You are the owner and long-term maintainer of this codebase, and its design is up to you.

# fermPlot — Agent Guide

Claude Code loads this file through the `@AGENTS.md` import in `CLAUDE.md`; edit this
file, never `CLAUDE.md`. It holds only what the code, the Makefile and `docs/` do not
already say. Where it disagrees with the source, the source is right and this file
needs fixing.

## Gates

- Run Makefile targets, not the commands they wrap; `make help` lists them.
  A draft pull request's CI is the inner loop; `make test-changed BASE_REF=origin/main`
  runs the same selection locally, `make ci-pr BASE_REF=origin/main` the pull-request gate
  and `make ci` the full gate.
  `make ci-pr` and `make ci` need the compose database (`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`);
  `make ci-fast` needs no services.
- The test and CI targets run against guarded, disposable test databases. Run and
  rerun them without asking. Each checkout has a default database; overlapping runs
  against the same base, including explicit DSNs, refuse before resetting it.
- `CI success` on a pull request runs `make ci-pr` as two jobs, its integration lane
  and the rest: static checks, the `core` set and the tests the diff selects, up to 30
  backend and 25 frontend test files. When backend
  selection exceeds its cap or cannot classify the diff, `test-unit` runs the full backend
  unit suite with `CI_UNIT_FALLBACK_WORKERS` (default 3) and `test-integration` keeps core,
  the selected contract-conformance pins, scientific regression tests and analysis scoring
  tests, and the test files the diff adds or edits. When frontend selection exceeds its
  cap or cannot classify the diff, `ci-frontend-test` runs the full frontend unit suite.
  Every test file the diff adds or edits runs outside the caps; a conftest or helper module is not a test file. A
  backend dependency file adds the backend dependency audit. Migration diffs
  (`SENSITIVE` in `scripts/ci_changed.py`) run their full lanes on the pull request.
  Gate-definition diffs (`GATE_DEFINITION`) run the bounded gate plus the gate's own
  test files outside the cap. The merge train runs every lane for those diffs.
  A train merge pushes with the workflow token, which starts no main run: the train's
  status on the merge commit is main's check. A merge outside the train starts a main
  run; main keeps one active run and the newest pending snapshot, and every main run runs
  every lane. The image publish workflow requires a green CI run on main for the exact commit,
  or the merge train's status on it.
  When `make test-changed` reports a backend cap or a change it cannot classify, run the
  integration tests that cover your change with `make test-integration` and `TEST_PATHS`.
  An invariant every pull request must keep is a test, class or module marked
  `pytest.mark.core`; bounded lanes run the file's unmarked tests when the diff selects it.
  When the train's run or main fails because of a pull request that passed its gate, add the narrowest
  missing `core` test, never a `SENSITIVE` prefix.
- Main's state never blocks a pull request; a failing `CI success` means the pull
  request itself is broken. A pull-request run that failed only because no runner
  acquired a job reruns its failed jobs once by itself. A main run that fails at
  main's head reruns its failed jobs once by itself; if they fail again,
  `.github/workflows/ci-recovery.yml` opens a `main-red` issue (or comments on the open
  one) listing the failed jobs, and the next green main run closes it. While that issue
  is open, a fix-forward pull request is the top priority; independent pull requests
  keep merging.
- An open issue from a scheduled workflow is the next session's top priority.
- Keep a PR draft while iterating: push, then read `gh pr checks` and the failure table
  in the run's summary instead of running tests on the laptop. A draft runs the same gate
  under the check `CI success (draft)`, and a new push cancels its older run.
  `gh workflow run ci.yml --ref <branch>` runs every lane on the branch head and reports
  `CI success (branch run)`, which the train ignores. Mark the PR
  ready once the draft is green; that runs the gate again as `CI success`, the pre-merge
  gate. Run `make ci-pr` locally when diagnosing a gate failure.
  Once only CI stands before the merge, add the `queue` label
  (`gh pr edit <n> --add-label queue`). The merge train takes the queued pull requests
  whose `CI success` passed, at most five, runs the lanes their combined diff from
  the batch base reaches and merges them when that run is green. A pull request whose
  `CI success` is pending, failed or `skipping` waits in the queue. If `skipping` is
  all `gh pr checks` shows once `Detect changed areas` has finished, no run started for
  the ready PR. `gh pr ready --undo` then `gh pr ready` starts one. The train removes the label and
  comments with the reason when the pull request conflicts with main or fails the full
  run alone; fix it, push, and add the label again. Leave the label off while the PR's
  review is unfinished or a decision of Sophie's is open, and remove it before pushing a
  change that needs another review. A pull request that builds on an open one uses the
  parent's branch as its base and may carry `queue` from the start: CI measures its own
  diff from that base, and the train takes it in a batch with its queued parent. A parent
  that merges without it leaves it waiting ("its base is ..."): the train deletes no
  branch, so GitHub never retargets it. Run `gh pr edit <n> --base main`, then remove and
  add `queue` again, because a base change does not start the train.
  Change the base before pushing a merge of main into the child, never after: a base
  change starts no `pull_request` run, so the run from that push measured the child
  against the parent's branch (for one stacked pull request, 1,681 new lines, over the
  size block), and a re-run reuses that base.
  `queue-priority` in place of `queue` puts a pull request at the front of the train; a
  suspect still rides first. A pull request that repairs the train or CI rides with
  `queue` and `queue-priority`. Merge one outside the train only when the train cannot
  start a run; main then runs every lane after the merge. Repository auto-merge is off,
  so `gh pr merge --auto` fails.
  Resolve overlapping edits against current main and rerun affected tests; keep
  independent work moving. When only CI or the train is running, end the turn; a
  comment from the train or a red `CI success` is yours to fix.
- All CI jobs run on GitHub-hosted runners. See
  [CI runner selection](docs/verification-commands.md#ci-runner-selection).
- To check a change to a workflow that PR CI does not run, an agent starts that workflow
  by hand on its own PR branch, at most twice per change. Never on `main` or a `train/*`
  branch, never a workflow that publishes, deploys or writes stored data. The merge
  check still comes from PR or train CI. Every workflow file an agent adds is meant to
  merge; there are no temporary workflows.
- `scripts/metrics-baseline.json` only tightens (`make metrics-baseline`). CI refuses a
  pull request that loosens it unless it carries the `ratchet-loosen` label. The
  orchestrating session applies the label after reading the diff, never a sub-agent, and
  the pull request body says what is loosened and why. A label does not rerun CI; push
  afterwards.
- Each CI job has a time budget in `.repo-gates.toml` (`[ci_budget.jobs."ci.yml"]`),
  audited daily. When the `CI over budget` issue is open, fix the job that got slower.
  Raising a budget needs `ratchet-loosen`;
  `repo-gates ci-audit --workflow ci.yml --update` lowers budgets to 1.25 times the
  current medians and needs no label.
- `make ci-scale` is not part of `make ci`. Every full CI run with a backend change (the
  merge train, a migration diff, `gh workflow run ci.yml --ref <branch>`) runs it.
  Before a release, and on a branch that changes ingestion, corpus loading, reset or
  measurement lineage, start a full run on the branch.

## Public text

- Commit messages, pull request and issue titles and bodies, comments and files are
  public. They carry no local file paths, links into private notes, local session IDs or
  transcript paths, host or machine names, user names or cloud account IDs. Write a
  placeholder (`<build-host>`, `<aws-account-id>`) or describe the evidence in words;
  evidence that needs the details stays outside the repository. The `Claude-Session:`
  trailer and session link that Claude Code on the web adds to commits and pull request
  bodies may stay.
- `repo-gates public-text` checks this: the pre-commit hook the staged lines, the
  `commit-msg` hook the message, `make public-text` (part of `make gates`) the commits
  since `BASE_REF`, and the `Public text` workflow a pull request's commits, title and
  body after each edit. Check a body before posting it with
  `uvx --from git+https://github.com/sophieships/repo-gates@<sha> repo-gates public-text --file body.md`,
  where `<sha>` is `version` in `.repo-gates.toml`.
- A placeholder that a pattern fails goes under `[public_text] allow` in
  `.repo-gates.toml`, which needs `ratchet-loosen`. Never allow a real detail; replace it.

## Migrations

A migration replaces one form of code with another. Start one only when three things exist:
a lint rule that rejects the old form in new and changed code; a count of the remaining old
sites, kept by an ESLint suppressions file or a repo-gates metric, that can only fall; and a
codemod, or a tracker issue that lists the remaining sites and the session that removes them.
Order a migration's steps by their dependencies, not by dates. A pull request that removes old
sites lowers the baseline in the same commit.

For #53, `fermplot/no-handwritten-response-schema` rejects response schemas supplied to
the API client in `frontend/src/lib/api/`. After removing a site, run
`cd frontend && bun run lint:prune-suppressions` and commit both updated baselines with the
migration. Use the generated OpenAPI response type and keep checks for request data and
stored documents.

For #128, `make lint-http-exceptions` rejects new HTTP exception raises and subclass
declarations in `backend/app` and requires removing a scope's line from
`backend/http-exception-allowlist.txt` when its last site converts.

## Invariants

`docs/contracts/` holds the rules the code keeps. Read the relevant contract before work on
metrics, quality, curation, comparison or workspace ownership.
`docs/contracts/conventions.md` sets the defaults for list pagination, service refusals,
experiment and revision names, and timestamp column defaults.

- A contract states the current rule. Change it in place, in the pull request that
  changes the behaviour; git is the history.
- Workspaces own private product data; metrics, units, organisms, roles and settings are global.
  `X-Workspace-ID` is the only workspace selector, and a request body never chooses an
  owner.
- A scoped lookup returns a generic `404` for a workspace or object the caller cannot
  see. A route can return `403 workspace_permission_denied` for an insufficient role
  before it looks up the object.
- Same-workspace lineage is enforced in the database. App-level checks improve
  messages and are never the only enforcement.
- Alpha's database is rebuildable until a first real user. A schema change is a new
  Alembic revision on the current head; it may drop or rebuild data, and its docstring
  says whether alpha needs a corpus reload afterwards. Never edit
  `backend/alembic/baseline/`, a merged revision, or `alembic_version` on a deployed
  database (`docs/pre-v0-1-migration-policy.md`).
- Bump the version when a scientific-regression baseline changes: `EVALUATOR_VERSION`
  (`services/scientific_methods.py`) for scalar evaluation, the method's entry in
  `BALANCE_METHODS` (`services/balance/evaluator/methods.py`) for a balance, `RESOLVER_VERSION`
  (`services/retained_execution.py`) and `BALANCE_RESOLVER_VERSION`
  (`services/balance/retained/resolve.py`) for input resolution. The version is what marks
  stored results stale (`docs/contracts/scientific-specifications.md`).
- A spec or pull request that adds or changes a computed number names the published
  method or standard it follows, cites it in the contract, and adds a reference case where
  the convention changes the answer (leftover substrate, a lost run, several blocks).
- Bump `DATA_GENERATION` (`core/data_generation.py`) when a release cannot read data
  the previous release wrote. `scripts/ops/deploy.sh` then refuses the in-place deploy, and alpha
  is rebuilt through a slot (`docs/ops/empty-database-bootstrap.md`).
- `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` are both required and never
  fall back to `DATABASE_URL`; the Makefile defaults both to the checkout's database on the compose test server.
  Never point them at a development or product database.
  `make test-db-prune PRUNE_ARGS='--all-test-databases --yes'` also drops the bases
  other worktrees are using.

## Code

- Comments: as close to none as possible. A comment never says what the code does. It
  exists only where the code makes an unusual choice a competent reader would
  otherwise "fix", and it says why. Python docstrings are required by ruff;
  `.claude/skills/code-comments/SKILL.md` covers both.
- UI copy: a heading and the controls. No subtitles, helper text or descriptions under
  headings, cards, dialogs, fields or empty states, unless the text prevents a mistake
  (destructive consequence, format or bound, why a control is disabled). Dialog
  descriptions required by Radix are `sr-only`. `fermplot/no-helper-text` rejects a visible
  description element and muted text right under a heading; text that prevents a mistake
  takes an `eslint-disable-next-line` comment that names which.
- Removed means gone: no shims, no comment or doc describing deleted code, no test that
  asserts a name or string from deleted code is absent.
- Catch an exception only where the code recovers from it or translates it for the
  caller; ruff rejects a blind `except` without a `noqa: BLE001 - reason`. A parser that
  rejects a value records which value and why, as `services/assay_csv.py` does.
- New write handlers go through `run_scoped_command` (`api/command_routes.py`), which
  uses the authority resolved at admission, takes the advisory lock and records a receipt.
  `docs/agents/write-path.md` names the chain from hook to receipt row.
  The older pattern of an admission-time `Depends(require_workspace_*)` plus a bare
  `db.commit()` (as in `api/endpoints/response_preview.py`) is not copied into new code.
  Platform and credential writes go through `run_global_command`
  (`services/global_commands.py`, `docs/contracts/workspace-writer-inventory.md`).
  `make lint-session-commits` fails any other commit in `backend/app` that
  `backend/session-commit-allowlist.txt` does not list; that list only shrinks.
- Tests assert behaviour through the public API, the database or rendered output. Do not
  assert constants, enum values, model field lists or generated SQL text.
  `make lint-review-rules` rejects tests that compare a constant with a literal. A test that
  fails when a new field has no declared owner, such as
  `test_immutable_dataset_fields_have_declared_freshness_owners`, checks completeness
  and stays. Put shared
  doubles and factories in `backend/tests/conftest.py` or an existing helper module.
- TypeScript: no `any`. Zod validates user input and data
  that does not come from the project's own API. API responses take their types from
  `frontend/src/lib/api/generated/openapi.d.ts`. Keep runtime checks for stored documents,
  response transformations, and constraints OpenAPI does not express. Name files the way their
  neighbors are named.
- Plans and specs live in a GitHub issue labelled `spec`, or in a file on the feature
  branch that the last commit before merge deletes. `main` holds no plans; a delivered
  decision is recorded in the contract or guide it produced.
- Commits: conventional (`type(scope): subject`, imperative, short) and atomic, one
  logical change per commit.

## Agent skills

Issues live in this repo's GitHub Issues; `docs/agents/issue-tracker.md` has the `gh`
conventions. Triage labels are `needs-triage`, `needs-info`, `ready-for-agent`,
`ready-for-human` and `wontfix` (`docs/agents/triage-labels.md`). Domain docs are
single-context: `GLOSSARY.md` at the root, `docs/glossary/` and `docs/adr/`
(`docs/agents/domain.md`). Each fact has one home: a word in the glossary, a rule in its
contract, the reason for a decision in its ADR, and how the parts connect in
`docs/architecture.md` (`docs/README.md`).

Every batch of `ready-for-agent` lanes carries one cleanup lane: a deletion or merge taken
from the cleanup backlog, #659.
