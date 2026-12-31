"""Synthetic renderer manifests and evidence derived from shared artifact payload fixtures."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid5

from app.core.digests import ARTIFACT_V1, canonical_bytes, canonical_digest, payload_digest
from app.schemas.artifacts import SeriesPayload
from app.schemas.report_publication import PublicationManifest, chart_panels, parse_manifest

FIXTURES = Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/artifact-payloads"
NAMESPACE = UUID("3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51")
FOUR_KINDS = ("timeseries-v1", "response-table-v1", "kpi-v1", "markdown-v1")
PUBLISHED_AT = datetime(2026, 9, 6, 12, 0, tzinfo=timezone.utc)
PUBLISHER = {
    "principal_id": "00000000-0000-0000-0000-000000000200",
    "principal_type": "user",
    "actor_name": "Developer",
    "credential_kind": "development",
}


def fixture_payload(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _identity(*parts: object) -> str:
    return str(uuid5(NAMESPACE, ":".join(str(part) for part in parts)))


def item(position: int, payload: dict, *, title: str, key: str | None = None, **overrides) -> dict:
    key = key or f"item-{position}"
    return {
        "position": position,
        "item_key": key,
        "artifact_id": _identity("artifact", key),
        "version_id": _identity("version", key),
        "materialization_id": _identity("materialization", key),
        "kind": payload["kind"],
        "title": title,
        "caption": None,
        "layout": {"width": "full", "page_break_before": False},
        "definition_hash": canonical_digest({"definition": key}, ARTIFACT_V1),
        "payload_hash": payload_digest(payload),
        "presentation_hash": canonical_digest({"presentation": key}, ARTIFACT_V1),
        "input_vector_hash": canonical_digest({"inputs": key}, ARTIFACT_V1),
        "payload": payload,
        "warnings": [],
        "captured_renderer_profile": "interactive-v1",
        "captured_renderer_build": "artifact-payload-1",
        "captured_at": "2026-09-06T11:00:00Z",
        **overrides,
    }


def evidence_for(items: list[dict]) -> dict:
    runs: dict[str, str] = {}
    experiments: dict[str, str] = {}
    epoch = "45"
    fingerprint = canonical_digest({"catalogue": epoch}, ARTIFACT_V1)
    for entry in items:
        payload = entry["payload"]
        if payload["kind"] == "timeseries:v1":
            epoch, fingerprint = payload["catalogue_epoch"], payload["catalog_fingerprint"]
            for pin in payload["input_revisions"]:
                runs[pin["run_id"]] = pin["data_revision"]
        elif payload["kind"] == "response_table:v1":
            matrix = payload["matrix"]
            epoch = matrix["catalogue_epoch"]
            experiments[matrix["experiment_id"]] = matrix["context_revision"]
            for row in matrix["rows"]:
                runs[row["id"]] = row["data_revision"]
        elif payload["kind"] == "kpi:v1":
            for contributor in payload["contributors"]:
                runs.setdefault(contributor["run_id"], "0")
        elif payload["kind"] == "treatment_comparison:v1":
            epoch, fingerprint = payload["catalogue_epoch"], payload["catalog_rows_fingerprint"]
            experiments[payload["experiment"]["id"]] = payload["experiment"]["context_revision"]
            for pin in payload["input_revisions"]:
                runs[pin["run_id"]] = pin["data_revision"]
    return {
        "runs": [{"run_id": run, "data_revision": rev} for run, rev in sorted(runs.items())],
        "catalogue_epoch": epoch,
        "catalog_fingerprint": fingerprint,
        "experiments": [
            {"experiment_id": exp, "context_revision": rev} for exp, rev in experiments.items()
        ],
        "conditions": [],
        "specs": [],
        "sources": [],
    }


def counts_for(items: list[dict], warnings: list[dict]) -> dict:
    series = [
        SeriesPayload.model_validate(entry["payload"])
        for entry in items
        if entry["payload"]["kind"] == "timeseries:v1"
    ]
    comparisons = [
        entry["payload"] for entry in items if entry["payload"]["kind"] == "treatment_comparison:v1"
    ]
    return {
        "items": len(items),
        "chart_panels": sum(chart_panels(payload) for payload in series)
        + sum(len(payload["display"]["panel_ids"]) for payload in comparisons),
        "retained_points": sum(payload.retained_point_count for payload in series)
        + sum(payload["retained_point_count"] for payload in comparisons),
        "payload_bytes": sum(
            len(canonical_bytes(entry["payload"], ARTIFACT_V1)) for entry in items
        ),
        "warnings": len(warnings) + sum(len(entry["warnings"]) for entry in items),
    }


def acknowledgements() -> list[dict]:
    return [
        {
            "subject": subject,
            "acknowledged_by": PUBLISHER,
            "acknowledged_at": "2026-09-06T11:30:00Z",
        }
        for subject in ("narrative", "sources_and_quality", "warnings", "pins")
    ]


def four_kind_items(copies: int = 1) -> list[dict]:
    items = []
    for copy in range(copies):
        for name in FOUR_KINDS:
            position = len(items)
            items.append(
                item(
                    position,
                    fixture_payload(name),
                    title=f"{name} {copy + 1}",
                    key=f"{name}-{copy + 1}",
                )
            )
    return items


def manifest_document(
    items: list[dict] | None = None, *, warnings: list[dict] | None = None, **overrides
) -> dict:
    items = four_kind_items() if items is None else items
    warnings = warnings or []
    document = {
        "schema_version": 1,
        "manifest_kind": "publication:v1",
        "publication_id": _identity("publication", len(items)),
        "workspace_id": "00000000-0000-0000-0000-000000000100",
        "board_id": _identity("board"),
        "board_revision": 3,
        "edition": 1,
        "title": "Titer study, edition 1",
        "items": items,
        "evidence": evidence_for(items),
        "counts": counts_for(items, warnings),
        "warnings": warnings,
        "acknowledgements": acknowledgements(),
        "authors": [PUBLISHER],
        "publisher": PUBLISHER,
        "published_at": PUBLISHED_AT.isoformat(),
        "renderer_profile": "publication-v1",
    }
    document.update(overrides)
    return document


def build_manifest(items: list[dict] | None = None, **overrides) -> PublicationManifest:
    return parse_manifest(manifest_document(items, **overrides))
