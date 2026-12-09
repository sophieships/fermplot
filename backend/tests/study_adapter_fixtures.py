"""Designed-study sidecar and fake study API shared by the study adapter tests."""

import uuid

from app.db.corpus.studies import StudiesSidecar


def study_uuid(name: str) -> str:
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


def designed_sidecar() -> StudiesSidecar:
    return StudiesSidecar.model_validate(
        {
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
                            "replicate_kind": "independent",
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
                            "replicate_kind": "independent",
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

    def __init__(
        self, homes=None, existing_names=(), archived_names=(), extra_runs=None, run_dates=None
    ):
        self.calls = []
        self.runs = {**RUN_IDS, **(extra_runs or {})}
        self.run_dates = run_dates or {}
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
            key = next(k for k, v in self.runs.items() if v == run_id)
            return {"id": run_id, "metadata": {"corpus_run_key": key}}
        if path.startswith("/api/runs"):
            return {
                "runs": [
                    {
                        "id": run_id,
                        "name": key,
                        "status": "completed",
                        "experiment_id": self.homes.get(key),
                        **self.run_dates.get(key, {}),
                    }
                    for key, run_id in self.runs.items()
                ],
                "total": len(self.runs),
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
            rows = [{"id": study_uuid(f"factor-{n}"), "name": n} for n in ("Temp", "Block")]
            return {"factors": rows, "total": len(rows)}
        if path.endswith("/design-units"):
            rows = [
                {"id": study_uuid(f"unit-{label}"), "label": label}
                for label in ("U01", "U02", "U03", "B01")
            ]
            return {"units": rows, "total": len(rows)}
        if path.endswith("/responses"):
            rows = [
                {
                    "id": "resp-1",
                    "retired_at": None,
                    "active_spec": {"id": "spec-1", "spec": {"schema_version": 1}},
                },
                {
                    "id": "resp-2",
                    "retired_at": "2026-01-01T00:00:00Z",
                    "active_spec": {"id": "spec-old"},
                },
                {
                    "id": "resp-balance",
                    "label": "Other balance response",
                    "retired_at": None,
                    "active_spec": {"id": "spec-balance", "spec": {"schema_version": 2}},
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
