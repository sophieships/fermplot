# Reproducibility and version constants

- Active analysis guarantees and defaults live in `backend/app/core/analysis_choices.py`
  (`GET /api/analysis-choices`).
- Scientific results pin SHA-256 digests of explicit version constants, catalog
  definitions, and active pilot plan approvals. Changing a scientific regression baseline
  requires bumping the matching constant (`make ci-scientific-versions`):
  `EVALUATOR_VERSION` (`services/scientific_methods.py`), `RESOLVER_VERSION`
  (`services/retained_execution.py`), `BALANCE_METHODS` versions
  (`services/balance/evaluator/methods.py`), `BALANCE_RESOLVER_VERSION`
  (`services/balance/retained/resolve.py`), or `INDEPENDENT_MODEL_VERSION` /
  `STUDY_MODEL_VERSION` (`services/effects/fit/model.py`).
- Numerical baselines and R cross-checks are pinned in `@pytest.mark.reference` tests
  under `backend/tests/` and `backend/scripts/effects_reference/`.
