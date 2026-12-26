# Numerical decision checks in Lean

Run `make -j1 -C verification/support check` from the repository root with Lean
4.37.1 and the backend environment. Set `PYTHON=python` to use an active environment.
The defaults are the repository's `backend` directory and its `.venv/bin/python`.
Set `BACKEND` and `PYTHON` separately to check another backend tree.

- `make proof` compiles with warnings as errors and replays the modules in
  `leanchecker`. The audit inspects every declaration in those modules, including
  private and unused theorems. Only `propext`, `Classical.choice` and `Quot.sound`
  are allowed as axiom dependencies.
- `make replay` calls production code and checks its decisions against exact records.
  The [joint sign check](JOINT.md) compares the balance evaluator's search for two
  positive quantities with certificates constructed from the corners of the same box.
  The [single-run deletion check](DELETION.md) compares the planner's worst loss with
  exact rational deletions and direct numerical refits.

[Check.lean](Check.lean) selects one checker and reads one data record per line.
Each Python driver checks the verdict on every line, including damaged records.
A missing or extra verdict fails the replay.

The kernel checks the general proofs, including each `accept_sound`, and evaluates
small examples with `decide +kernel`. Lean's interpreter evaluates the replay records.
The replay therefore trusts the interpreter, the drivers and Python's conversion of
numbers to integer ratios. It samples the Python implementation on chosen inputs.
