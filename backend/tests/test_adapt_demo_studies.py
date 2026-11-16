"""Synthetic study mapping and interrupted command replay contracts."""

import json
import uuid

import pytest
from pydantic import ValidationError

from app.db.adapt_demo_studies import (
    COMPARISON_NAMES,
    QA_NAMES,
    Journal,
    StudyApi,
    build_plan,
)
from scripts.synth_data.select_demo_corpus import select_entries


def test_selection_preserves_source_identity_and_covers_diversity():
    entries = [
        {
            "program": program,
            "corpus_run_key": f"{program}:{index:03}",
            "site": f"site{index % 5}",
            "scale_l": [2, 15, 250, 2000][index % 4],
            "anomaly_profile": ["normal", "process_development", "underperforming", "pathology"][
                index % 4
            ],
            "csv_sha256": str(index),
        }
        for program in ("A", "B")
        for index in range(24)
    ]
    selected = select_entries(entries)
    assert selected == select_entries(list(reversed(entries)))
    assert len(selected) == 12
    for program in ("A", "B"):
        cohort = [entry for entry in selected if entry["program"] == program]
        assert len(cohort) == 6
        assert len({entry["site"] for entry in cohort}) == 5
        assert len({entry["scale_l"] for entry in cohort}) == 4
        assert len({entry["anomaly_profile"] for entry in cohort}) == 4
    assert all(entry in entries for entry in selected)


def test_plan_maps_only_selected_completed_runs_and_records_source_metadata():
    runs = [
        {"id": name, "name": name, "status": "completed"} for name in (*QA_NAMES, *COMPARISON_NAMES)
    ]
    runs.append({"id": "keep", "name": "existing M1", "status": "completed"})
    response = {
        "label": "Maximum",
        "position": 1,
        "is_primary": True,
        "spec": {
            "input": {
                "metric_id": "00000000-0000-0000-0000-000000000001",
                "source_kind": "measurements",
            },
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": None, "dimensionless": True},
        },
    }
    plan = build_plan([], runs, {"default": [response]})
    assert [len(study["runs"]) for study in plan] == [4, 3]
    assert all(run["id"] != "keep" for study in plan for run in study["runs"])
    assert plan[0]["runs"][0]["conditions"] == {"Source scenario": "1004_temp_warmup"}
    runs[0]["status"] = "running"
    with pytest.raises(ValueError, match="completed source run"):
        build_plan([], runs, {"default": [response]})


