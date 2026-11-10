# Architecture decision records

One file per decision, numbered in the order the decisions were made. `docs/architecture.md`
tells the story the decisions add up to; read it first. Each ADR says why its decision was
made and what observation would show it wrong.

## Shape

Every ADR has the same sections, in plain words, and defines a term before it uses it.

- **Date and status.** The date the decision was made. Status names the pull request or
  commit that delivered it, never a branch name, because branches disappear.
- **Context.** What was true on the date. Counts and observations here describe that day
  and are not updated; they are the reason the decision was made, not a description of
  the system now. Context may name code that has since been removed.
- **Decision.** The rule, in the present tense.
- **Rejected alternatives.** What else was considered and why it lost.
- **What would show it wrong.** A measurement or a check that a reader can run. Where the
  measurement has been made, it is in `docs/evidence/` and the ADR cites the file.
- **Reversibility.** What it costs to undo the decision.

## Changing a decision

When a decision changes, edit the Decision section and the status line in the pull request
that changes the behaviour. An ADR that another one replaces is marked superseded with the
number of its replacement. Context stays as written on its date. Git is the history.
