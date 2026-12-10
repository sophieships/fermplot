# Documentation

Setup instructions live in `../README.md`, `../frontend/README.md`, `../backend/README.md`,
and `../docker/README.md`. Agent operating rules live in `../AGENTS.md`. Where documentation
and source code disagree, the source code is authoritative and the documentation must be
updated.

## What belongs in documentation

Keep documentation for facts that code, OpenAPI schemas, database constraints, and tests
cannot express on their own. Do not mirror route tables, Pydantic field lists, function
inventories, or migration logs in prose.

| Kind of fact | Home | Holds | Does not hold |
| --- | --- | --- | --- |
| Domain vocabulary | `../GLOSSARY.md` | Precise definitions, standard synonyms to avoid, and short examples | Detailed calculation rules, table names, or function names |
| Scientific specs and invariants | `contracts/` | Equations, published citations, reference cases, data-integrity rules, and security boundaries as they hold today | Dated amendments, history of superseded rules, route/schema mirrors, or internal implementation trivia |
| Architectural trade-offs | `adr/` | Non-obvious, costly-to-reverse decisions, rejected alternatives, and falsification criteria | Obvious structural descriptions or full rule lists |
| System overview | `architecture.md` | How subsystems connect, with links to specifications and ADRs | Glossary definitions or detailed per-endpoint rules |
| Measurements and benchmarks | `evidence/` | Immutable dated records with commit SHA, environment, and command | Living rules or updated totals (new runs add a new file) |
| Operational procedures | `ops/` | Step-by-step runbooks for deploy, bootstrap, and recovery | Current host state |
| Plans and progress | GitHub issues (`spec`) | Proposals, design discussions, and delivery checklists | Merged documentation |
| Agent rules | `../AGENTS.md` | Gates, workflow commands, and invariants not obvious from code or `Makefile` | Duplicated docs or model-specific folklore |

## Writing standard

Write like a dry, well-organized engineering and bioprocess textbook, following ASD-STE100
principles paired with standard scientific and engineering terminology.

- **Use standard terminology verbatim.** Use published scientific names, statistical terms,
  and standard formulas directly with citations (for example, *titer*, *working volume*,
  *degree of reduction*, *biological replicate*, *Type II sum of squares*). Do not invent
  paraphrases or avoid standard terms.
- **State current facts directly.** Write in present tense. When a rule changes, rewrite the
  section in place. Never append dated amendments, status stamps (`**Status:** Locked on...`),
  or sentences describing what a rule replaced. Git holds the history.
- **Keep sentences clear and bounded.** Put one main idea in each sentence. Prefer active
  voice when a concrete actor performs an action; use standard stative or equational passive
  where natural in mathematical definitions and scientific specifications.
- **Use unambiguous obligation words in specifications.** In `contracts/` and `../SECURITY.md`,
  use `must` for requirements and `can` for permissions or possibilities, or state the rule
  directly in present tense. Avoid `should`, `may` (lowercase), `might`, and `could`.
- **Write imperative procedure steps.** In numbered runbook steps, use one concise imperative
  sentence per step starting with a command verb.
- **Use American spelling.** Keep stored values, API strings, and published titles verbatim.
- **Omit filler and defensiveness.** Exclude corporate buzzwords (`leverage`, `robust`,
  `seamless`, `first-class`), vague connectors (`in terms of`, `with respect to`, `and/or`),
  and defensive disclaimers (`this is not a claim that...`, `this does not guarantee...`).

`make ci-doc-style` runs `scripts/check_doc_style.py` to enforce objective structural and
slop checks across Markdown files (skipping `CODE_OF_CONDUCT.md`, `evidence/`, `performance/`,
`design/`, `contracts/fixtures/`, and generated `contracts/mcp/`). The pre-commit hook runs
the same check on staged files.

## Other directories

- `contracts/fixtures/`, `contracts/workspace-route-permissions.json`,
  `contracts/workspace-read-scopes/`, and `contracts/run-data-field-ownership.json` are
  machine-checked test fixtures and conformance manifests.
- `contracts/mcp/` holds the generated MCP tool manifest and agent guide (`make mcp-guide`).
- `performance/` holds legacy performance measurements recorded before `evidence/` existed.
- `design/` holds exported design tokens, brand assets, and reference screen layouts.
- Top-level guides cover verification commands, scientific regression, pre-v0.1 migration
  policy, synthetic-corpus generators, and the demo runbook.
