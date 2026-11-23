# ADR-0010: Each status column has a declared list of moves, and the database refuses any other move

## Problem

A status column holds one state from a fixed list, such as the status of a run. A move
changes it to a different state. `docs/evidence/2026-11-06-implicit-state-machines.md`
found 47 such columns and values.

- Only the study status had a list of allowed moves, and two writers did not use it.
- A `PATCH` could move a run from any status to almost any other. Four writers changed a
  run status with no entry in the audit trail.
- Some states had no exit. A job stayed in its state after a deploy replaced its container,
  and some queues had no worker.
- Commands, workers, the corpus loader, migrations and plain SQL all write states. A
  check in one code path does not stop the others.

A database check refuses a wrong move, but it cannot make a missing move happen.

## Decision

- fermPlot declares the allowed moves of five status columns: runs, ingestion jobs,
  uploaded files, studies and jobs. A declaration names the states, each move, who can
  make it and the other columns that it sets.
- A trigger in the database refuses each change of status that the declaration does not
  list, whoever writes it. The application refuses the same move before it writes, and
  only the application checks who makes the move.
- A writer changes a status only if the status is still the one that it read.
- A status column that already had its own trigger keeps it, because that trigger also
  checks rules that a list of moves cannot express. fermPlot declares no more columns.
- A session and a delegated credential have no list of moves. Each has one database
  condition for "live", which every reader uses.
- Each waiting state has an owner: a process or a person. A state that a person owns has
  no deadline. Only the owner process clears its expired states.
- Deadlines use the database clock. A read-only report lists each row past its deadline
  and each row whose owner is absent.
- A job keeps its slot until fermPlot confirms that its database work has ended.
- The frontend keeps a copy of each list of states that it reads. A test compares the
  copies with the API schema and fails when one differs.

Rule: `docs/contracts/state-machine-inventory.md`, "Declared".

## Rejected options

- **A state-machine library.** It checks only the code that calls it.
- **Derive the state from the audit trail.** fermPlot does not read the audit trail to
  show product data.
- **One trigger that reads a table of allowed moves.** The application can write that
  table. The trigger would also slow each update of the busiest tables.
- **A move function that also writes an audit entry.** A command would then add two
  entries, and ADR-0009 gives each command one entry.
- **Put the owner and the deadline in the declaration.** Each owner check needs its own
  SQL over other tables. The deadline would be a second copy of the policy that sets it.
- **Free a slot when the heartbeat stops.** A stopped heartbeat does not show that the
  database work stopped.
- **One process that clears the expired states of all columns.** It would hide an absent
  owner, which the report must show.
- **One polling hook for all jobs in the frontend.** The pollers differ in interval and
  in what a failed read does. They share one rule: poll only while the job is open.

## What would show it wrong

- A status column has moves that pairs of states cannot express.
- `make ci-scale` shows that the trigger on ingestion jobs slows a corpus load too much.
- A writer needs two moves for one change of status.
- `make stuck-states` on alpha lists the same row for more than a month.

## Cost to reverse

Medium. Each declared column has one declaration and one trigger, so fermPlot can remove the
declaration of one column and keep the others. The owner checks change runtime behavior,
and a change can remove each one separately.
