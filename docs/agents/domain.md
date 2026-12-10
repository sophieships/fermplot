# Domain documentation

Guidelines for using fermPlot's domain documentation (`docs/README.md` maps each kind of fact
to its home).

## Reading order

- **`GLOSSARY.md`**: standard bioprocess and fermPlot domain vocabulary.
- **`docs/architecture.md`**: subsystem overview with links to specifications and ADRs.
- **`docs/contracts/`**: current scientific specifications, data-integrity rules, and security
  boundaries for the subsystem under change.
- **`docs/adr/`**: rationale and trade-offs for costly-to-reverse architectural decisions.

## Vocabulary

Use the canonical terms in `GLOSSARY.md` across code, issue titles, proposals, and tests.
Avoid the synonyms listed after _Avoid_ for each concept. Add new domain concepts to
`GLOSSARY.md` when introducing them.

## Flagging ADR conflicts

When a proposal contradicts an existing ADR, state the conflict and why the trade-off should
be revisited:

> _Contradicts ADR-0007 (acquisitions), but worth reopening because…_
