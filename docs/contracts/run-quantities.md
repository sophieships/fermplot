# Run quantities

A workspace scientist declares up to 12 active names per run, unique without regard
to case. An archived run remains readable. Delegated credentials cannot access these
operations. All paths below are relative to `/api/runs/{run_id}/quantities`.

- `POST /preview` takes the experiment scalar specification. It runs the bounded
  snapshot reader under interactive admission and returns a value or refusal plus a
  review digest. The digest binds the spec, run and data revision, approved plan,
  catalog epoch, evaluator and resolver. The read creates no analysis.
- `POST` takes an idempotency key and an action. A declaration (`declare`) needs
  a name, spec and review digest. An edit (`edit`) also needs the current job ID and
  change reason. A recomputation (`recompute`) needs the current job ID. Removal
  (`remove`) needs the current job ID and change reason. A successful command
  returns a run receipt and records the change in the audit log. Declarations
  consume run data and never advance the data revision themselves.
- `GET` returns the active declarations. The latest job state and failure are
  separate from the last published result. A workspace viewer sees the published
  spec, outcome, units, resolved window, accounting, interval, computation time
  and evidence identifiers. Freshness follows the experiment dependency rules.
  Reads never schedule work.

The first job ID identifies a quantity. Every edit starts a new version. Recompute
keeps the declaration version and requests a fresh snapshot. A superseded or
removed job cannot publish. The response worker shares its workspace slots,
storage reservations, evaluator and publication transaction with experiment jobs.
Published analysis runs, results and input manifests survive removal.
