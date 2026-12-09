# Concurrent test runs

The Makefile derives a default disposable database name from the checkout path.
A guarded PostgreSQL run takes a server-side ownership lock before its initial
reset and retains it through pytest, session cleanup, and successful sibling pruning. A second invocation
using that base refuses before mutation, including another invocation in the same
checkout or with the same explicit test DSNs. Use separate validated bases to run
in parallel. Each pytest process holds a shared lease; a killed parent leaves surviving children
protected. Inherited ownership binds to the server session PID and start time.

Standalone create, reset, and base-prune commands use the same lock. An explicit
`--all-test-databases --yes` prune remains a server-wide operator action; stop test
runs before using it. The disposable-name checks and pruning scope still apply.

Hosted CI job logs carry failing node IDs and the 20 slowest tests. The test fixtures
clean database contents and uploads between cases and at session finish; reproduce
failures from those logs and the scientific evidence.

Ordinary unit gates use `RATE_LIMIT_DATA=2/minute` to exercise repeated refusal
behavior with few requests. The rate-configuration tests verify the application
default separately in a fresh process. Performance-marked tests run only through
`make ci-performance`; focused unit runs and coverage also exclude them.
