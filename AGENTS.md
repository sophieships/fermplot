Own and maintain this codebase for the long term. Decide its design.

# fermPlot — Agent Guide

Claude Code loads this file through the `@AGENTS.md` import in `CLAUDE.md`.
Edit this file, never `CLAUDE.md`.
Keep only what the code, the Makefile and `docs/` do not already say.
Where this file disagrees with the source, follow the source. This file then needs a correction.

## Gates

- Run Makefile targets instead of the commands they wrap. Find the targets with `make help`.
  Use draft pull request CI for each iteration. `make test-changed BASE_REF=origin/main`
  runs the same selection locally. `make ci-pr BASE_REF=origin/main` runs the pull request
  gate, and `make ci` runs the full gate.

  `make ci-pr` and `make ci` need the compose database
  (`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`).
  `make ci-fast` needs no services.
- The test and CI targets run against guarded, disposable test databases. Run and
  rerun them without asking. Each checkout has a default database. Overlapping runs
  against the same base refuse before resetting it, including runs with explicit DSNs.
- `CI success` on a pull request runs `make ci-pr` in two jobs. One runs the integration
  lane. The other runs the rest. The gate runs static checks, the `core` set and the
  tests the diff selects, up to 30 backend and 25 frontend test files.

  When backend selection exceeds its cap or cannot classify the diff, `test-unit` runs
  the full backend unit suite with `CI_UNIT_FALLBACK_WORKERS` (default 3).
  In that case, `test-integration` keeps core, selected contract-conformance pins,
  scientific regression tests, analysis scoring tests and test files the diff adds or edits.
  When frontend selection exceeds its cap or cannot classify the diff,
  `ci-frontend-test` runs the full frontend unit suite.
  Every test file the diff adds or edits runs outside the caps. A conftest or helper
  module does not count as a test file. A backend dependency file adds the backend
  dependency audit.

  Migration diffs (`SENSITIVE` in `scripts/ci_changed.py`) run their full lanes on the
  pull request. Gate-definition diffs (`GATE_DEFINITION`) run the bounded gate and the
  gate's own test files outside the cap. The merge train runs every lane for those diffs.

  A train merge pushes with the workflow token. That push starts no main run.
  Main uses the train's status on the merge commit as its check. A merge outside the
  train starts a main run. Main keeps one active run and the newest pending snapshot.
  Every main run runs every lane.

  The image publish workflow requires a green CI run on main for the exact commit
  or the merge train's status on it.

  When `make test-changed` reports a backend cap or a change it cannot classify, run the
  integration tests that cover your change with `make test-integration` and `TEST_PATHS`.
  Write an invariant that every pull request must keep as a test, class or module
  with the `pytest.mark.core` mark.
  Bounded lanes run the file's unmarked tests when the diff selects it.
  If a pull request passes its gate but causes the train's run or main to fail,
  add the narrowest missing `core` test. Never add a `SENSITIVE` prefix in that case.
- Main's state never blocks a pull request. A failing `CI success` means the pull
  request itself is broken. If a pull request run fails only because no runner acquires
  a job, CI automatically reruns the failed jobs once. If a main run fails at main's
  head, CI automatically reruns the failed jobs once.

  If those main jobs fail again, `.github/workflows/ci-recovery.yml` opens a `main-red`
  issue or comments on the open one. The workflow lists the failed jobs. The next
  green main run closes the issue. While the issue is open, make a fix-forward pull
  request the top priority. Keep merging independent pull requests.
