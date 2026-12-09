# Contributing to fermPlot

Sophie maintains fermPlot. AI agent sessions write most of the code, and Sophie reviews
it. [AGENTS.md](AGENTS.md) holds the rules for those sessions. Most of the rules apply to
people too; this page names the ones you need.

fermPlot uses the Apache-2.0 license. Section 5 of [LICENSE](LICENSE) applies to what
you submit.

## Run the stack

Follow "Try it" in [README.md](README.md#try-it). You need Docker with Compose and Git.
You need no secrets and no `.env` file.

## Run the tests

The tests need `uv` and Bun. CI installs the versions in
[.github/actions/toolchain/action.yml](.github/actions/toolchain/action.yml).
`make help` lists every target. [docs/verification-commands.md](docs/verification-commands.md)
says what each one checks.

| Command | Use |
| --- | --- |
| `make ci-fast` | The lanes that need no database and no network. |
| `make test-changed BASE_REF=origin/main` | The inner loop: the tests your diff selects, including uncommitted work. |
| `make ci-pr BASE_REF=origin/main` | The pull-request gate, as CI runs it. |
| `make ci` | The full local gate. |
| `make test-unit TEST_PATHS=tests/test_x.py` | Selected backend unit tests. |
| `make test-integration TEST_PATHS=tests/test_x.py` | Selected PostgreSQL tests. |
| `make test-frontend FRONTEND_TEST_PATHS=src/x.test.ts` | Selected frontend tests. |
| `make ci-backend-docstyle`, `make ci-frontend-static` | Lint, format check and type check. |
| `make format-backend`, `make format-frontend` | Format the code before you commit. |
| `make hooks` | Turn on the repository's git hooks (file-size cap, type check, plain language, public text). |

`make ci-pr`, `make ci` and the integration targets need the compose database:

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db
```

The test targets use disposable test databases. They never touch your development
database.

## Issues

Report bugs and ask for features in GitHub Issues. Sophie triages each issue with one of
these labels ([docs/agents/triage-labels.md](docs/agents/triage-labels.md)):

| Label | Meaning |
| --- | --- |
| `needs-triage` | Sophie has not evaluated it yet. |
| `needs-info` | It waits for more information from the reporter or Sophie. |
| `ready-for-agent` | It is fully specified. An agent session can implement it. |
| `ready-for-human` | It needs human judgment or implementation. |
| `wontfix` | The project declines to work on the issue. |

A plan or spec lives in an issue with the `spec` label. Open an issue before a large change.
Reach agreement on the design before you write the code.

## Pull requests

- **Commits.** Use conventional commits: `type(scope): subject`, imperative, short.
  Make each commit one logical change.
- **The gate.** `CI success` is the required check. It runs `make ci-pr`. Run
  `make test-changed BASE_REF=origin/main` before you push. Keep the pull request a
  draft while you iterate, then mark it ready.
- **Size.** The size gate blocks a pull request that adds more than 1,200 new production
  lines. Split a larger change. A file-size cap also applies.
- **Tests.** Assert behavior through the public API, the database or the rendered
  output. Do not assert constants, enum values, model field lists or generated SQL.
- **Comments.** Write as few as possible. A comment never says what the code does. Write
  one only where the code makes an unusual choice, and say why. Python docstrings are
  required by ruff; [the code-comments skill](.claude/skills/code-comments/SKILL.md)
  covers both.
- **UI copy.** A heading and the controls. Add helper text only when it prevents a
  mistake.
- **Removed means gone.** No shims, and no comment or doc that describes deleted code.
- **Exceptions.** Catch one only where the code recovers from it or translates it for
  the caller.
- **TypeScript.** No `any`. API response types come from the generated OpenAPI types.
- **Rules the code keeps.** [docs/contracts/](docs/contracts/) states them. Read the
  contract for the area you change. Change the contract in the same pull request that
  changes the behavior.
- **Schema changes.** Add a new Alembic revision. Never edit a merged revision or the
  baseline ([docs/pre-v0-1-migration-policy.md](docs/pre-v0-1-migration-policy.md)).
- **Public text.** Commits, titles, bodies and files are public. Put no local file
  paths, host names, user names or account IDs in them. The `Public text` check and the
  hooks from `make hooks` look for them.

Do not add the `queue` label. Sophie adds it.

## How a pull request from a fork merges

CI on your pull request runs on GitHub-hosted runners. Sophie approves each run before
it starts.

The merge train merges only branches in this repository. So when Sophie accepts your pull
request, she pushes your commits, unchanged, to a branch here and opens a pull request
from it. You stay the author of every commit. She then closes your pull request with a
link to the new one. If the review asks for changes, push them to your fork before that
step. The maintainer's checks are in
[docs/ops/fork-pull-requests.md](docs/ops/fork-pull-requests.md).

## Security

Do not report a vulnerability in a public issue. See [SECURITY.md](SECURITY.md).

## Conduct

[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) applies in every project space.
