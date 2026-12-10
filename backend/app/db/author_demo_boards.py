"""Author the demo workspace's artifacts and boards through authenticated commands.

Without ``--apply`` the planned content is printed and nothing is written. The lead overlay
is created before any other artifact, because the demo opens the workspace's oldest
``timeseries:v1`` artifact. A board the plan marks for publication is published as a report
right after it is created, pinning the evidence it was created with.
"""

import argparse
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

from pydantic import JsonValue

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.demo_board_plan import LEAD_RUN_BOUNDS, plan_workspace
from app.db.study_api import Journal, StudyApi

# The server's default RATE_LIMIT_DATA is 100 per minute per principal.
WRITE_INTERVAL_S = 1.0
LEAD_SLUG = "lead-overlay"


def apply_plan(
    api: StudyApi,
    plan: dict[str, Any],
    journal: Journal,
    *,
    interval_s: float = WRITE_INTERVAL_S,
) -> dict[str, dict[str, str]]:
    """Create every planned artifact, board and template board once, lead overlay first.

    Each board the plan marks for publication is published right after it is created.

    Raises:
        RuntimeError: If an older chart would stay the demo's lead, or a created artifact
            has no rendered evidence.
    """
    _refuse_older_overlay(api, plan)
    heads: dict[str, dict[str, str]] = journal.data.setdefault("heads", {})
    for artifact in plan["artifacts"]:
        slug = artifact["slug"]
        receipt = _command(
            api,
            journal,
            "artifact",
            slug,
            "/api/artifacts",
            {"spec": _cited(artifact["spec"], heads)},
            interval_s,
        )
        if slug not in heads:
            heads[slug] = _artifact_head(api, receipt["result"])
            journal.save()
    boards: dict[str, str] = {}
    for board in plan["boards"]:
        receipt = _command(
            api,
            journal,
            "board",
            board["slug"],
            "/api/boards",
            _board_body(board, heads),
            interval_s,
        )
        board_id = boards[board["slug"]] = receipt["result"]["id"]
        if board.get("publish"):
            _command(
                api,
                journal,
                "publication",
                board["slug"],
                f"/api/boards/{board_id}/publish",
                _publication_body(board, heads),
                interval_s,
                precondition=f'"board:{board_id}:{receipt["result"]["record_revision"]}"',
            )
    for template in plan["templates"]:
        receipt = _command(
            api,
            journal,
            "board",
            template["slug"],
            f"/api/templates/{template['key']}/instantiate",
            {"bindings": template["bindings"]},
            interval_s,
        )
        boards[template["slug"]] = receipt["result"]["id"]
    return {
        "artifacts": {slug: head["artifact_id"] for slug, head in heads.items()},
        "boards": boards,
    }


def _artifact_head(api: StudyApi, result: dict[str, Any]) -> dict[str, str]:
    if result["kind"] == "artifact_request":
        return _await_evidence(api, result["id"])
    artifact_id = result["id"]
    head = api.request("GET", f"/api/artifacts/{artifact_id}")["head_materialization"]
    if head is None:
        raise RuntimeError(f"Artifact {artifact_id} has no rendered evidence")
    return {
        "artifact_id": artifact_id,
        "materialization_id": head["id"],
        "version_id": head["version_id"],
    }


def _await_evidence(api: StudyApi, request_id: str) -> dict[str, str]:
    api.pending_jobs = True
    deadline = time.monotonic() + 600
    path = f"/api/artifact-materialization-requests/{request_id}"
    while True:
        request = api.request("GET", path)
        if request["state"] == "succeeded":
            api.pending_jobs = False
            return {
                "artifact_id": request["artifact_id"],
                "materialization_id": request["materialization_id"],
                "version_id": request["target_version_id"],
            }
        if request["state"] in {"failed", "cancelled"}:
            api.pending_jobs = False
            raise RuntimeError(
                f"Artifact request {request_id} {request['state']}: {request['failure_code']}"
            )
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Artifact request {request_id} still active after 600s")
        time.sleep(2)


