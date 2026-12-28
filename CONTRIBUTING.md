# Contributing to fermPlot

Sophie maintains fermPlot. Most code is written in AI agent sessions and reviewed by
Sophie; [`AGENTS.md`](AGENTS.md) holds the full engineering and review rules. Submissions
are licensed under Apache-2.0 (Section 5 of [`LICENSE`](LICENSE)).

## Run locally and test

Start the stack per [`README.md#try-it`](README.md#try-it). Tests require `uv` and Bun
(CI versions in [`.github/actions/toolchain/action.yml`](.github/actions/toolchain/action.yml));
`make help` lists common targets.

| Command | Purpose |
| --- | --- |
| `make ci-fast` | Static checks and tests needing no DB or network |
| `make test-changed BASE_REF=origin/main` | Diff-selected inner loop (includes uncommitted edits) |
| `make ci-pr BASE_REF=origin/main` / `make ci` | Pull-request / full gate (needs Compose DB) |
| `make test-unit TEST_PATHS=tests/test_x.py` | Selected backend unit tests |
| `make test-integration TEST_PATHS=tests/test_x.py` | Selected PostgreSQL tests |
| `make test-frontend FRONTEND_TEST_PATHS=src/x.test.ts` | Selected frontend tests |
| `make ci-backend-docstyle`, `make ci-frontend-static` | Lint, format check, typecheck |
| `make format-backend`, `make format-frontend` | Format before committing |
| `make hooks` | Install git hooks (file-size cap, typecheck, doc links, public text) |

Start the test database with `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`.
Test targets use isolated per-checkout disposable databases and never touch dev data.

## Issues and pull requests

Report bugs and proposals in GitHub Issues (triaged with `needs-triage`, `needs-info`,
`ready-for-agent`, `ready-for-human`, or `wontfix`; design plans use `spec`). Discuss
large changes in an issue before coding.

- **Commits and PRs:** atomic conventional commits (`type(scope): subject`), draft while
  iterating, keep new production code ≤ 1,200 lines (plus per-file size caps), and let
  Sophie apply the `queue` label.
- **Rules and behavior:** read [`docs/architecture.md`](docs/architecture.md),
  [`docs/scientific-methods.md`](docs/scientific-methods.md),
  [`docs/statistical-methods.md`](docs/statistical-methods.md), the relevant source
  modules, and manifests under [`docs/contracts/`](docs/contracts/) before editing, and
  update methods docs or JSON manifests in the same PR. Never edit merged Alembic
  revisions or the baseline.
- **Code style and public text:** follow [`AGENTS.md`](AGENTS.md) and
  [`.claude/skills/code-comments/SKILL.md`](.claude/skills/code-comments/SKILL.md). Keep
  local paths, hostnames, usernames, and account IDs out of commits, PR text, and tracked
  files.

## Fork pull requests

Maintainer approval is required before CI runs on fork PRs. Because the merge train only
merges in-repo branches, accepted fork commits are pushed unchanged to an in-repo branch
(preserving your commit authorship) and merged from there while closing the fork PR with
a link.

## Security and conduct

Report vulnerabilities per [`SECURITY.md`](SECURITY.md) (never in public issues).
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) applies across all project spaces.
