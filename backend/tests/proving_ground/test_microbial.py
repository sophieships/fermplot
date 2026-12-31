import csv
import json

import pytest

from tests.proving_ground.generate import generate
from tests.proving_ground.manifest import LABS, load

pytestmark = pytest.mark.synth


@pytest.mark.parametrize(
    ("name", "bounds"),
    [
        ("induction", [(0.4, 0.8)]),
        ("methanol", [(0.5, 3)]),
        ("overflow", [(0.25, 0.51)]),
        ("lysine", [(0.5, 1.5)]),
        ("mycelium", [(30, 100)]),
        ("enzyme", [(0.01, 0.1)]),
        ("chemostat", [(0.02, 0.05), (0.1, 0.2)]),
        ("scaleup", [(0.5, 2), (0.5, 2)]),
    ],
)
def test_microbial_jobs_have_plausible_answers_and_tank_inventories(tmp_path, name, bounds):
    truth = generate(LABS / name, tmp_path)
    process = json.loads((tmp_path / "process.json").read_text())
    for answer, (low, high) in zip(truth.answers, bounds, strict=True):
        assert low < answer.value < high
        rows = process[answer.vessel]["trajectory"]
        assert all(r["Vessel Volume (L)"] > 0 for r in rows)
        assert all(0 < r["Dry Cell Weight (g/L)"] < 100 for r in rows)
        if "DO (%)" in rows[0]:
            # The shared simulator starts at air saturation, adds a fixed probe offset
            # and can enrich the inlet. Raw percentages can cross both zero and 100.
            offset = rows[0]["DO (%)"] - 100 if "Inlet O2 (%)" in rows[0] else 0
            ceiling = 100 * max(r.get("Inlet O2 (%)", 20.95) for r in rows) / 20.95
            assert all(0 <= r["DO (%)"] - offset <= ceiling for r in rows)
    if name == "scaleup":
        bench, pilot = [process[a.vessel]["trajectory"][0] for a in truth.answers]
        assert pilot["Vessel Volume (L)"] / bench["Vessel Volume (L)"] == pytest.approx(15)
    if name == "chemostat":
        for answer, job in zip(truth.answers, load(LABS / name).sample_jobs, strict=True):
            start, end = job.window_h
            rows = process[answer.vessel]["trajectory"]
            concentrations = [r["Glucose (g/L)"] for r in rows if start <= r["Time (h)"] <= end]
            assert max(concentrations) - min(concentrations) < answer.tolerance


def test_rejected_injection_cannot_halve_the_yield(tmp_path):
    truth = generate(LABS / "overflow", tmp_path)
    with (tmp_path / "files" / "RID-02.csv").open(encoding="utf-8-sig") as handle:
        peaks = list(csv.reader(handle, delimiter=";"))[3:]
    accepted = {
        (float(p[1].replace(",", ".")), p[4]): float(p[5].replace(",", "."))
        for p in peaks
        if p[-1] == "Validée"
    }
    gain = accepted[24, "Ethanol"] - accepted[0, "Ethanol"]
    consumed = accepted[0, "Glucose"] - accepted[24, "Glucose"]
    answer = truth.answers[0]
    assert gain / consumed == pytest.approx(answer.value, abs=answer.tolerance)
    omitted = truth.left_out[0]
    assert peaks[int(omitted.at) - 4][-1].startswith("Rejetée")
    assert all(p.row != int(omitted.at) for p in truth.readings[omitted.file])
