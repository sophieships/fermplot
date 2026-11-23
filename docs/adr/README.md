# Architecture decision records

An ADR records one decision and the reason for it. The rule that follows from the
decision is in a contract, and the ADR links to that contract. `docs/README.md` says
which document holds which type of fact.

## When to write an ADR

Write an ADR only when all three statements are true:

- The decision is expensive to reverse.
- A reader who does not know the reason will think that the decision is wrong.
- There was a second option that could work, and it was rejected for a reason.

If one of them is false, the contract is sufficient.

## Shape

An ADR is short. A product owner who has not read the code can read it.

- **Title.** The decision, as one sentence.
- **Problem.** What was wrong or not decided, in a few sentences. Give only the
  observations that caused the decision, and cite their file in `docs/evidence/`.
- **Decision.** What fermPlot does, in the present tense and in glossary terms. Do not
  give the names of functions, tables or migrations: the contract and the code hold them.
- **Rejected options.** Each option that was considered, and the reason that it lost.
- **What would show it wrong.** A measurement or a check that a reader can do.
- **Cost to reverse.** What a change of the decision costs.

## Changing an ADR

All parts of an ADR can change. When the decision or its reason changes, write the ADR
again so that it states the current decision. Do not add a dated section below it.

When a new decision replaces an old decision, write a new ADR with the next number. Put
the old decision in its rejected options, and delete the old ADR.
