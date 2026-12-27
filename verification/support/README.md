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
  The [closure check](Closure.lean) replays the primary elemental balance.

[Check.lean](Check.lean) selects one checker and reads one data record per line.
Each Python driver checks the verdict on every line, including damaged records.
A missing or extra verdict fails the replay.

The kernel checks the general proofs, including each `accept_sound`, and evaluates
small examples with `decide +kernel`. Lean's interpreter evaluates the replay records.
The replay therefore trusts the interpreter, the drivers and Python's conversion of
numbers to integer ratios. It samples the Python implementation on chosen inputs.

## Elemental closure receipts

Given a validated `RetainedBalanceResult` and the `root_sha256` from its retained
input manifest, an authorized caller can export a receipt without a database write.
Keep the expected digest separately, or recompute it from the trusted result and
manifest at verification time.

```python
from app.services.balance.closure_receipt import ClosureLedger, ClosureReceipt

ledger = ClosureLedger.from_result(result, root_sha256=root_sha256)
expected_digest = ledger.digest()
payload = ledger.receipt().model_dump_json()
verified = ClosureReceipt.model_validate_json(payload).verify(expected_digest)
```

The pin hashes the artifact profile, method, manifest root, run, evaluator version,
implementation digest, element, interval, named terms and primary report with
`ARTIFACT_V1`. Species names sort by key. A pin supplied by the sender alone
cannot authenticate the result. Handle receipts as private run data.

Python checks this binding, the reported outcome, and the input, output and
accumulation totals rounded to binary64. [The driver](replay_closure.py) sends
the electron flag, signed uptake, oxygen contribution, row count and rows in
species order to Lean. Each row contains start, end, delivery, withdrawal,
removal and the claimed net. Formed, consumed, exact and reported deficits,
then a presence flag and optional ratio follow. Each rational uses a signed
numerator and a positive denominator.

`Support.Closure.accept_sound` proves the signed nets, oxygen contribution,
totals, conservation identity, publication decision and
[rounding rule](../../docs/contracts/reactor-closure.md#optional-arithmetic-receipt)
for accepted records. The proof starts at the admitted molar terms.
Species selection, gas measurements, composition, provenance and the Python
implementation remain outside the theorem. Partial coverage, alternative
ingredient totals and intermediate endpoints are outside the receipt.
