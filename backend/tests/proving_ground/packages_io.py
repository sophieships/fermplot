"""Read the common scoring contract independently of each lab's generator."""

import shutil
import tomllib
from pathlib import Path

from tests.proving_ground.generate import Truth
from tests.proving_ground.manifest import Package


def deliveries(root: Path) -> list[Path]:
    numbered = sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name.isdecimal()), key=lambda p: int(p.name)
    )
    return numbered or [root]


def package(folder: Path) -> Package:
    root = folder if (folder / "lab.toml").is_file() else folder.parent
    lab = Package.model_validate(tomllib.loads((root / "lab.toml").read_text()))
    if root != folder and lab.steps:
        lab.job = lab.steps[deliveries(root).index(folder)].job
    return lab


def copy_inputs(source: Path, root: Path) -> None:
    """Accept only recipe inputs and keys, never another trial's attempts or grades."""
    root.mkdir()
    shutil.copyfile(source / "lab.toml", root / "lab.toml")
    lab = package(root)
    for step in deliveries(source):
        output = root / step.relative_to(source)
        (output / "files").mkdir(parents=True)
        for file in (step / "files").iterdir():
            if file.name not in lab.files or not file.is_file():
                raise ValueError(f"Undeclared input file {file.name}")
            shutil.copyfile(file, output / "files" / file.name)
        shutil.copyfile(step / "truth.json", output / "truth.json")
        (output / "imports.json").write_text("{}")


def file_path(folder: Path, name: str) -> Path:
    if "/" not in name:
        return folder / "files" / name
    step, file = name.split("/", 1)
    if not step.isdecimal() or file != Path(file).name:
        raise ValueError("Invalid delivery reference")
    return folder.parent / step / "files" / file


def read_key(folder: Path, *, completed: set[str] | None = None) -> Truth:
    """Earlier readings remain active until a later delivery replaces their coordinates."""
    root = folder if (folder / "lab.toml").is_file() else folder.parent
    steps = deliveries(root)
    readings, draws, omissions = {}, {}, {}
    pending = set()
    delivered = {}
    recipe = package(folder)
    current = Truth.model_validate_json((folder / "truth.json").read_bytes())
    for step in steps[: steps.index(folder) + 1]:
        key = (
            current
            if step == folder
            else Truth.model_validate_json((step / "truth.json").read_bytes())
        )
        if not (key.answers or key.questions):
            raise ValueError("A delivery needs an answer or question")
        files = {f.name for f in (step / "files").iterdir()}
        if unknown := key.readings.keys() - files:
            raise ValueError(f"Key references files absent from this delivery: {sorted(unknown)}")
        prefix = "" if root == step else step.name + "/"
        delivered.update({name: prefix + name for name in files})
        waiting = step == folder and bool(key.questions)
        if key.withdrawn:
            for name, prior in readings.items():
                readings[name] = [p for p in prior if p.sample not in key.withdrawn]
        if readings and not waiting:
            replaced = {
                (p.vessel, p.metric, p.time)
                for file, points in key.readings.items()
                if completed is None or prefix + file in completed
                for p in points
                if not p.replicate
            }
            for name, prior in readings.items():
                readings[name] = [p for p in prior if (p.vessel, p.metric, p.time) not in replaced]
        for name, points in key.readings.items():
            if waiting and (not key.defer or name in key.defer):
                pending.add(prefix + name)
                if rows := key.defer.get(name):
                    points = [p for p in points if p.row not in rows]
            readings[prefix + name] = points
        draws.update(key.draws)
        for item in key.left_out:
            name = item.file
            name = delivered.get(name, name)
            if not file_path(folder, name).is_file():
                raise ValueError("Unknown file in expected omissions")
            omissions[name, item.at] = item.model_copy(update={"file": name})
    for answer in current.answers:
        defaults = [t for t in recipe.answers if t.metric == answer.metric]
        if len(defaults) == 1:
            spec = defaults[0]
            for field in ("code", "label", "time", "calculation", "inputs"):
                if field not in answer.model_fields_set:
                    setattr(answer, field, getattr(spec, field))
    if len({(a.vessel, a.metric, a.time) for a in current.answers}) != len(current.answers):
        raise ValueError("Distinguish answers to the same metric by vessel and time")
    return current.model_copy(
        update=dict(
            readings=readings, draws=draws, left_out=list(omissions.values()), pending=pending
        )
    )
