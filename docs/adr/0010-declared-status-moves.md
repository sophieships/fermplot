# ADR-0010: The database enforces the declared moves for five kinds of records

## Problem

A status column holds one status from a fixed list, such as the status of a run. A move
changes it to a different status. `docs/evidence/2026-11-06-implicit-state-machines.md`
found 47 values of this type.

- In the application code, only the experiment status had a list of allowed moves, and two
  programs did not use it.
- One request could move a run from any status to almost any other. Four programs
  changed a run status with no audit entry.
- Some statuses had no way out. A job kept its status after a deploy replaced the
  program that ran it.
- Commands, background programs, the corpus loader, migrations and plain SQL all change
  a status. A check in one of them does not stop the others.

A database check refuses a wrong move. It cannot make a missing move happen.

## Decision

- fermPlot declares the allowed moves of five status columns: runs, ingestion jobs,
  uploaded files, experiments and jobs. A declaration names the statuses, each move, who
  can make it and the other columns that the move sets.
- A database trigger refuses each move that the declaration does not list, whichever
  program writes it. The application refuses the same move before it writes. Only the
  application checks who makes the move.
- A program changes a status only if the status is still the one that it read.
- A status column with its own hand-written trigger keeps it. A response job's status
  is `jobs.state`, under the jobs declaration. fermPlot declares only these five columns.
- A session and a delegated credential have no declared list of moves. Shared database
  conditions define when each credential is live.
- Each status that waits for something names its owner: the program or the person that
  must move it on. A status that waits for a person has no time limit. When a status
  passes its time limit, only the program that owns it moves it on.
- A read-only report, `make stuck-states`, lists each row past its time limit and each
  row whose owner is absent.
- A job holds a slot: one of a limited number of places for running jobs. The job keeps
  its slot until fermPlot confirms that its database work has ended.
- The frontend keeps a copy of each list of statuses that it reads. A test fails
  when a copy differs from the API schema.

Rule: `backend/app/core/run_status.py` and `backend/app/core/job_status.py`.

## Rejected options

- **A state-machine library.** It checks only the code that calls it.
- **Derive the status from the audit trail.** The product reads the status from the
  row that owns it (ADR-0009).
- **One trigger that reads a table of allowed moves.** The application can write that
  table, and the trigger would slow each update of the busiest tables.
- **A move function that also writes an audit entry.** The command already adds the
  audit entry, so the audit trail would hold each move twice.
- **Put the owner and the time limit in the declaration.** Each check of an owner needs
  its own SQL. The time limit would be a second copy of the policy that sets it.
- **Free a slot when the job stops its "still running" signal.** A stopped signal does
  not show that the database work stopped.
- **One program that moves on the expired statuses of all columns.** It would hide an
  absent owner.
- **One shared function in the frontend that asks whether a job has ended.** The
  existing functions differ in interval and in what a failed read does.

## What would show it wrong

- A status column has moves that pairs of statuses cannot express.
- `make ci-scale` shows that the trigger on ingestion jobs slows a corpus load too much.
- A program needs two moves for one change of status.
- `make stuck-states` on the test deployment lists the same row for more than a month.

## Cost to reverse

Medium. Each declared column has one declaration and one trigger, so fermPlot can remove
one and keep the others. Each owner check can go separately.
