# Test-suite audit and deletion rubric

This guide defines how to measure test coverage, run mutation audits on pure logic, and
decide when to remove a test.

## Tools

- **Coverage (`make coverage`):** Runs the backend unit and integration suites with branch
  coverage (`--cov=app --cov-branch`) and writes HTML output under `backend/htmlcov/`.
  Nightly CI runs coverage with no threshold and uploads results to Codecov.
- **Backend mutation score (`make ci-mutation`):** Runs `mutmut` over the scientific core
  in `backend/pyproject.toml` and checks the floor with
  `backend/scripts/test_audit/mutation_floor.py`.
- **Frontend mutation audit (Stryker on pure TypeScript modules):** Run from `frontend/` on
  pure logic files (`src/lib/`, `src/components/charts/*.ts`, feature `lib/*.ts`), not on
  stateful React components:

```bash
STRYKER_JSON_OUT=/abs/out/stryker/mutation.json STRYKER_CONCURRENCY=4 \
  bunx stryker run stryker.audit.config.mjs --mutate 'src/lib/a.ts,src/lib/b.ts'
```

Stryker writes `mutation.json` and `mutation.html`. Prioritize surviving `BlockStatement`,
condition, logical, equality, arithmetic, and regex mutants over literal copy or class-name
mutants.

## Layer placement rules

- **Pure functions:** Test validation, conversion, parsing, and numerical rules once as unit
  tests on the owning function. HTTP and database tests check wiring (status, refusal shape,
  stored row) once per route family and do not repeat the rule's input table.
- **Cross-cutting mechanisms:** Test rules shared across many routes once on the shared
  function or middleware. Pair that test with a route-inventory test confirming that every
  route invokes the shared check. This covers workspace authority, the database clock, lock
  timeouts, request replay, the command runner, and job submission.
- **Database doubles:** Do not add in-memory SQLAlchemy `Session` or `Query` doubles. Test
  persistence, joins, filters, and database constraints against PostgreSQL.
- **Frontend tests:** Do not assert CSS or Tailwind utility classes for layout in happy-dom.
  Mock network boundaries instead of sibling hooks. Cover user workflows and responsive
  layout in Playwright (`frontend/e2e/`).

## Deletion rubric

A test can be removed without a manual break check when it falls into one of these removal
classes:

- **Duplicate fake-ORM mocks:** An in-memory `Fake*DB` or `Fake*Query` test whose route or
  query behavior is already covered by PostgreSQL integration tests.
- **Happy-dom layout assertions:** A Vitest test asserting Tailwind or CSS class names as a
  proxy for layout or responsiveness.
- **Per-route copies of centralized rules:** A route-level copy of command-runner, replay,
  precondition, capability, or middleware behavior tested centrally and guarded by a
  route-inventory test.
- **Duplicated pure validation through HTTP and PostgreSQL:** An integration test whose only
  purpose is re-checking Pydantic schema or input-parsing refusals already covered by unit
  tests.
- **Retired internal tooling:** Tests covering deleted scripts, unused audit runners, or
  internal prose or CLI formatting unrelated to product behavior.

Require a manual break check when removing a domain, scientific, or security invariant whose
remaining coverage is uncertain. Introduce the smallest realistic production defect that
violates the rule, confirm the candidate test fails, and verify a surviving test also fails.

Every test-removal pull request reports the affected area's branch coverage before and after
and explains any material drop. Coverage finds candidates and reports regressions; it is
never a standalone deletion criterion.
