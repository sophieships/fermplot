"""Generate Effects reference fixtures."""

import argparse
import json
import subprocess
from importlib.metadata import version
from pathlib import Path

import numpy as np
import scipy

from . import closed_form
from .datasets import datasets


class FixtureEncoder(json.JSONEncoder):
    """Encode NumPy scalars at Python's binary64 round-trip precision."""

    def default(self, o):
        """Convert NumPy scalar values to their Python equivalents."""
        if isinstance(o, np.generic):
            return o.item()
        return super().default(o)


def _write(path, fixture):
    encoder = FixtureEncoder(allow_nan=False, separators=(",", ": "), sort_keys=True)

    def layout(value, depth=0):
        indent = "  " * depth
        if (
            isinstance(value, dict)
            and value
            and (depth < 4 or all(isinstance(child, dict) for child in value.values()))
        ):
            lines = [
                f"{encoder.encode(key)}: {layout(child, depth + 1)}"
                for key, child in sorted(value.items())
            ]
            start, end = "{", "}"
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            lines = [encoder.encode(child) for child in value]
            start, end = "[", "]"
        else:
            return encoder.encode(value)
        separator = f"\n{indent}  "
        return start + separator + ("," + separator).join(lines) + f"\n{indent}{end}"

    path.write_text(layout(fixture) + "\n", encoding="utf-8", newline="\n")


def main():
    """Write fixtures with the closed-form fit and optional statsmodels results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--test-level", type=float, default=0.05)
    parser.add_argument("--power", type=float, default=0.80)
    parser.add_argument("--commit")
    parser.add_argument("--statsmodels", action="store_true")
    args = parser.parse_args()
    commit = (
        args.commit
        or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[3], text=True
        ).strip()
    )
    versions = {"numpy": np.__version__, "scipy": scipy.__version__}
    reference_fit = None
    if args.statsmodels:
        from . import statsmodels_check

        versions["statsmodels"] = version("statsmodels")
        reference_fit = statsmodels_check.compute

    args.out.mkdir(parents=True, exist_ok=True)
    fixture_count = 0
    for name, inputs, truth in datasets(args.test_level, args.power):
        models = inputs["models"]
        expected = {key: closed_form.compute(inputs, model) for key, model in models.items()}
        fixture = {"inputs": inputs, "truth": truth, "expected": expected}
        if reference_fit is not None:
            fixture["statsmodels"] = {
                key: reference_fit(inputs, model, reference=expected[key])
                for key, model in models.items()
            }
        fixture["provenance"] = {"commit": commit, "seed": truth["seed"], **versions}
        _write(args.out / f"{name}.json", fixture)
        fixture_count += 1
    print(f"Wrote {fixture_count} reference fixtures to {args.out}")


if __name__ == "__main__":
    main()