def test_journal_replays_original_precondition_after_ambiguous_commit(tmp_path):
    class Api:
        def __init__(self):
            self.calls = []
            self.fail = True

        def request(self, method, path, **kwargs):
            self.calls.append((method, path, kwargs))
            if method == "GET":
                return {"record_revision": "7"}
            if self.fail:
                raise RuntimeError("Connection lost after commit")
            return {"result": {"id": "study"}}

    path = tmp_path / "journal.json"
    identity = {"workspace_id": "sandbox", "plan_digest": "digest"}
    api = Api()
    journal = Journal(path, identity)
    with pytest.raises(RuntimeError, match="Connection lost"):
        journal.command(
            api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study"
        )
    saved = json.loads(path.read_text())["steps"]["bind"]
    assert saved["headers"]["If-Match"] == '"experiment:study:7"'
    api.fail = False
    resumed = Journal(path, identity)
    resumed.command(api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study")
    assert api.calls[-1][2]["headers"] == saved["headers"]
    assert len([call for call in api.calls if call[0] == "GET"]) == 1
    count = len(api.calls)
    resumed.command(api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study")
    assert len(api.calls) == count
    with pytest.raises(ValueError, match="different deployment"):
        Journal(path, {**identity, "workspace_id": "other"})


def _job_pages(total: int) -> tuple[StudyApi, list[str]]:
    api = object.__new__(StudyApi)
    api.pending_jobs = True
    seen = []

    def request(method, path, *, body=None, headers=None):
        seen.append(path)
        offset = int(path.rsplit("offset=", 1)[1])
        jobs = [
            {"id": f"job-{i}", "state": "succeeded", "failure_code": None}
            for i in range(offset, min(offset + 200, total))
        ]
        return {"jobs": jobs, "total": total}

    api.request = request
    return api, seen


def test_wait_batch_reads_every_page_of_an_admitted_batch_above_one_page():
    api, seen = _job_pages(250)
    jobs = api.wait_batch("exp", "batch", 250)
    assert len(jobs) == 250
    assert len({job["id"] for job in jobs}) == 250
    assert api.pending_jobs is False
    assert [path.rsplit("offset=", 1)[1] for path in seen] == ["0", "200"]
    assert all("batch_id=batch" in path for path in seen)


def test_wait_batch_refuses_a_batch_whose_jobs_differ_from_the_admitted_count():
    api, _ = _job_pages(250)
    with pytest.raises(RuntimeError, match="cardinality"):
        api.wait_batch("exp", "batch", 251)
    assert api.pending_jobs is True


# ---------------------------------------------------------------------------------------
# Designed studies from a studies.json sidecar
# ---------------------------------------------------------------------------------------

from app.db.adapt_demo_studies import (  # noqa: E402
    apply_clock_alignments,
    apply_study_plan,
    build_study_plan,
    load_sidecar,
    plan_clock_alignments,
    resolve_corpus_runs,
    verify_clock_alignments,
    verify_studies,
)
from app.db.corpus.studies import StudiesSidecar  # noqa: E402


def _uuid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


METRIC_IDS = {
    "product_concentration": "00000000-0000-0000-0000-00000000a001",
    "acetate_conc": "00000000-0000-0000-0000-00000000a002",
}
UNIT_IDS = {
    "g/L": "00000000-0000-0000-0000-00000000b001",
    "C": "00000000-0000-0000-0000-00000000b002",
}
RUN_IDS = {
    "demo:U01": "00000000-0000-0000-0000-00000000c001",
    "demo:U02": "00000000-0000-0000-0000-00000000c002",
    "history:X-0001": "00000000-0000-0000-0000-00000000c003",
    "camp:B01": "00000000-0000-0000-0000-00000000c004",
}


def _sidecar() -> StudiesSidecar:
    return StudiesSidecar.model_validate(
        {
            "schema_version": 1,
            "corpus_name": "alpha_studies",
            "generator_revision": "test",
            "studies": [
                {
                    "key": "demo",
                    "name": "Demo DoE",
                    "experiment_type": "process_development",
                    "program": "FP-ECP-101",
                    "objective": "Test.",
                    "factors": [
                        {
                            "name": "Temp",
                            "kind": "numeric",
                            "unit": "C",
                            "position": 1,
                            "levels": [25, 30],
                        },
                        {
                            "name": "Block",
                            "kind": "categorical",
                            "dimensionless": True,
                            "position": 2,
                            "levels": ["1"],
                        },
                    ],
                    "units": [
                        {
                            "label": "U01",
                            "position": 1,
                            "corpus_run_key": "demo:U01",
                            "sample_role": "treatment",
                            "design_role": "factorial",
                            "replicate_kind": "biological",
                            "replicate_group": "T25",
                            "block_label": "1",
                            "planned": {"Temp": 25, "Block": "1"},
                            "recorded": {"Temp": 25.2, "Block": "1"},
                            "recorded_provenance": "Simulator truth a.truth.json (demo:U01)",
                        },
                        {
                            "label": "U02",
                            "position": 2,
                            "corpus_run_key": "demo:U02",
                            "sample_role": "treatment",
                            "design_role": "factorial",
                            "replicate_kind": "biological",
                            "replicate_group": "T30",
                            "block_label": "1",
                            "planned": {"Temp": 30, "Block": "1"},
                        },
                        {
                            "label": "U03",
                            "position": 3,
                            "corpus_run_key": None,
                            "sample_role": "blank",
                            "planned": {"Temp": 30, "Block": "1"},
                            "note": "Never executed.",
                        },
                    ],
                    "references": [
                        {"corpus_run_key": "history:X-0001", "label": "Reference", "position": 1}
                    ],
                    "responses": [
                        {
                            "label": "Titer",
                            "position": 1,
                            "objective": "maximize",
                            "is_primary": True,
                            "metric_code": "product_concentration",
                            "unit": "g/L",
                            "method": "last:v1",
                        },
                        {
                            "label": "Max acetate",
                            "position": 2,
                            "objective": "within_range",
                            "range_low": 0,
                            "range_high": 2,
                            "metric_code": "acetate_conc",
                            "unit": "g/L",
                            "method": "max:v1",
                            "window": {"kind": "phase", "phase_type": "production"},
                        },
                    ],
                    "lifecycle": {"status": "active"},
                },
                {
                    "key": "camp",
                    "name": "Campaign",
                    "experiment_type": "characterization",
                    "units": [
                        {
                            "label": "B01",
                            "position": 1,
                            "corpus_run_key": "camp:B01",
                            "sample_role": "treatment",
                        },
                    ],
                    "responses": [
                        {
                            "label": "Titer",
                            "position": 1,
                            "metric_code": "product_concentration",
                            "unit": "g/L",
                            "method": "last:v1",
                            "is_primary": True,
                        },
                    ],
                    "lifecycle": {"status": "completed", "conclusion": "All batches passed."},
                },
            ],
        }
    )


class FakeStudyApi:
    """Answer the adapter's reads and record every command it sends."""

    def __init__(self, homes=None, existing_names=(), archived_names=()):
        self.calls = []
        self.pending_jobs = False
        self.homes = homes or {}
        self.existing_names = list(existing_names)
        self.archived_names = list(archived_names)
        self.status = {}
        self.created = {}
        self.base_url = "http://fake"
        self.workspace_id = "ws"
        self.principal_id = "me"
        self.aligned = set()
        self.throttle = 0

    def request(self, method, path, *, body=None, headers=None):
        self.calls.append((method, path, body, headers))
        if method == "GET":
            return self._read(path)
        if path.endswith("/clock-alignment"):
            if self.throttle:
                self.throttle -= 1
                raise RuntimeError(f"{method} {path}: HTTP 429: rate limit exceeded")
            source_id = path.split("/")[3]
            assert source_id.startswith("ts-")
            self.aligned.add(source_id)
            return {"result": {"id": source_id}}
        if path == "/api/experiments":
            experiment_id = "exp-" + body["name"].lower().replace(" ", "-")
            self.status[experiment_id] = "planned"
            self.created[body["name"]] = experiment_id
            return {"result": {"id": experiment_id}}
        if path.endswith("/runs"):
            experiment_id = path.split("/")[3]
            self.status[experiment_id] = "active"
            for binding in body["bindings"]:
                key = next(k for k, v in RUN_IDS.items() if v == binding["run_id"])
                self.homes[key] = experiment_id
        if path.endswith("/transitions"):
            self.status[path.split("/")[3]] = (
                "completed" if body["action"] == "complete" else "active"
            )
        if path.endswith("/responses/preview"):
            return {"snapshot": {"result": {"value": 4.2, "accounting": {"included": 12}}}}
        if path.endswith("/responses/recompute"):
            return {"result": {"id": "batch-1"}}
        return {"result": {"id": "receipt"}}

    def _read(self, path):
        if "/data-sources" in path:
            run_id = path.split("/")[3]
            rows = [
                {
                    "id": f"ts-{run_id}",
                    "source_kind": "timeseries",
                    "origin_provenance": "relative_frame",
                    "clock_alignment": (
                        {"kind": "run_zero"} if f"ts-{run_id}" in self.aligned else None
                    ),
                },
                {
                    "id": f"assay-{run_id}",
                    "source_kind": "assay",
                    "origin_provenance": None,
                    "clock_alignment": None,
                },
            ]
            return {"data_sources": rows, "total": len(rows)}
        if path.startswith("/api/runs/"):
            run_id = path.rsplit("/", 1)[1]
            key = next(k for k, v in RUN_IDS.items() if v == run_id)
            return {"id": run_id, "metadata": {"corpus_run_key": key}}
        if path.startswith("/api/runs"):
            return {
                "runs": [
                    {
                        "id": run_id,
                        "name": key,
                        "status": "completed",
                        "experiment_id": self.homes.get(key),
                    }
                    for key, run_id in RUN_IDS.items()
                ],
                "total": len(RUN_IDS),
            }
        if path.startswith("/api/metrics"):
            rows = [{"id": v, "code": k} for k, v in METRIC_IDS.items()]
            return {"metrics": rows, "total": len(rows)}
        if path == "/api/units":
            return [{"id": v, "symbol": k} for k, v in UNIT_IDS.items()]
        if path == "/api/experiments" or path.startswith("/api/experiments?"):
            rows = [
                {"name": name, "id": "old", "status": "planned"} for name in self.existing_names
            ]
            rows += [
                {"name": name, "id": "gone", "status": "archived"} for name in self.archived_names
            ]
            rows += [
                {"name": name, "id": experiment_id, "status": self.status[experiment_id]}
                for name, experiment_id in self.created.items()
            ]
            return {"experiments": rows, "total": len(rows)}
        experiment_id = path.split("/")[3]
        if path.endswith("/factors"):
            rows = [{"id": _uuid(f"factor-{n}"), "name": n} for n in ("Temp", "Block")]
            return {"factors": rows, "total": len(rows)}
        if path.endswith("/design-units"):
            rows = [
                {"id": _uuid(f"unit-{label}"), "label": label}
                for label in ("U01", "U02", "U03", "B01")
            ]
            return {"units": rows, "total": len(rows)}
        if path.endswith("/responses"):
            rows = [
                {"id": "resp-1", "retired_at": None, "active_spec": {"id": "spec-1"}},
                {
                    "id": "resp-2",
                    "retired_at": "2026-01-01T00:00:00Z",
                    "active_spec": {"id": "spec-old"},
                },
            ]
            return {"responses": rows, "total": len(rows)}
        return {"record_revision": "3", "status": self.status.get(experiment_id, "planned")}

    def page(self, path, key):
        page = self.request("GET", path)
        return page[key]

    def wait_batch(self, experiment_id, batch_id, expected):
        self.pending_jobs = False
        return [
            {"id": f"job-{i}", "state": "succeeded", "failure_code": None} for i in range(expected)
        ]


def test_study_plan_resolves_catalog_identities_and_keeps_unexecuted_units():
    api = FakeStudyApi()
    sidecar = _sidecar()
    runs = resolve_corpus_runs(api, sidecar)
    assert set(runs) == {"demo:U01", "demo:U02", "history:X-0001", "camp:B01"}
    catalog = {"metrics": METRIC_IDS, "units": UNIT_IDS}
    plan = build_study_plan(sidecar, runs, catalog)
    demo = plan[0]
    assert [u["label"] for u in demo["units"]] == ["U01", "U02", "U03"]
    assert demo["units"][2]["sample_role"] == "blank"
    assert [b["unit_label"] for b in demo["bindings"]] == ["U01", "U02"]
    assert demo["factors"][0] == {
        "name": "Temp",
        "kind": "numeric",
        "position": 1,
        "dimensionless": False,
        "levels": None,
        "unit_id": UNIT_IDS["C"],
    }
    assert demo["factors"][1] == {
        "name": "Block",
        "kind": "categorical",
        "position": 2,
        "dimensionless": False,
        "levels": ["1"],
    }
    kinds = [(c["unit_label"], c["kind"]) for c in demo["conditions"]]
    assert kinds.count(("U01", "recorded")) == 2 and kinds.count(("U03", "planned")) == 2
    recorded = next(c for c in demo["conditions"] if c["kind"] == "recorded")
    assert recorded["value_numeric"] == "25.2" and "a.truth.json" in recorded["provenance"]
    assert demo["references"] == [
        {"run_id": RUN_IDS["history:X-0001"], "label": "Reference", "position": 1}
    ]
    spec = demo["responses"][1]["spec"]
    assert spec["input"]["metric_id"] == METRIC_IDS["acetate_conc"]
    assert spec["output"]["unit_id"] == UNIT_IDS["g/L"]
    assert spec["selection"]["window"]["phase"]["phase_type"] == "production"
    assert demo["responses"][1]["range_high"] == "2"
    assert plan[1]["lifecycle"]["status"] == "completed"
    with pytest.raises(ValueError, match="not in this deployment's catalog"):
        build_study_plan(sidecar, runs, {"metrics": {}, "units": UNIT_IDS})
    with pytest.raises(ValueError, match="not loaded"):
        resolve_corpus_runs(
            api, StudiesSidecar.model_validate({**sidecar.model_dump(), "corpus_name": "other"})
        ) if False else _missing_run(api, sidecar)


def _missing_run(api, sidecar):
    del RUN_IDS["camp:B01"]
    try:
        resolve_corpus_runs(api, sidecar)
    finally:
        RUN_IDS["camp:B01"] = "00000000-0000-0000-0000-00000000c004"


def test_apply_study_plan_authors_units_conditions_references_responses_and_lifecycle(tmp_path):
    api = FakeStudyApi()
    sidecar = _sidecar()
    plan = build_study_plan(
        sidecar, resolve_corpus_runs(api, sidecar), {"metrics": METRIC_IDS, "units": UNIT_IDS}
    )
    journal = Journal(tmp_path / "journal.json", {"plan_digest": "d", "mode": "studies"})
    results = apply_study_plan(api, plan, journal)
    commands = [(m, p, b) for m, p, b, _ in api.calls if m != "GET"]
    demo = [
        c for c in commands if "/exp-demo-doe/" in c[1] or (c[2] or {}).get("name") == "Demo DoE"
    ]
    assert [c[1].split("/")[-1] for c in demo] == [
        "experiments",
        "factors",
        "design-units",
        "runs",
        "conditions",
        "reference-runs",
        "preview",
        "preview",
        "responses",
        "recompute",
    ]
    bind = next(c for c in demo if c[1].endswith("/runs"))[2]
    assert bind == {
        "bindings": [
            {"run_id": RUN_IDS["demo:U01"], "unit_id": _uuid("unit-U01")},
            {"run_id": RUN_IDS["demo:U02"], "unit_id": _uuid("unit-U02")},
        ]
    }
    conditions = next(c for c in demo if c[1].endswith("/conditions"))[2]["assignments"]
    assert {
        "unit_id": _uuid("unit-U03"),
        "factor_id": _uuid("factor-Temp"),
        "kind": "planned",
        "value_numeric": "30",
    } in conditions
    assert {
        "unit_id": _uuid("unit-U01"),
        "factor_id": _uuid("factor-Temp"),
        "kind": "recorded",
        "value_numeric": "25.2",
        "provenance": "Simulator truth a.truth.json (demo:U01)",
    } in conditions
    recompute = next(c for c in demo if c[1].endswith("/recompute"))[2]
    assert recompute == {
        "run_ids": [RUN_IDS["demo:U01"], RUN_IDS["demo:U02"]],
        "spec_version_ids": ["spec-1"],
    }
    camp = [c for c in commands if "/exp-campaign/" in c[1]]
    assert camp[-1][2] == {
        "action": "complete",
        "conclusion": "All batches passed.",
        "acknowledge_incomplete": False,
    }
    assert [r["status"] for r in results] == ["active", "completed"]
    assert results[0]["units"] == 3 and results[0]["runs"] == 2 and results[0]["references"] == 1
    steps = journal.data["steps"]
    assert "study:demo:reference:1" in steps and "study:camp:complete" in steps
    assert "study:demo:start" not in steps  # binding already activated the study
    assert len(journal.data["previews"]["study:demo"]) == 2
    if_match = steps["study:demo:factors"]["headers"]["If-Match"]
    assert if_match == '"experiment:exp-demo-doe:3"'
    # Replay sends no authored command again; only the session refresh before recompute.
    count = len(api.calls)
    apply_study_plan(api, plan, Journal(tmp_path / "journal.json", journal.data["identity"]))
    replayed = [c for c in api.calls[count:] if c[0] != "GET"]
    assert {c[1] for c in replayed} == {"/api/auth/refresh"}


def test_apply_study_plan_refuses_foreign_homes_and_unjournaled_existing_studies(tmp_path):
    sidecar = _sidecar()
    catalog = {"metrics": METRIC_IDS, "units": UNIT_IDS}
    api = FakeStudyApi(homes={"demo:U02": "somebody-else"})
    plan = build_study_plan(sidecar, resolve_corpus_runs(api, sidecar), catalog)
    with pytest.raises(ValueError, match="another study"):
        apply_study_plan(api, plan, Journal(tmp_path / "j1.json", {"plan_digest": "d"}))
    assert all(call[0] == "GET" for call in api.calls)
    api = FakeStudyApi(existing_names=["Demo DoE"])
    plan = build_study_plan(sidecar, resolve_corpus_runs(api, sidecar), catalog)
    with pytest.raises(ValueError, match="without this journal"):
        apply_study_plan(api, plan, Journal(tmp_path / "j2.json", {"plan_digest": "d"}))
    # An archived study with the same name is history and does not block re-authoring.
    api = FakeStudyApi(archived_names=["Demo DoE"])
    plan = build_study_plan(sidecar, resolve_corpus_runs(api, sidecar), catalog)
    results = apply_study_plan(api, plan, Journal(tmp_path / "j3.json", {"plan_digest": "d"}))
    assert [r["key"] for r in results] == ["demo", "camp"]


def test_load_sidecar_validates_the_generated_document(tmp_path):
    path = tmp_path / "studies.json"
    path.write_text(_sidecar().model_dump_json())
    assert [s.key for s in load_sidecar(path).studies] == ["demo", "camp"]
    path.write_text(
        '{"schema_version": 2, "corpus_name": "x", "generator_revision": "x", "studies": []}'
    )
    with pytest.raises(ValidationError):
        load_sidecar(path)


def _sidecar_with(edit) -> StudiesSidecar:
    document = _sidecar().model_dump()
    edit(document)
    return StudiesSidecar.model_validate(document)


def test_study_plan_refuses_a_non_finite_condition_before_any_command():
    def nan_recorded(document):
        document["studies"][0]["units"][0]["recorded"]["Temp"] = float("nan")

    sidecar = _sidecar_with(nan_recorded)
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, sidecar)
    with pytest.raises(ValueError, match="decimal strings"):
        build_study_plan(sidecar, runs, {"metrics": METRIC_IDS, "units": UNIT_IDS})
    assert all(call[0] == "GET" for call in api.calls)


def test_apply_study_plan_refuses_two_studies_binding_one_run_before_any_command(tmp_path):
    def camp_binds_demo_run(document):
        document["studies"][1]["units"][0]["corpus_run_key"] = "demo:U01"

    sidecar = _sidecar_with(camp_binds_demo_run)
    api = FakeStudyApi()
    plan = build_study_plan(
        sidecar, resolve_corpus_runs(api, sidecar), {"metrics": METRIC_IDS, "units": UNIT_IDS}
    )
    path = tmp_path / "journal.json"
    journal = Journal(path, {"plan_digest": "d", "mode": "studies"})
    with pytest.raises(ValueError, match="demo and camp both bind run"):
        apply_study_plan(api, plan, journal)
    assert all(call[0] == "GET" for call in api.calls)
    assert journal.data["steps"] == {}
    assert not path.exists()


def test_apply_study_plan_lets_studies_share_a_reference_run(tmp_path):
    def camp_references_demo_reference(document):
        document["studies"][1]["references"] = [
            {"corpus_run_key": "history:X-0001", "label": "Reference", "position": 1}
        ]

    sidecar = _sidecar_with(camp_references_demo_reference)
    api = FakeStudyApi()
    plan = build_study_plan(
        sidecar, resolve_corpus_runs(api, sidecar), {"metrics": METRIC_IDS, "units": UNIT_IDS}
    )
    results = apply_study_plan(api, plan, Journal(tmp_path / "j.json", {"plan_digest": "d"}))
    assert [r["references"] for r in results] == [1, 1]


def test_verify_studies_refuses_a_workspace_without_the_declared_experiments():
    with pytest.raises(RuntimeError, match="no experiments; the sidecar declares 2"):
        verify_studies(FakeStudyApi(), _sidecar())
    with pytest.raises(RuntimeError, match="camp: no study named 'Campaign'"):
        verify_studies(FakeStudyApi(existing_names=["Demo DoE"]), _sidecar())


def test_verify_studies_accepts_an_applied_plan_and_counts_its_bound_runs(tmp_path):
    api = FakeStudyApi()
    sidecar = _sidecar()
    plan = build_study_plan(
        sidecar, resolve_corpus_runs(api, sidecar), {"metrics": METRIC_IDS, "units": UNIT_IDS}
    )
    apply_study_plan(api, plan, Journal(tmp_path / "j.json", {"plan_digest": "d"}))
    assert verify_studies(api, sidecar) == {"demo": 2, "camp": 1}
    del api.homes["demo:U02"]
    with pytest.raises(RuntimeError, match="demo: 1 runs bound, the sidecar binds 2"):
        verify_studies(api, sidecar)


def _alignment_puts(api):
    return [c for c in api.calls if c[0] == "PUT" and c[1].endswith("/clock-alignment")]


def test_clock_alignments_are_planned_and_applied_for_relative_frame_sources_only(tmp_path):
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, _sidecar())
    declarations = plan_clock_alignments(api, runs)
    assert sorted(d["data_source_id"] for d in declarations) == sorted(
        f"ts-{run_id}" for run_id in RUN_IDS.values()
    )
    journal = Journal(tmp_path / "j.json", {"plan_digest": "d"})
    assert apply_clock_alignments(api, declarations, journal, interval_s=0) == len(RUN_IDS)
    puts = _alignment_puts(api)
    assert {c[2]["kind"] for c in puts} == {"run_zero"}
    assert len({c[3]["Idempotency-Key"] for c in puts}) == len(RUN_IDS)
    assert api.aligned == {f"ts-{run_id}" for run_id in RUN_IDS.values()}
    assert plan_clock_alignments(api, runs) == []
    assert verify_clock_alignments(api, runs) == len(RUN_IDS)


