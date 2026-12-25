# Pull request test selection

The bounded plan runs static checks, the backend core set and tests it selects by import,
up to 30 backend and 25 frontend test files. If backend selection exceeds its cap or
cannot classify the diff, `test-unit` runs the full backend unit suite with
`CI_UNIT_FALLBACK_WORKERS` (default 3). In this case, `test-integration` keeps core plus
its selected and changed test files. Frontend fallback runs the full frontend
unit suite (`ci-frontend-test`).

The gate runs every backend and frontend test file the diff adds or edits, even if
selection exceeds the cap. If a mounted router imports an `app` change, the gate also
runs the pins in the contract-conformance modules for that router's OpenAPI tags.
`conformance_tests` in `scripts/test_sets.py` identifies those tests. This makes a
strict-xfail pin fail before merge if the change fixes it. When more than 6 modules cover
the changed routes, the gate runs every module in `backend/tests/contract_conformance/`.
A change to a contract file or shared fixture under `docs/contracts/` that no rule maps to its
readers runs the full unit suites.

Migration diffs (`SENSITIVE` in `scripts/ci_changed.py`) run their full lanes on the pull
request. Changes to the gate definition (`GATE_DEFINITION`) run the bounded gate plus the
gate's own test files outside the cap. The merge train runs every lane for those diffs.
Other root script changes run the lane with their tests. Changes to paths no lane reads
run no lanes (agent configuration, prose outside `backend/docs/`, `infra/`,
untested operations scripts).
