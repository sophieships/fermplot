import json

from tests.proving_ground.browser import build_tasks
from tests.proving_ground.packages_io import read_key


def test_tasks_isolate_a_bad_key_and_preserve_deliveries(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    broken = tmp_path / "bad"
    broken.mkdir()
    (broken / "lab.toml").write_text("job = 4")
    lab = tmp_path / "cups"
    lab.mkdir()
    (lab / "lab.toml").write_text("""
story="Two independent containers"
job="Check the results"
duration_h=4
[files."meter.tsv"]
kind="meter"
[files."meter2.tsv"]
kind="meter"
[[steps]]
job="Review the first measurement"
[[steps]]
job="Review the second measurement"
""")
    for index, (name, vessel) in enumerate([("meter.tsv", "Copper"), ("meter2.tsv", "Tin")], 1):
        step = lab / str(index)
        (step / "files").mkdir(parents=True)
        (step / "files" / name).write_text("h\tSignal\n1\t9\n")
        point = dict(vessel=vessel, metric="Signal", code="glucose", unit="g/L", value=9, time=1)
        answer = dict(
            vessel=vessel,
            metric="Midpoint",
            code="glucose",
            unit="g/L",
            time=1,
            value=9,
            tolerance=0.01,
        )
        omissions = (
            [] if index == 1 else [dict(file="meter.tsv", at="8:9", reason="repeated header")]
        )
        key = dict(
            answers=[answer], readings={name: [dict(point, row=2, column=2)]}, left_out=omissions
        )
        (step / "truth.json").write_text(json.dumps(key))
    tasks, _, workspaces, _ = build_tasks(tmp_path, ["bad", "cups"], scratch, False)
    assert (broken / "error.txt").exists()
    assert [t["brief"]["job"] for t in tasks] == [
        "Review the first measurement",
        "Review the second measurement",
    ]
    assert workspaces["cups/1"] == workspaces["cups/2"]
    assert tasks[1]["brief"]["requested"] == [
        dict(
            metric="Midpoint",
            code="glucose",
            label="Glucose concentration",
            unit="g/L",
            vessel="Tin",
            time=1,
        )
    ]
    key = read_key(lab / "2")
    assert set(key.readings) == {"1/meter.tsv", "2/meter2.tsv"}
    assert key.left_out[0].file == "1/meter.tsv"


def test_private_coordinates_and_pending_assignment(tmp_path):
    lab = tmp_path / "cups"
    lab.mkdir()
    (lab / "lab.toml").write_text("""
story="Two containers"
job="Find the last valid sample"
duration_h=10
[files."meter.csv"]
kind="meter"
[[steps]]
job="Check the container"
[[steps]]
job="Discard the contaminated sample"
""")
    for step in ["1", "2"]:
        folder = lab / step
        (folder / "files").mkdir(parents=True)
        (folder / "files/meter.csv").write_text("Sample,Signal\n")
        point = dict(
            vessel="Copper",
            metric="Signal",
            unit="g/L",
            row=2,
            column=2,
            time=int(step) + 1,
            value=0.25,
            sample=step,
        )
        key: dict[str, object] = dict(readings={"meter.csv": [point]}, answers=[], left_out=[])
        if step == "1":
            key["questions"] = ["Which container?"]
            key["defer"] = {"meter.csv": [2]}
            key["readings"] = {"meter.csv": [point, dict(point, sample="bad", row=3)]}
        else:
            key.update(
                private_inputs=True,
                withdrawn=["bad"],
                answers=[
                    dict(
                        vessel="Copper",
                        metric="Last hour",
                        unit="h",
                        time=3,
                        value=3,
                        tolerance=0,
                        calculation="Read the last hour",
                        inputs=["Signal"],
                    )
                ],
            )
        (folder / "truth.json").write_text(json.dumps(key))
    tasks, *_ = build_tasks(tmp_path, ["cups"], tmp_path, False)
    assert tasks[0]["brief"]["vessels"] == {}
    assert "Which container?" not in json.dumps(tasks[0]["brief"])
    assert tasks[1]["brief"]["requested"] == [
        dict(
            vessel="Copper",
            metric="Last hour",
            label="Last hour",
            code=None,
            unit="h",
            calculation="Read the last hour",
        )
    ]
    first = read_key(lab / "1")
    assert [p.sample for p in first.readings["1/meter.csv"]] == ["bad"]
    resolved = read_key(lab / "2")
    assert not resolved.pending
    assert [p.sample for points in resolved.readings.values() for p in points] == ["1", "2"]
