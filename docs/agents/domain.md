# Domain docs

How the engineering skills read this repo's domain documentation. `docs/README.md` says
which document holds which type of fact.

## Before exploring, read these

- **`GLOSSARY.md`** and **`docs/glossary/`** hold the words of the lab domain.
- **`docs/architecture.md`**: how the parts connect. Each part links to its contract and
  its ADR.
- **`docs/contracts/`**: the rule as it is now. Read the contract for the area you are
  about to change.
- **`docs/adr/`**: the reason for a decision. Read the ADRs that the architecture
  document links from that area.

## Use the glossary's vocabulary

Use the terms from `GLOSSARY.md` and `docs/glossary/` whenever you name a domain concept. This includes
issue titles, proposals, hypotheses and test names. Skip the words the glossary lists
after _Avoid_ for that concept.

If the glossary omits a concept, check whether the project uses it. If it does, add the
term with `/domain-modeling`.

## Flag ADR conflicts

If your output contradicts an existing ADR, say so:

> _Contradicts ADR-0007 (acquisitions), but worth reopening because…_
