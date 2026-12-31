import argparse
import json
import subprocess
from pathlib import Path

from tests.proving_ground.generate import generate
from tests.proving_ground.imports import inspect_lab
from tests.proving_ground.manifest import LABS, trial_folder
from tests.proving_ground.packages_io import copy_inputs


def build(root: Path, lab: str | None, prepared: Path | None = None) -> list[str]:
    names = [lab] if lab else [p.parent.name for p in sorted(LABS.glob("*/lab.toml"))]
    revision = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"])),
    }
    (root / "revision.json").write_text(json.dumps(revision))
    if prepared:
        copy_inputs(prepared, root / "prepared")
        return ["prepared"]
    for name in names:
        directory = root / name
        try:
            checks = inspect_lab(directory, generate(LABS / name, directory))
        except Exception as exc:  # noqa: BLE001 - a broken recipe must not discard the other trials
            directory.mkdir(exist_ok=True)
            (directory / "error.txt").write_text(f"{type(exc).__name__}: {exc}")
            print(name, "runner error", exc)
            continue
        report = {file: check.model_dump() for file, check in checks.items()}
        (directory / "imports.json").write_text(json.dumps(report, indent=2))
        for file, check in checks.items():
            print(
                f"{name}/{file}  {check.status}  {check.read}/{check.expected}",
                check.message or ", ".join(check.questions),
                flush=True,
            )
    return names


def main() -> None:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--prepared", type=Path)
    source.add_argument("--lab", choices=[p.parent.name for p in LABS.glob("*/lab.toml")])
    parser.add_argument("--browser", action="store_true")
    driver = parser.add_mutually_exclusive_group()
    driver.add_argument("--driver", type=Path, default=Path(__file__).with_name("scripted.mjs"))
    driver.add_argument("--agent", type=Path)
    args = parser.parse_args()
    root = trial_folder()
    print(root, flush=True)
    names = build(root, args.lab, args.prepared)
    if args.browser:
        from tests.proving_ground.browser import run

        raise SystemExit(run(root, names, args.driver.resolve(), args.agent))
    if any((root / name / "error.txt").exists() for name in names):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
