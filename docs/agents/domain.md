# Domain docs

How the engineering skills read this repo's domain documentation. `docs/README.md` says
which document holds which type of fact.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root: the words of the lab domain.
- **`docs/architecture.md`**: how the parts connect. Each part links to its contract and
  its ADR.
- **`docs/contracts/`**: the rule as it is now. Read the contract for the area you are
  about to change.
- **`docs/adr/`**: the reason for a decision. Read the ADRs that the architecture
  document links from that area.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a
hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Do not use a word
that the glossary lists after _Avoid_ for that concept.

If the concept you need is not in the glossary, either the project does not use that
concept (reconsider) or the glossary has a gap (add the term with `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, say so:

> _Contradicts ADR-0007 (acquisitions), but worth reopening because…_