def test_a_resumed_clock_alignment_apply_declares_no_source_twice(tmp_path, monkeypatch):
    monkeypatch.setattr("app.db.adapt_demo_studies.time.sleep", lambda _: None)
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, _sidecar())
    declarations = plan_clock_alignments(api, runs)
    path = tmp_path / "j.json"
    journal = Journal(path, {"plan_digest": "d"})
    api.throttle = 1
    assert apply_clock_alignments(api, declarations[:2], journal, interval_s=0) == 2
    first = _alignment_puts(api)
    assert first[0][3] == first[1][3]
    resumed = Journal(path, {"plan_digest": "d"})
    assert apply_clock_alignments(api, declarations, resumed, interval_s=0) == len(RUN_IDS) - 2
    sources = [c[1] for c in _alignment_puts(api)[len(first) :]]
    assert len(sources) == len(set(sources)) == len(RUN_IDS) - 2
    assert not {c[1] for c in first} & set(sources)
    count = len(api.calls)
    assert apply_clock_alignments(api, declarations, resumed, interval_s=0) == 0
    assert api.calls[count:] == []


def test_verify_clock_alignments_refuses_an_unaligned_corpus_source():
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, _sidecar())
    api.aligned = {f"ts-{run_id}" for run_id in RUN_IDS.values()}
    api.aligned.discard(f"ts-{RUN_IDS['camp:B01']}")
    with pytest.raises(RuntimeError, match=f"ts-{RUN_IDS['camp:B01']}"):
        verify_clock_alignments(api, runs)
