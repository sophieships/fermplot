import argparse
import json

from tests.proving_ground.generate import generate
from tests.proving_ground.imports import inspect_lab
from tests.proving_ground.manifest import LABS, OUTPUT


def main() -> None:
    labs = {p.parent.name: p.parent for p in sorted(LABS.glob("*/lab.toml"))}
    parser = argparse.ArgumentParser()
    parser.add_argument("--lab", choices=labs)
    args = parser.parse_args()
    for name in [args.lab] if args.lab else labs:
        directory = OUTPUT / name
        checks = inspect_lab(directory, generate(labs[name], directory))
        report = {file: check.model_dump() for file, check in checks.items()}
        (directory / "imports.json").write_text(json.dumps(report, indent=2))
        for file, check in checks.items():
            print(
                f"{name}/{file}  {check.status}  {check.read}/{check.expected}",
                check.message or ", ".join(check.questions),
                flush=True,
            )


if __name__ == "__main__":
    main()
