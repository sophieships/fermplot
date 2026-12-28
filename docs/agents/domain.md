# Domain documentation

Guidelines for using fermPlot's domain documentation (`docs/README.md` maps each kind of fact
to its home).

## Reading order

- **`GLOSSARY.md`**: standard bioprocess and fermPlot domain vocabulary.
- **`docs/architecture.md`**: subsystem overview with links to specifications.
- **`docs/contracts/`**: current scientific specifications, data-integrity rules, and security
  boundaries for the subsystem under change.

## Vocabulary

Use the canonical terms in `GLOSSARY.md` across code, issue titles, proposals, and tests.
Avoid the synonyms listed after _Avoid_ for each concept. Add new domain concepts to
`GLOSSARY.md` when introducing them.
