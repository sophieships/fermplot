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
  The [joint sign check](Joint.lean) compares the balance evaluator's search for two
  positive quantities with certificates constructed from the corners of the same box.
  The [single-run deletion check](Deletion.lean) compares the planner's worst loss with
  exact rational deletions and direct numerical refits.
  The [closure check](Closure.lean) replays the primary elemental balance.

[Check.lean](Check.lean) selects one checker and reads one data record per line.
Each Python driver checks the verdict on every line, including damaged records.
A missing or extra verdict fails the replay.

The kernel checks the general proofs, including each `accept_sound`, and evaluates
small examples with `decide +kernel`. Lean's interpreter evaluates the replay records.
The replay therefore trusts the interpreter, the drivers and Python's conversion of
numbers to integer ratios. It samples the Python implementation on chosen inputs.

## Elemental closure receipts

**Arithmetic re-checked** applies to the primary report of a complete elemental
closure. This offline check adds no live server badge. Given a validated
`RetainedBalanceResult` and the root from its retained input manifest, an
authorized caller can export the receipt without a database write.

```python
from app.services.balance.closure_receipt import ledger_digest, ledger_from_result

ledger = ledger_from_result(result, root_sha256=root_sha256)
expected_digest = ledger_digest(ledger)
payload = ledger.receipt().model_dump_json()
```

The portable package needs Python and Pydantic. Supply the independently trusted
pin and a callable implementing the same ledger digest as the backend.

```python
from fermplot.closure_receipt import ClosureReceipt

receipt = ClosureReceipt.model_validate_json(payload)
outcome = receipt.verify(expected_digest, digest=ledger_digest)
```

Compare the outcome explicitly. All three strings are truthy. `agreed` and
`boundary_rounding_ambiguous` both require a matching binary64 report. Only the
latter disagrees with the exact publication decision (`20 · consumed ≥ in` vs binary64
`0.05 · in` after rounding each species net and the positive/negative sums under
IEEE 754-2019 ties-to-even). A failed check — including a deficit error above
`2⁻⁵⁰ · (consumed + formed)` or a mismatched binary64 report — returns `mismatch`.

The backend hashes `{"profile": "artifact-canonical-json-1", "method": "closure:v1",
"ledger": ledger.model_dump()}` with `ARTIFACT_V1`. This binds the manifest root,
run, evaluator version, implementation digest, element, interval, named terms and
primary report. Species names sort by key. A pin supplied by the sender alone
cannot authenticate the result. Handle receipts as private run data.

Python checks this binding, the retained outcome, and the binary64 input, output
and accumulation totals. [The driver](replay_closure.py) sends the electron flag,
signed uptake, oxygen contribution, row count and rows in species order to Lean.
Each row contains start, end, delivery, withdrawal, removal and the claimed net.
Formed, consumed, exact and reported deficits, a presence flag, optional ratio and
an ambiguity flag follow. Each rational uses a signed numerator and a positive
denominator. Lean rejects a wrong flag as well as a damaged report.

`Support.Closure.accept_sound` proves the signed nets, oxygen contribution,
totals, conservation identity, magnitude-relative deficit bound and agreement
with the rational model of binary64 reporting. It proves the ambiguity flag
identifies exactly when publication differs from the exact 5% rule. The proof
begins at the admitted molar terms. Species selection, measurements, composition,
provenance and correspondence between the model and the runtime remain outside
the theorem. Partial coverage, alternative ingredient totals and intermediate
endpoints are outside the receipt.
