"""In-memory workspace API and test-client adapter shared by the demo board author tests."""

import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from app.core.response_objective import ResponseObjective
from app.db.study_api import StudyApi
from app.schemas.artifact_templates import TemplateRequest
from app.schemas.artifacts import ArtifactCreate
from app.schemas.boards import BoardCreate
from app.schemas.reports import ReportPublishRequest
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.starter_templates import TEMPLATES

ORIGIN = datetime(2026, 11, 1, tzinfo=timezone.utc)
GRAMS_PER_LITRE = str(uuid.uuid5(uuid.NAMESPACE_URL, "unit:g/L"))


def demo_uuid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def demo_study(
    name,
    runs,
    *,
    levels=1,
    responses=(("Titer at harvest", "product_concentration"),),
    events=("inoculation", "induction", "harvest"),
    phases=("batch", "production"),
    status="active",
    kind="planned",
    blocks=0,
    values=None,
    objective="maximize",
    target=None,
    scale=Scale.RAW,
    test_level=0.05,
    assay_codes=(),
):
    """Declare one study: its run count, distinct treatments, responses and run markers.

    Run ``i`` has treatment ``i % levels`` and primary response value ``values[i]`` in g/L
    (``None`` for a run without a current value); by default every run reads 1.0.
    """
    return dict(
        values=values or (1.0,) * runs,
        objective=objective,
        target=target,
        scale=scale,
        test_level=test_level,
        name=name,
        runs=runs,
        levels=levels,
        responses=responses,
        assay_codes=assay_codes,
        events=events,
        phases=phases,
        status=status,
        kind=kind,
        blocks=blocks,
    )