def verify(
    api: StudyApi, plan: dict[str, Any], lead_bounds: tuple[int, int] = LEAD_RUN_BOUNDS
) -> dict[str, int | str | None]:
    """Refuse unless the workspace holds the planned content and leads with its overlay.

    Raises:
        RuntimeError: Naming every planned artifact or board that is missing or has no
            rendered evidence, and an oldest chart that is not the lead overlay.
    """
    problems = []
    artifacts = _items(api, "/api/artifacts?state=active&limit=100")
    rendered = {
        (row["kind"], row["title"])
        for row in artifacts
        if row["head_materialization_id"] is not None
    }
    for artifact in plan["artifacts"]:
        spec = artifact["spec"]
        if (spec["kind"], spec["title"]) not in rendered:
            problems.append(f"artifact {artifact['slug']}: no rendered {spec['title']!r}")
    lead = _oldest_overlay(artifacts)
    lead_title = _spec_of(plan, LEAD_SLUG)["title"]
    if lead is None or lead["title"] != lead_title:
        found = None if lead is None else lead["title"]
        problems.append(f"oldest timeseries artifact is {found!r}, not {lead_title!r}")
    elif not lead_bounds[0] <= lead["scope"]["run_count"] <= lead_bounds[1]:
        problems.append(f"lead overlay shows {lead['scope']['run_count']} runs")
    boards = _items(api, "/api/boards?state=active&limit=100")
    expected = [
        (
            board["title"],
            [
                (item["item_key"], _spec_of(plan, item["artifact"])["kind"])
                for item in board["items"]
            ],
        )
        for board in plan["boards"]
    ] + [
        (
            template["bindings"]["title"],
            [(item["item_key"], item["kind"]) for item in template["items"]],
        )
        for template in plan["templates"]
    ]
    for title, items in expected:
        placed = [
            [(item["item_key"], item["kind"]) for item in detail["items"]]
            for detail in (
                api.request("GET", f"/api/boards/{row['id']}")
                for row in boards
                if row["title"] == title
            )
        ]
        if items not in placed:
            problems.append(f"board {title!r}: found {placed}, planned {items}")
    reports = {row["title"] for row in _items(api, "/api/report-publications?limit=100")}
    for board in plan["boards"]:
        if board.get("publish") and board["title"] not in reports:
            problems.append(f"board {board['title']!r} has no published report")
    if problems:
        raise RuntimeError("Demo content differs from the plan: " + "; ".join(problems))
    return {
        "artifacts": len(plan["artifacts"]),
        "boards": len(expected),
        "lead_overlay": lead["id"] if lead is not None else None,
    }


def _command(
    api: StudyApi,
    journal: Journal,
    kind: str,
    slug: str,
    path: str,
    body: dict[str, JsonValue],
    interval_s: float,
    *,
    precondition: str | None = None,
) -> dict[str, Any]:
    step = f"{kind}:{slug}"
    sent = "receipt" in journal.data["steps"].get(step, {})
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fermplot:demo-{kind}:{slug}"))
    deadline = time.monotonic() + 120
    delay = 1.0
    while True:
        try:
            receipt = journal.command(
                api, step, "POST", path, body, idempotency_key=key, precondition=precondition
            )
            break
        except RuntimeError as exc:
            if "HTTP 429" not in str(exc) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 10.0)
    if not sent:
        if receipt["result"]["kind"] == "artifact_request":
            api.pending_jobs = True
        time.sleep(interval_s)
    return receipt


def _cited(node: JsonValue, heads: dict[str, dict[str, str]]) -> JsonValue:
    """Return a spec with each planned citation naming its artifact's saved evidence."""
    if isinstance(node, list):
        return [_cited(item, heads) for item in node]
    if not isinstance(node, dict):
        return node
    if node.get("type") == "citation":
        return {
            "type": "citation",
            "materialization_id": heads[cast(str, node["artifact"])]["materialization_id"],
            "label": node["label"],
        }
    return {key: _cited(value, heads) for key, value in node.items()}