- An open issue from a scheduled workflow is the next session's top priority.
- Keep a PR draft while you iterate. Push, then read `gh pr checks` and the failure
  table in the run's summary instead of running tests on the laptop. A draft runs
  the same gate under `CI success (draft)`. A new push cancels its older run.

  `gh workflow run ci.yml --ref <branch>` runs every lane on the branch head and
  reports `CI success (branch run)`. The train ignores that check. Mark the PR ready
  once the draft is green. That runs the gate again as `CI success`, the pre-merge
  gate. Run `make ci-pr` locally to diagnose a gate failure.

  Once only CI stands before the merge, add the `queue` label
  (`gh pr edit <n> --add-label queue`). The merge train takes up to five queued pull
  requests whose `CI success` passed. It runs the lanes that their combined diff
  from the batch base selects. It merges them when that run is green. A pull request
  whose `CI success` is pending, failed or `skipping` waits in the queue.

  If `skipping` is all `gh pr checks` shows after `Detect changed areas` finishes,
  no run started for the ready PR. Run `gh pr ready --undo` and then `gh pr ready`
  to start one.

  If the pull request conflicts with main or fails the full run alone, the train
  removes the label and comments with the reason. Fix the pull request, push, and
  add the label again. Leave the label off while the PR's review remains incomplete
  or a decision of Sophie's is open. Remove it before pushing a change that needs
  another review.

  Use the parent's branch as the base for a pull request that builds on an open one.
  The child may carry `queue` from the start. CI measures the child's diff from that
  base. The train takes the child in a batch with its queued parent.

  If the parent merges without the child, the child waits ("its base is ...").
  The train deletes no branch, so GitHub never retargets the child.
  When the parent merges without the child, run `gh pr edit <n> --base main`, then
  remove and add `queue` again, because a base change does not start the train.

  Change the base before pushing a merge of main into the child, never after.
  A base change starts no `pull_request` run. So the run from that push measures
  the child against the parent's branch, and a re-run reuses that base.
  For one stacked pull request, that run counted 1,681 new lines, over the size block.

  `queue-priority` in place of `queue` puts a pull request first in the train.
  A suspect still goes first. Use `queue` and `queue-priority`
  for a pull request that repairs the train or CI. Merge such a pull request outside
  the train only when the train cannot start a run. Main then runs every lane after
  the merge.

  The repository has auto-merge off, so `gh pr merge --auto` fails. Resolve
  overlapping edits against current main and rerun affected tests. Keep independent
  work moving. When only CI or the train is running, end the turn. Fix any problem
  the train reports in a comment or that causes a red `CI success`.
