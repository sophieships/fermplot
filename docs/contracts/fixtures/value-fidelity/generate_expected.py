#!/usr/bin/env python3
"""Run the shared value-fidelity oracle generator to refresh ``expected.json``.

Requires both ``TEST_DATABASE_URL`` and ``TEST_MIGRATION_DATABASE_URL`` pointing at the
same disposable test database:

    cd backend
    export TEST_DATABASE_URL=postgresql+psycopg://fermplot:fermplot@localhost:5532/<name>
    export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
    uv run python -m app.db.test_database run --reset -- sh -c \
      'uv run alembic upgrade head && uv run python ../docs/contracts/fixtures/value-fidelity/generate_expected.py'
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "backend"))

from tests.value_fidelity_oracle import main  # noqa: E402

if __name__ == "__main__":
    main()
