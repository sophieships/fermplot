# Pull request test selection

The bounded plan runs static checks, the backend core set and tests it selects by import,
up to 30 backend and 25 frontend test files. If either import graph exceeds its cap or
cannot map a changed input, that side runs its full unit suite. The backend uses
`test-unit` with `CI_UNIT_FALLBACK_WORKERS` (default 3). The frontend uses `ci-frontend-test`.
An unmapped input preserves the integration tests selected by other changes within the cap.
Over the backend cap, integration keeps core, changed test files, direct fixture readers,
and relevant contract pins, reference suites and analysis scoring tests.

The gate runs every backend and frontend test file the diff adds or edits, even if
selection exceeds the cap. If a mounted router imports an `app` change, the gate also
runs the pins in the contract-conformance modules for that router's OpenAPI tags.
`conformance_tests` in `scripts/test_sets.py` identifies those tests. This makes a
strict-xfail pin fail before merge if the change fixes it. When more than 6 modules cover
the changed routes, the gate runs every module in `backend/tests/contract_conformance/`.
Changes to the shared conformance harness or its `conftest.py` also run every module.

A change to a tested contract with no reader rule runs the full backend unit suite.
The gate also selects backend tests that name the changed fixture under
`docs/contracts/fixtures/` or `backend/tests/fixtures/`. Shared contract fixture data outside
`docs/contracts/fixtures/golden/` runs the full frontend unit suite. Fixture documentation
alone triggers neither fallback.

A change to the golden OpenAPI document runs the operation registry and the gate tests
that read the schema. Composite action manifests select the action pin check.
The gate selects tests of the backup path rules for `.gitignore`, tests of the review
rules for `.repo-gates.toml`, and tests of the lane selection for a
[proof replay driver](support-proof.md#hosted-ci) that they read.

For changes under `scripts/`, the gate selects backend tests that name the file or its
script directory. For Python files directly under `scripts/`, it also follows imports
between those scripts and selects tests that import or name any affected script.
Changes to scripts copied into the deployment fixture also select its consumers.

For an unknown path such as a new top-level configuration file, the bounded gate
reports the path, runs static checks and core, and keeps the tests selected by the other
changes. Hosted CI also runs the synthetic data tests. The merge train and
`make ci-changed` select every lane for an unknown path.

Migration diffs (`SENSITIVE` in `scripts/ci_changed.py`) run their full lanes on the pull
request. Changes to the gate definition (`GATE_DEFINITION`) run the bounded gate plus the
gate's own test files outside the cap. The merge train runs every lane for those diffs.