- All CI jobs run on GitHub-hosted runners. See
  [CI runner selection](docs/verification-commands.md#ci-runner-selection).
- To check a change to a workflow that PR CI does not run, start it by hand on your own PR branch.
  Start it at most twice per change. For this check, never start it on `main` or a
  `train/*` branch, and never start a workflow that publishes, deploys or writes stored data.
  The merge check still comes from PR or train CI.

  Add only workflow files that you intend to merge. Do not add temporary workflows.
- `scripts/metrics-baseline.json` only tightens (`make metrics-baseline`). CI refuses
  a pull request that loosens it unless it carries the `ratchet-loosen` label.
  The orchestrating session applies the label after reading the diff, never a sub-agent.
  State what the change loosens and why in the pull request body. A label does not
  rerun CI. Push after adding it.
- Each CI job has a time budget in `.repo-gates.toml` (`[ci_budget.jobs."ci.yml"]`).
  The audit checks it daily. When the `CI over budget` issue is open, fix the job that
  got slower. Raising a budget needs `ratchet-loosen`.
  `repo-gates ci-audit --workflow ci.yml --update` lowers budgets to 1.25 times the
  current medians and needs no label.
- `make ci-scale` is not part of `make ci`. Every full CI run with a backend change
  runs it (the merge train, a migration diff, `gh workflow run ci.yml --ref <branch>`).
  Before a release, and on a branch that changes ingestion, corpus loading, reset or
  measurement lineage, start a full run on the branch.

## Public text

- Commit messages, pull request and issue titles and bodies, comments and files are
  public. Keep local file paths, links into private notes, local session IDs and
  transcript paths out of public text. Also omit host or machine names, user names
  and cloud account IDs. Write a placeholder (`<build-host>`, `<aws-account-id>`)
  or describe the evidence in words. Keep evidence that needs the details outside
  the repository. The `Claude-Session:` trailer and session link that Claude Code
  on the web adds to commits and pull request bodies may stay.
- `repo-gates public-text` checks public text. The pre-commit hook checks staged lines.
  The `commit-msg` hook checks the message. `make public-text` (part of `make gates`)
  checks commits since `BASE_REF`. The `Public text` workflow checks a pull request's
  commits, title and body after each edit. Check a body before posting it with
  `uvx --from git+https://github.com/sophieships/repo-gates@<sha> repo-gates public-text --file body.md`,
  where `<sha>` is `version` in `.repo-gates.toml`.
- If a pattern rejects a placeholder, put it under `[public_text] allow` in
  `.repo-gates.toml`, which needs `ratchet-loosen`. Never allow a real detail.
  Replace it.

## Migrations

A migration replaces one form of code with another. Start one only when you have all
three requirements. A lint rule rejects the old form in new and changed code.
An ESLint suppressions file or a repo-gates metric keeps a count of remaining old
sites. That count can only fall. The third requirement is a codemod or a tracker issue that
lists the remaining sites and the session that removes them.

Order the steps by their dependencies instead of dates. When a pull request
removes old sites, lower the baseline in the same commit.

For #53, `fermplot/no-handwritten-response-schema` rejects response schemas you supply
to the API client in `frontend/src/lib/api/`. After removing a site, run
`cd frontend && bun run lint:prune-suppressions` and commit both updated baselines
with the migration. Use the generated OpenAPI response type and keep checks for
request data and stored documents.

For #128, `make lint-http-exceptions` rejects new HTTP exception raises and subclass
declarations in `backend/app`. It also requires you to remove a scope's line from
`backend/http-exception-allowlist.txt` when its last site converts.

## Invariants

`docs/contracts/` holds the rules the code keeps. Read the relevant contract before work on
metrics, quality, curation, comparison or workspace ownership.
`docs/contracts/conventions.md` sets defaults for list pagination, service refusals,
experiment and revision names, and timestamp columns.

- A contract states the current rule. Change it in place in the pull request that
  changes the behavior. Git holds the history.
- Workspaces own private product data. Metrics, units, organisms, roles and settings
  are global. `X-Workspace-ID` is the only workspace selector. A request body never
  chooses an owner.
- A scoped lookup returns a generic `404` for a workspace or object the caller cannot
  see. A route can return `403 workspace_permission_denied` for an insufficient role
  before it looks up the object.
- The database enforces same-workspace lineage. App-level checks improve messages
  and are never the only enforcement.
- Alpha's database is rebuildable until a first real user. For a schema change, create
  a new Alembic revision on the current head. The revision may drop or rebuild data.
  State in its docstring whether alpha needs a corpus reload afterwards. Never edit
  `backend/alembic/baseline/`, a merged revision, or `alembic_version` on a deployed
  database (`docs/pre-v0-1-migration-policy.md`).
- Increase the version when a scientific-regression baseline changes. For scalar
  evaluation, increase `EVALUATOR_VERSION` (`services/scientific_methods.py`). For a
  balance, increase the method's version in `BALANCE_METHODS`
  (`services/balance/evaluator/methods.py`). For input resolution, increase
  `RESOLVER_VERSION` (`services/retained_execution.py`) and `BALANCE_RESOLVER_VERSION`
  (`services/balance/retained/resolve.py`). The version marks stored results stale
  (`docs/contracts/scientific-specifications.md`).
- In a spec or pull request that adds or changes a computed number, name the published
  method or standard it follows. Cite it in the contract. Add a reference case where
  the convention changes the answer (leftover substrate, a lost run, several blocks).
- Increase `DATA_GENERATION` (`core/data_generation.py`) when a release cannot read
  data the previous release wrote. `scripts/ops/deploy.sh` then refuses the in-place
  deploy. Alpha then needs a rebuild through a slot (`docs/ops/empty-database-bootstrap.md`).
- Require both `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL`. They never fall
  back to `DATABASE_URL`. The Makefile defaults both to the checkout's database on
  the compose test server. Never point them at a development or product database.
  `make test-db-prune PRUNE_ARGS='--all-test-databases --yes'` also drops the databases
  other worktrees use.

## Code

- Write as few comments as possible. A comment never says what the code does. Add
  one only where the code makes an unusual choice a competent reader would otherwise
  "fix". Explain why the code makes that choice. Ruff requires Python docstrings.
  `.claude/skills/code-comments/SKILL.md` covers comments and docstrings.
- UI copy is a heading and the controls. Omit subtitles, helper text and descriptions
  under headings, cards, dialogs, fields or empty states unless the text prevents one of three mistakes.
  The three mistakes are a destructive consequence, a wrong format or bound, and not knowing
  why the UI disables a control.
  Use `sr-only` for dialog descriptions that Radix requires. `fermplot/no-helper-text`
  rejects a visible description element and muted text right under a heading.
  Text that prevents one of these mistakes takes an `eslint-disable-next-line` comment
  that names which of the three.
- Removed code leaves nothing behind. Leave no shims, comments or docs describing
  deleted code, or tests that assert a name or string from deleted code is absent.
- Catch an exception only where the code recovers from it or translates it for the
  caller. Ruff rejects a blind `except` without a `noqa: BLE001 - reason`. When a parser
  rejects a value, record which value and why, as `services/assay_csv.py` does.
- Use `run_scoped_command` (`api/command_routes.py`) for new write handlers. It uses
  the authority that admission resolves, takes the advisory lock and records a receipt.
  `docs/agents/write-path.md` names the chain from hook to receipt row. Do not copy
  the old pattern into new code. That pattern combines an admission-time
  `Depends(require_workspace_*)` with a bare `db.commit()` (as in `api/endpoints/response_preview.py`).

  Use `run_global_command` for platform and credential writes
  (`services/global_commands.py`, `docs/contracts/workspace-writer-inventory.md`).
  `make lint-session-commits` fails any other commit in `backend/app` that
  `backend/session-commit-allowlist.txt` does not list. That list only shrinks.
- Assert behavior in tests through the public API, the database or rendered output.
  Do not assert constants, enum values, model field lists or generated SQL text.
  `make lint-review-rules` rejects tests that compare a constant with a literal.
  Keep tests that check completeness by failing when a new field has no declared owner,
  such as `test_immutable_dataset_fields_have_declared_freshness_owners`.
  Put shared doubles and factories in `backend/tests/conftest.py` or an existing helper module.
- Do not use `any` in TypeScript. Use Zod to validate user input and data that does
  not come from the project's own API. Use API response types from
  `frontend/src/lib/api/generated/openapi.d.ts`. Keep runtime checks for stored documents,
  response transformations and constraints OpenAPI does not express. Name files
  like neighboring files.
- Keep plans and specs in a GitHub issue with the `spec` label or in a file on the
  feature branch. For a branch file, delete it in the last commit before merge.
  Keep plans out of `main`. Record a delivered decision in the contract or guide it produced.
- Use conventional commits (`type(scope): subject`, imperative, short). Make each
  commit atomic with one logical change.

## Agent skills

Use this repo's GitHub Issues. Follow `docs/agents/issue-tracker.md` for `gh` conventions.
Use the triage labels `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`
and `wontfix` (`docs/agents/triage-labels.md`). Keep domain docs in one context.
Use `GLOSSARY.md` at the root, `docs/glossary/` and `docs/adr/` (`docs/agents/domain.md`).

Give each fact one home. Define a word in the glossary. State a rule in its contract.
Give the reason for a decision in its ADR. Describe how the parts connect in
`docs/architecture.md` (`docs/README.md`).

Include one cleanup lane in every batch of `ready-for-agent` lanes. Use a deletion or
merge from the cleanup backlog, #659.
