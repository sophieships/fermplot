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
