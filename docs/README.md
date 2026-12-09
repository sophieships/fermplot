# Docs

Setup is in `../README.md`, `../frontend/README.md`, `../backend/README.md` and
`../docker/README.md`; rules for agents are in `../AGENTS.md`. When a doc and the source
disagree, the source is right. Each doc opens with what it covers, so list the directory
rather than keeping an index here.

## One home for each fact

Each fact has one document. Other documents link to that document and do not repeat
the fact. A pull request that changes the code also changes the home of each fact
that it makes wrong.

| Fact | Home | It holds | It does not hold |
| --- | --- | --- | --- |
| The meaning of a word | `../GLOSSARY.md` and `glossary/` | What the thing is, with an example, and the words to avoid | The details of a rule, and the names of tables or functions |
| A rule that the code keeps | `contracts/` | The rule as it is now: a result that a scientist, an API caller or an operator can observe | The reason for the rule, earlier forms of the rule, and how the code reaches the result (a lock mode, a clock function, the name of a test) |
| The reason for a decision | `adr/` | The problem, the decision, the rejected options and the test that shows the decision wrong | The details of the rule, and what was delivered |
| How the parts connect | `architecture.md` | A description of each part, with a link to its contract and its ADR | Definitions of glossary terms, and the details of a rule |
| A measurement | `evidence/` | One dated record with the commit, the host and the command | Later measurements: each one is a new file |
| A procedure | `ops/` | The steps | The current state of a host |
| A plan or its progress | A GitHub issue labelled `spec` | | |
| The rules for agents | `../AGENTS.md` | Only what the code, the Makefile and these documents do not say | |

## How to write a document

- Write short sentences in the active voice and the present tense. Name the actor: "a
  scientist completes the experiment", "fermPlot deletes the old generation".
- In `contracts/` and `../SECURITY.md`, use "must" for an obligation and "can" for a
  possibility or permission, or state the fact directly. Avoid "should", "may",
  "might" and "could". The check reports these words in prose and tables. It
  reports "may" in lowercase only, so the month May passes.
  It skips YAML front matter.
- Write one instruction in each numbered step. The check reports a step if it has more
  than one sentence or exceeds 20 words.
- Start the instruction with a command verb. The check skips an opening phrase such as
  "In the dashboard," and flags a determiner or subject pronoun at the start. It also
  flags words that end in `-ing` or `-ed`, except command verbs such as "bring" and "feed".
- Keep each paragraph to six sentences or fewer.
- Say what a thing is in the lab or on the screen, and give an example. A reader who has
  not seen the code must be able to say what the thing is after one read.
- `make ci-doc-style` checks sentence length, passive voice, replaced words and the
  shape of each ADR. It also checks steps, paragraphs and modal verbs.
  It checks every Markdown file except the adopted Code of Conduct and the dated records
  in `evidence/` and `performance/`. The pre-commit hook checks the staged Markdown files.
- `scripts/doc-style-exempt.txt` lists the files that do not pass yet, and the check
  skips them. When a listed file passes, `make doc-style-prune` removes it from the list.
  The list can only get shorter.
- Use the glossary term for each concept, and use it each time. If the glossary has no
  term for the concept, add the term to the glossary first.
- State the fact as it is now. When the fact changes, write the text again in its place.
  Do not add a dated section, an amendment or a sentence that says what the text
  replaces. Git holds the history.
- Do not say which pull request delivered a change or which part does not exist yet. An
  issue holds that.
- Some contract sections have a date in the heading or an amendment below them. When a
  change touches such a section, write the section again as one current rule.

## The other directories

- `contracts/` also holds `fixtures/`, the payloads that contract tests read, and
  `workspace-route-permissions.json` and `workspace-read-scopes/`, one file per resource
  area. A test compares them with the OpenAPI schema. `make mcp-guide` generates `mcp/`.
- `performance/` holds the performance measurements made before `evidence/` existed. Do
  not restructure the data.
- `design/` holds the design system: exported tokens, brand assets and the screen exports
  that the screens of the product follow.
- The top level holds operating guides (`verification-commands.md`,
  `scientific-regression.md`, `pre-v0-1-migration-policy.md`, the demo and
  synthetic-corpus guides).
