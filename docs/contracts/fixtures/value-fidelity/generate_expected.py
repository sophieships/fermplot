#!/usr/bin/env python3
"""Run the shared value-fidelity oracle generator."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "backend"))

from tests.value_fidelity_oracle import main  # noqa: E402

if __name__ == "__main__":
    main()
