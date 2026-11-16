"""In-memory workspace API and test-client adapter shared by the demo board author tests."""

import uuid
from datetime import datetime, timedelta, timezone

from app.db.study_api import StudyApi
from app.schemas.artifact_templates import TemplateRequest
from app.schemas.artifacts import ArtifactCreate
from app.schemas.boards import BoardCreate
from app.services.artifact_templates import TEMPLATES

ORIGIN = datetime(2026, 11, 1, tzinfo=timezone.utc)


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
):
    """Declare one study: its run count, distinct treatments, responses and run markers."""
    return dict(
        name=name,
        runs=runs,
        levels=levels,
        responses=responses,
        events=events,
        phases=phases,
        status=status,
        kind=kind,
        blocks=blocks,
    )


class FakeDemoApi:
    """Answer the author's reads from declared studies and keep what its commands create."""

    def __init__(
        self,
        studies,
        metrics=("product_concentration", "dry_cell_weight", "glucose", "acetate_conc", "our"),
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
        self.receipts = {}
        self.posts = []
        self.throttle = 0

    def page(self, path, key):
        return self.request("GET", path)[key]

    def request(self, method, path, *, body=None, headers=None):
        if method == "GET":
            return self._read(path.split("?")[0])
        if self.throttle:
            self.throttle -= 1
            raise RuntimeError(f"{method} {path}: HTTP 429: rate limit exceeded")
        self.posts.append(path)
        key = headers["Idempotency-Key"]
        if key not in self.receipts:
            self.receipts[key] = {"result": {"id": self._write(path, body)}}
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

    def _write(self, path, body):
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
        template = next(t for t in TEMPLATES if t.key == path.split("/")[3])
        bindings = TemplateRequest.model_validate(body).bindings
        items = []
        for item in template.items:
            row = self.add_artifact(item.kind, f"{bindings.title}: {item.item_key}")
            if item.kind == "timeseries:v1":
                row["scope"]["run_count"] = len(bindings.run_ids)
            items.append({"item_key": item.item_key, "kind": item.kind})
        return self._add_board(bindings.title, items)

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
        if parts[2] == "artifacts":
            row = next(row for row in self.artifacts if row["id"] == parts[3])
            head = row["head_materialization_id"]
            return {"artifact": row, "head_materialization": {"id": head} if head else None}
        if parts[2] == "boards":
            board = next(row for row in self.boards if row["id"] == parts[3])
            return {"board": board, "items": board["items"]}
        if parts[2] == "templates":
            template = next(t for t in TEMPLATES if t.key == parts[3])
            return {
                "key": template.key,
                "items": [{"item_key": i.item_key, "kind": i.kind} for i in template.items],
            }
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
        if parts[4] == "conditions":
            return {
                "assignments": [
                    {
                        "unit_id": unit["id"],
                        "factor_id": demo_uuid(f"factor:{name}"),
                        "kind": study["kind"],
                        "value_numeric": str(index % study["levels"]),
                        "value_categorical": None,
                    }
                    for index, unit in enumerate(units)
                ]
                if study["kind"]
                else []
            }
        return {
            "responses": [
                {
                    "id": demo_uuid(f"response:{name}:{label}"),
                    "label": label,
                    "position": position,
                    "is_primary": position == 1,
                    "objective": "maximize",
                    "retired_at": None,
                    "active_spec": {"metric_id": demo_uuid(f"metric:{code}")},
                }
                for position, (label, code) in enumerate(study["responses"], 1)
            ]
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
