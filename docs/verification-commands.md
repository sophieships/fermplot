# Verification commands

Every command below exists and runs from the listed directory. `make help` at the repo
root prints the same target list with one-line descriptions.

## Local

| Area | Directory | Command | Checks |
| --- | --- | --- | --- |
| Full gate | root | `make ci` | Every lane `ci.yml` runs, scheduled as a dependency graph by `scripts/ci_gate.py` (`python3 scripts/ci_gate.py --list ci` prints lanes, CPU weights, dependencies) |
| Full gate, serial | root | `make ci-serial` | The same lanes one after another |
| No services | root | `make ci-fast` | The lanes that need neither the database nor the network |
| Merge admission | root | `make ci-admit PR=123 HEAD_SHA=<reviewed-full-sha>` | Read-only check of the current PR head, its successful CI evidence and main’s latest completed verdict |
| Pull-request gate | root | `make ci-pr BASE_REF=origin/main` | Static checks, affected tests and the backend core set; sensitive or unclassifiable diffs expand to full lanes |
| Diff-owned full lanes | root | `make ci-changed BASE_REF=origin/main` | Full lanes selected by the diff; unknown paths or an empty diff run everything |
| Inner loop | root | `make test-changed BASE_REF=origin/main` | Tests the diff (including uncommitted work) can affect, selected by import graph (`scripts/test_changed.py`); unclassifiable inputs run the owning lane. Not merge evidence |
| Backend | root | `make ci-backend` | Unit tests, ruff, model-docstring validation |
| Backend unit | `backend` | `uv run pytest -m "not integration and not performance"` | Tests that need no PostgreSQL |
| Backend lint | `backend` | `uv run ruff check .` | Lint and docstring rules from `pyproject.toml` |
| Focused integration | root | `make test-integration TEST_PATHS=tests/test_runs_api.py` | Selected PostgreSQL tests; skips the scientific-profile verification |
| Integration | root | `make ci-integration` | Creates the test database if absent, migrates one template per pytest worker, clones a database per case; includes the complete scientific regression profile, excludes `scale` |
| Scientific regression | root | `make ci-scientific` | Independent scalar/specification/unit goldens plus the complete fixed corpus profile and required report inventory; see [scientific regression](scientific-regression.md) |
| Scientific candidate verification | root | `make ci-scientific-candidate-verify` | Verify the exact candidate inventory/content for an explicit invocation without database work; environment setup in [scientific regression](scientific-regression.md) |
| Scientific case debugging | root | `make ci-scientific-case SCIENTIFIC_PYTEST_ARGS='-k CASE_KEY'` | Selected profile cases plus independent goldens; skips complete-profile verification and is not merge evidence |
| Scale | root | `make ci-scale` | `@pytest.mark.scale` cases (production-sized data); not part of `ci` |
| Runtime budgets | root | `make ci-performance` | Serial `performance` cases on an idle machine; run before releases and after simulator performance changes |
| Fault injection | root | `make ci-fault-injection` | The process-level ingestion fault suite, serially (also inside `ci-integration`) |
| Response containment | root | `make ci-response-containment` | The `@pytest.mark.containment` Linux response runtime suite, in Docker; part of `make ci`, not of `ci-fast`. Each invocation owns a UUID-named image, container, upload volume and `_containment_<uuid>` test database and removes only those. A skipped native case is not containment evidence ([response runtime](ops/response-runtime.md)) |
| Coverage | root | `make coverage` | Unit + integration with coverage; HTML in `backend/htmlcov/` |
| Security | root | `make ci-security` | `pip-audit` on backend dependencies (needs the network) |
| Frontend | root | `make ci-frontend` | Static lane, Vitest, production build |
| Frontend static | root | `make ci-frontend-static` | Build-arg guard, ESLint, `tsc --noEmit` (the build lane skips Next's repeat of it) |
| Frontend tests | `frontend` | `bun run test:run` | Vitest once |
| Frontend build | `frontend` | `node node_modules/next/dist/bin/next build` | The production build as CI and the image build run it |
| Biome | `frontend` | `bun run check` | Formatting and lint; existing warnings in older UI and performance files are not blockers, new errors are |
| Docs | root | `make ci-docs` | ER diagram and Sphinx HTML |
| Compose | root | `make ci-compose` | Production API/worker service definitions and DB budget |
| Acceptance | root | `make acceptance` | Guarded workspace/persona profile, run twice, with baseline restoration checks; needs Bun and both test DSNs (`workspace-demo-runbook.md`) |
| Gate timings | root | `make ci-benchmark RUNS=5`, `make ci-timing-report` | Timed full gates (`LABEL=cold` clears caches); p50/p95 per lane from `.ci-timings/lanes.ndjson` |
| Test DSNs | root | `make test-db-check`, `test-db-create`, `test-db-reset`, `test-db-migrate` | Validate, create, recreate, migrate the disposable test database |
| Dev database | root | `make dev-db-rebuild`, `db-inventory`, `db-backup` | Guarded rebuild; read-only inventory; `pg_dump` under ignored `backend/backups/` |

### Databases

The integration, scientific regression, scale, fault and coverage lanes need the compose database
(`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`, published on `localhost:5532`).
`TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` default to its `fermplot_test`;
an exported pair overrides that, and `DATABASE_URL` is never a fallback. The database
name must start with `test` or `fermplot_test` and use only lowercase alphanumeric
suffixes; pytest derives `fermplot_test_gw0` and `fermplot_test_gw0_template` per worker.

```bash
make ci-integration CI_INTEGRATION_WORKERS=2     # default 6 xdist workers; hosted runner uses 2
TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_mine' \
  make ci-integration                            # a private test database
```

`CI_UNIT_WORKERS` (default 4) and `CI_VITEST_WORKERS` (default 4) size the unit and Vitest
lanes. Under the graph each lane runs with `CI_ENV_READY=1` after one `uv sync` of the
union test/docs/lint groups and one `bun install`; run alone, a lane does that sync itself.

The integration fixture migrates one template per pytest process and replaces the worker
database with a clone before every case, so application code may commit through
independent sessions. `UPLOAD_STORAGE_DIR` points at a suite-owned temporary directory
cleared around every case; `FERMPLOT_TEST_UPLOAD_STORAGE_DIR` substitutes an explicit
directory that is cleared but not deleted.

`make ci-integration` starts from an empty database, so it replays the frozen baseline
through every revision; `backend/tests/test_schema_baseline.py` asserts the structural rows
survive and `alembic check` is clean at head. A database stamped with a revision the
checkout does not know is refused.

`make dev-db-rebuild` refuses to connect unless `ENV=development`, workspace enforcement,
matching application/owner URLs, a known local host and a known development database
name are all explicit. `make db-backup` runs `pg_dump` inside the `fermplot-db` container
so client and server versions match; set `FERMPLOT_DB_CONTAINER=` to use a host client.

PostgreSQL 16 adds a random `\restrict` token to plain schema dumps; strip the `\restrict`
and `\unrestrict` lines before comparing schema fingerprints.

`DEV_DATA_PROFILE=none|minimal|demo|scale` selects the Docker development corpus;
`minimal` is the default and `scale` is never part of CI.

## Hosted CI

`.github/workflows/ci.yml` runs on `pull_request` (`opened`, `synchronize`, `reopened`,
`ready_for_review`), pushes to main and manual dispatch. Change detection reads the
live PR head and draft state before selecting work. Drafts and obsolete heads skip
validation; duplicate events for the same head queue without canceling each other.
`CI success` is the required check.

Ordinary PRs run `make ci-pr`: static checks, import-selected tests and the backend
core set. Shared frontend libraries and charts use this gate. Sensitive paths in
`scripts/ci_changed.py` and unclassifiable diffs select full lanes. Full execution
includes the scientific profile once, inside backend integration or the focused
scientific job. Verified evidence for the exact tree can satisfy full lanes; the
dependency audit runs again when needed.

Main keeps its active full run and newest pending snapshot, covering intervening
merges. Manual dispatch also selects full validation. The [agent guide](../AGENTS.md#gates)
defines the development, merge and repair sequence; image publication requires full
green evidence for its source tree.

Every job runs on the self-hosted runners on the runner host: `fermplot-fast` takes the
PR gate and control jobs, `fermplot-full` the full lanes. While they are down, jobs queue
instead of moving to GitHub-hosted runners. Only Sophie sets the `CI_HOSTED` repository
variable to `true`, which moves every job to GitHub-hosted runners until she deletes it.

If hosted execution never starts, `make ci-attest` runs the full gate on the clean,
pushed head and posts its result. It refuses once a hosted job has started.

## Merge admission

Immediately before an authorized merge, run:

```bash
make ci-admit PR=123 HEAD_SHA=<reviewed-full-sha>
```

The command reads GitHub using `GH_TOKEN`, `GITHUB_TOKEN`, or the existing `gh` login.
It requires an open, ready PR targeting main whose current head matches the supplied
full SHA. It checks CI evidence for that head, reads main’s latest completed `ci.yml`
push verdict, then reads the PR again to reject a changed head, draft, base or `fix-main` label.
Unreadable or missing evidence refuses admission; exit zero prints `admission=true`
and the verified head. A refusal exits nonzero and explains why on stderr.

A newly red main refuses routine admission even when the PR’s earlier `CI success`
remains green. A newer successful main verdict allows admission again. Pending main
validation is allowed using the latest decided verdict; canceled, superseded runs do
not clear a red verdict. While a run is retried, its latest decided attempt remains
the verdict until a later attempt decides. The existing `fix-main` label permits repair PRs through a red
main, but their own current-head CI must still pass. Local `ci-attest` status evidence
is accepted only when hosted validation has not started.

This is an opt-in, non-atomic preflight. It performs no merge and is not connected to
GitHub rulesets or production controls. PR or main state can change after the reads,
and arbitrary GitHub merges can bypass it. Its output is a point-in-time observation,
not reusable admission evidence. Run it again before each merge and bind any separately
authorized merge to the checked head (for example with `gh pr merge --match-head-commit`).
A server-side integration mechanism would be needed to make admission and merge atomic.

## Concurrent test runs

The Makefile derives a default disposable database name from the checkout path.
A guarded PostgreSQL run takes a server-side ownership lock before its initial
reset and retains it through pytest, session cleanup, and successful sibling pruning. A second invocation
using that base refuses before mutation, including another invocation in the same
checkout or with the same explicit test DSNs. Use separate validated bases to run
in parallel. Each pytest process holds a shared lease; a killed parent leaves surviving children
protected. Inherited ownership binds to the server session PID and start time.

Standalone create, reset, and base-prune commands use the same lock. An explicit
`--all-test-databases --yes` prune remains a server-wide operator action; stop test
runs before using it. The disposable-name checks and pruning scope still apply.

Hosted CI retains failing node IDs, phases, and outcomes in the existing
`.ci-timings/*-phases.ndjson` and JUnit reports. Database contents and uploads are
cleaned between cases and at session finish; reproduce failures from those reports
and the scientific evidence.

Ordinary unit gates use `RATE_LIMIT_DATA=2/minute` to exercise repeated refusal
behavior with few requests. The rate-configuration tests verify the application
default separately in a fresh process. Performance-marked tests run only through
`make ci-performance`; focused unit runs and coverage also exclude them.