def _board_body(board: dict[str, Any], heads: dict[str, dict[str, str]]) -> dict[str, Any]:
    shown = {item["item_key"]: heads[item["artifact"]] for item in board["items"]}
    return {
        "title": board["title"],
        "items": [
            {
                "item_key": item["item_key"],
                "artifact_id": shown[item["item_key"]]["artifact_id"],
                "layout": item["layout"],
                "citations": [
                    {
                        "evidence_item_key": cited,
                        "materialization_id": shown[cited]["materialization_id"],
                    }
                    for cited in item.get("cites", [])
                ],
            }
            for item in board["items"]
        ],
    }


def _publication_body(
    board: dict[str, Any], heads: dict[str, dict[str, str]]
) -> dict[str, JsonValue]:
    """Pin exactly what the board shows, with every review subject acknowledged."""
    placed = _board_body(board, heads)["items"]
    return {
        "title": board["title"],
        "items": [
            {
                "item_key": item["item_key"],
                "artifact_id": item["artifact_id"],
                "version_id": heads[planned["artifact"]]["version_id"],
                "materialization_id": heads[planned["artifact"]]["materialization_id"],
                "citations": item["citations"],
            }
            for item, planned in zip(placed, board["items"], strict=True)
        ],
        "acknowledgements": {
            "narrative": True,
            "sources_and_quality": True,
            "warnings": True,
            "pins": True,
        },
    }


def _items(api: StudyApi, path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = api.request("GET", path + (f"&cursor={quote(cursor)}" if cursor else ""))
        rows.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return rows


def _spec_of(plan: dict[str, Any], slug: str) -> dict[str, Any]:
    return next(artifact["spec"] for artifact in plan["artifacts"] if artifact["slug"] == slug)


def _oldest_overlay(artifacts: list[dict[str, Any]]) -> dict[str, Any] | None:
    overlays = [row for row in artifacts if row["kind"] == "timeseries:v1"]
    return min(overlays, key=lambda row: datetime.fromisoformat(row["created_at"]), default=None)


def _refuse_older_overlay(api: StudyApi, plan: dict[str, Any]) -> None:
    oldest = _oldest_overlay(_items(api, "/api/artifacts?state=active&limit=100"))
    if oldest is not None and oldest["title"] != _spec_of(plan, LEAD_SLUG)["title"]:
        raise RuntimeError(
            f"The workspace's oldest timeseries artifact is {oldest['title']!r} "
            f"({oldest['id']}); archive it so the lead overlay is the one the demo opens"
        )


def _print(value: object) -> None:
    json.dump(value, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def main() -> None:
    """Print the plan, apply it with a required restart journal, or verify it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--verify", action="store_true", help="Check the workspace against the plan; write nothing."
    )
    args = parser.parse_args()
    if args.apply and args.verify:
        parser.error("--verify takes no --apply (--apply already verifies)")
    if args.apply and args.journal is None:
        parser.error("--apply requires --journal (retain it for every restart)")
    credentials = json.loads(args.credentials.read_text())
    api = StudyApi(
        args.base_url, {key: credentials[key] for key in ("email", "password")}, args.workspace
    )
    try:
        plan = plan_workspace(api)
        if args.verify:
            _print(verify(api, plan))
            return
        _print(plan)
        if args.apply:
            identity = {
                "base_url": api.base_url,
                "workspace_id": api.workspace_id,
                "principal_id": api.principal_id,
                "plan_digest": canonical_digest(plan, ASCII_COMPACT),
            }
            _print(apply_plan(api, plan, Journal(args.journal, identity)))
            _print(verify(api, plan))
    finally:
        api.close()


if __name__ == "__main__":
    main()