class FakeDemoApi(StudyApi):
    """Answer the author's reads from declared studies and keep what its commands create."""

    def __init__(
        self,
        studies,
        metrics=(
            "product_concentration",
            "dry_cell_weight",
            "glucose",
            "acetate_conc",
            "our",
            "methanol_conc",
        ),
    ):
        self.base_url = "http://fake"
        self.workspace_id = "ws"
        self.principal_id = "me"
        self.studies = {demo_uuid(f"study:{s['name']}"): s for s in studies}
        self.metrics = [
            {
                "id": demo_uuid(f"metric:{code}"),
                "code": code,
                "display_name": code.replace("_", " ").capitalize(),
            }
            for code in metrics
        ]
        self.run_study = {
            demo_uuid(f"run:{s['name']}:{i}"): s for s in studies for i in range(s["runs"])
        }
        self.artifacts = []
        self.boards = []
        self.publications = []
        self.receipts = {}
        self.posts = []
        self.throttle = 0

    def page(self, path, key):
        return self.request("GET", path)[key]

    def request(self, method, path, *, body=None, headers=None):
        if method == "GET":
            return self._read(path.split("?")[0])
        if path.endswith("/preview"):
            TemplateRequest.model_validate(body)
            return {"items": self._template_items(path)}
        if self.throttle:
            self.throttle -= 1
            raise RuntimeError(f"{method} {path}: HTTP 429: rate limit exceeded")
        self.posts.append(path)
        key = headers["Idempotency-Key"]
        if key not in self.receipts:
            result = {"id": self._write(path, body, headers.get("If-Match"))}
            result["kind"] = "artifact" if path == "/api/artifacts" else "board"
            self.receipts[key] = {"result": {**result, "record_revision": 1}}
        return self.receipts[key]

    def add_artifact(self, kind, title, *, rendered=True):
        artifact_id = demo_uuid(f"artifact:{len(self.artifacts)}")
        self.artifacts.append(
            {
                "id": artifact_id,
                "kind": kind,
                "title": title,
                "created_at": (ORIGIN + timedelta(seconds=len(self.artifacts))).isoformat(),
                "head_materialization_id": demo_uuid(f"evidence:{artifact_id}")
                if rendered
                else None,
                "scope": {"run_count": None},
            }
        )
        return self.artifacts[-1]

    def _write(self, path, body, if_match):
        if path.endswith("/publish"):
            request = ReportPublishRequest.model_validate(body)
            board = next(row for row in self.boards if row["id"] == path.split("/")[3])
            assert if_match == f'"board:{board["id"]}:1"'
            assert [item.item_key for item in request.items] == [
                item["item_key"] for item in board["items"]
            ]
            self.publications.append(
                {
                    "id": demo_uuid(f"publication:{len(self.publications)}"),
                    "board_id": board["id"],
                    "title": request.title,
                    "citations": {
                        item.item_key: [c.evidence_item_key for c in item.citations]
                        for item in request.items
                    },
                }
            )
            return self.publications[-1]["id"]
        if path == "/api/artifacts":
            spec = ArtifactCreate.model_validate(body).spec
            for block in body["spec"].get("blocks", []):
                for node in block.get("content", []):
                    if node["type"] == "citation":
                        assert node["materialization_id"] in self._evidence()
            row = self.add_artifact(spec.kind, spec.title)
            if spec.kind == "timeseries:v1":
                row["scope"]["run_count"] = len(spec.query.run_ids)
            return row["id"]
        if path == "/api/boards":
            board = BoardCreate.model_validate(body)
            by_id = {row["id"]: row for row in self.artifacts}
            items = []
            for item in body["items"]:
                assert by_id[item["artifact_id"]]["head_materialization_id"] is not None
                for citation in item["citations"]:
                    assert citation["materialization_id"] in self._evidence()
                items.append(
                    {"item_key": item["item_key"], "kind": by_id[item["artifact_id"]]["kind"]}
                )
            return self._add_board(board.title, items)
        bindings = TemplateRequest.model_validate(body).bindings
        items = self._template_items(path)
        for item in items:
            row = self.add_artifact(item["kind"], f"{bindings.title}: {item['item_key']}")
            if item["kind"] == "timeseries:v1":
                row["scope"]["run_count"] = len(bindings.run_ids)
        return self._add_board(bindings.title, items)

    def _template_items(self, path):
        template = next(t for t in TEMPLATES if t.key == path.split("/")[3])
        return [{"item_key": item.item_key, "kind": item.kind} for item in template.items]

    def _add_board(self, title, items):
        board_id = demo_uuid(f"board:{len(self.boards)}")
        self.boards.append({"id": board_id, "title": title, "items": items})
        return board_id

    def _evidence(self):
        return {row["head_materialization_id"] for row in self.artifacts}

    def _read(self, path):
        parts = path.split("/")
        if path == "/api/metrics":
            return {"metrics": self.metrics}
        if path == "/api/experiments":
            return {
                "experiments": [
                    {"id": study_id, "name": s["name"], "status": s["status"]}
                    for study_id, s in self.studies.items()
                ]
            }
        if path == "/api/artifacts":
            return {"items": list(reversed(self.artifacts)), "next_cursor": None}
        if path == "/api/boards":
            return {"items": list(reversed(self.boards)), "next_cursor": None}
        if path == "/api/report-publications":
            return {"items": list(reversed(self.publications)), "next_cursor": None}
        if path == "/api/units":
            return [{"id": GRAMS_PER_LITRE, "symbol": "g/L"}]
        if parts[2] == "artifacts":
            row = next(row for row in self.artifacts if row["id"] == parts[3])
            head = row["head_materialization_id"]
            return {
                "artifact": row,
                "head_materialization": {"id": head, "version_id": demo_uuid(f"version:{head}")}
                if head
                else None,
            }
        if parts[2] == "boards":
            board = next(row for row in self.boards if row["id"] == parts[3])
            return {"board": board, "items": board["items"]}
        if parts[2] == "runs":
            study = self.run_study[parts[3]]
            if parts[4] == "events":
                return {
                    "events": [
                        {"event_type": name, "event_ts_utc": ORIGIN.isoformat()}
                        for name in study["events"]
                    ]
                }
            return {"phases": [{"phase_type": name} for name in study["phases"]]}
        study = self.studies[parts[3]]
        name = study["name"]
        units = [
            {
                "id": demo_uuid(f"unit:{name}:{i}"),
                "current_run_id": demo_uuid(f"run:{name}:{i}"),
                "position": i + 1,
                "retired_at": None,
                "block_label": str(i % study["blocks"] + 1) if study["blocks"] else None,
            }
            for i in range(study["runs"])
        ]
        if parts[4] == "design-units":
            return {"units": units}
        if parts[4] == "factors":
            return {
                "factors": [
                    {
                        "id": demo_uuid(f"factor:{name}"),
                        "name": "Setpoint",
                        "position": 1,
                        "retired_at": None,
                    }
                ]
                if study["kind"]
                else []
            }
        conditions = [
            {
                "unit_id": unit["id"],
                "factor_id": demo_uuid(f"factor:{name}"),
                "kind": study["kind"],
                "value_numeric": str(index % study["levels"]),
                "value_categorical": None,
            }
            for index, unit in enumerate(units)
            if study["kind"]
        ]
        if parts[4] == "conditions":
            return {"assignments": conditions}
        responses = [
            {
                "id": demo_uuid(f"response:{name}:{label}"),
                "label": label,
                "position": position,
                "is_primary": position == 1,
                "objective": study["objective"] if position == 1 else "descriptive",
                "target_value": None if study["target"] is None else str(study["target"]),
                "retired_at": None,
                "active_spec": {
                    "metric_id": demo_uuid(f"metric:{code}"),
                    "spec": {
                        "schema_version": 1,
                        "input": {
                            "source_kind": (
                                "assay_results" if code in study["assay_codes"] else "measurements"
                            )
                        },
                    },
                },
            }
            for position, (label, code) in enumerate(study["responses"], 1)
        ]
        if parts[4] == "matrix":
            return self._matrix(study, units, conditions, responses[0]["id"])
        if parts[4] == "effects":
            return self._effects(study, units, responses[0]["id"])
        return {"responses": responses}

    def _effects(self, study, units, primary_id):
        fit = None
        outcome = "withheld"
        if all(value is not None for value in study["values"]):
            result = fit_study_effects(
                [
                    StudyUnit(
                        unit["id"],
                        unit["block_label"],
                        {"Setpoint": str(i % study["levels"])},
                        (value,),
                        True,
                    )
                    for i, (unit, value) in enumerate(zip(units, study["values"], strict=True))
                ],
                ["Setpoint"],
                study["scale"],
                test_level=study["test_level"],
                power=0.80,
                comparisons=ComparisonPlan(objective=ResponseObjective(study["objective"])),
            )
            outcome = "refused"
            if not isinstance(result, Refusal):
                assert isinstance(result, StudyEffects)
                outcome, fit = "fitted", asdict(result)
                runs = {unit["id"]: unit["current_run_id"] for unit in units}
                for unit in fit["units"]:
                    unit["run_ids"] = [runs[unit["unit_id"]]]
                fit["design_points"] = [point.model_dump() for point in result.design_points]
        return {"responses": [{"response_id": primary_id, "outcome": outcome, "fit": fit}]}

    def _matrix(self, study, units, conditions, primary_id):
        """Answer the grouped response matrix: one group per treatment and block, first seen first."""
        factor_version = demo_uuid(f"factor-version:{study['name']}")
        rows = []
        groups = {}
        for index, unit in enumerate(units):
            value = study["values"][index]
            assigned = [
                {
                    "factor_version_id": factor_version,
                    "factor_name": "Setpoint",
                    "kind": study["kind"],
                    "value_numeric": condition["value_numeric"],
                    "value_categorical": None,
                    "unit_id": GRAMS_PER_LITRE,
                }
                for condition in conditions
                if condition["unit_id"] == unit["id"]
            ]
            rows.append(
                {
                    "id": unit["current_run_id"],
                    "unit": {"block_label": unit["block_label"], "conditions": assigned},
                    "cells": [
                        {
                            "response_id": primary_id,
                            "freshness": "uncomputed" if value is None else "current",
                            "scalar": None if value is None else {"value": value},
                            "evidence": None
                            if value is None
                            else {"output_unit": {"id": GRAMS_PER_LITRE, "symbol": "g/L"}},
                        }
                    ],
                }
            )
            if study["kind"]:
                groups.setdefault((index % study["levels"], unit["block_label"]), []).append(
                    unit["current_run_id"]
                )
        return {
            "selection": {"condition_kind": study["kind"]},
            "factor_columns": [{"factor_version_id": factor_version}] if study["kind"] else [],
            "rows": rows,
            "treatment_groups": [{"run_ids": run_ids} for run_ids in groups.values()],
        }


class ClientApi:
    """Drive the test application through the calls the author makes on ``StudyApi``."""

    base_url = "http://testserver"
    page = StudyApi.page

    def __init__(self, client):
        self.client = client

    def request(self, method, path, *, body=None, headers=None):
        response = self.client.request(method, path, json=body, headers=headers)
        if not response.is_success:
            raise RuntimeError(
                f"{method} {path}: HTTP {response.status_code}: {response.text[:2000]}"
            )
        return response.json() if response.content else None
