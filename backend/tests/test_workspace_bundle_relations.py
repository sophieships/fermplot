"""The offline verifier refuses saved records that each exist but do not belong together."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.core.digests import payload_digest
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from tests.test_workspace_bundle_verifier import _write_complete_outputs_bundle


def _verify_edited_outputs(path: Path, *edits: Callable[[dict[str, Any]], None]) -> list[str]:
    """Return the verifier errors after ``edits`` change the parsed output records."""

    def mutate(files: dict[str, bytes], ctx: dict[str, Any]) -> None:
        members = {
            "effects": f"experiments/{ctx['exp_id']}/effects_captures.json",
            "artifact": f"artifacts/{ctx['art_id']}/artifact.json",
            "board": f"boards/{ctx['board_id']}/board.json",
            "report": f"reports/{ctx['pub_id']}/report.json",
        }
        docs = {name: json.loads(files[member]) for name, member in members.items()}
        for edit in edits:
            edit(docs)
        for name, member in members.items():
            files[member] = json.dumps(docs[name]).encode()

    return verify_workspace_bundle(_write_complete_outputs_bundle(path, mutate_files=mutate)).errors


def _publish_second_version(docs: dict[str, Any]) -> None:
    artifact = docs["artifact"]
    version = copy.deepcopy(artifact["versions"][0])
    version.update(id=str(uuid4()), version_number=2)
    evidence = copy.deepcopy(artifact["materializations"][0])
    payload = {**evidence["payload"], "model_version": 49}
    evidence.update(
        id=str(uuid4()),
        version_id=version["id"],
        payload=payload,
        payload_hash=payload_digest(payload),
    )
    artifact["versions"].append(version)
    artifact["materializations"].append(evidence)
    artifact.update(
        version_count=2, head_version_id=version["id"], head_materialization_id=evidence["id"]
    )


def _pin_board_to_head(docs: dict[str, Any]) -> None:
    docs["board"]["items"][0].update(
        pinned_version_id=docs["artifact"]["head_version_id"],
        pinned_materialization_id=docs["artifact"]["head_materialization_id"],
    )


def _follow_head_on_board(docs: dict[str, Any]) -> None:
    docs["board"]["items"][0].update(
        binding="current", pinned_version_id=None, pinned_materialization_id=None
    )


def _place_effects_twice(docs: dict[str, Any]) -> None:
    for name in ("board", "report"):
        items = docs[name]["items"]
        items.append({**items[0], "item_key": "effects-2"})
        docs[name]["item_count"] = len(items)
    docs["board"]["items"][2].update(id=str(uuid4()), position=3)
    docs["report"]["items"][2]["ordinal"] = 2
    published = docs["report"]["manifest"]["items"]
    published.append({**published[0], "item_key": "effects-2"})


def _cite_second_placement(docs: dict[str, Any]) -> None:
    _place_effects_twice(docs)
    docs["board"]["items"][1]["citations"][0]["evidence_item_key"] = "effects-2"
    docs["report"]["citations"][0]["evidence_item_key"] = "effects-2"


def _set(*path: str | int, value: Any) -> Callable[[dict[str, Any]], None]:
    def edit(docs: dict[str, Any]) -> None:
        target: Any = docs
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return edit


@pytest.mark.parametrize(
    "edits",
    [
        pytest.param([], id="citations-older-than-head"),
        pytest.param([_pin_board_to_head], id="board-citation-older-than-pin"),
        pytest.param([_follow_head_on_board], id="board-citation-older-than-current-item"),
        pytest.param(
            [_set("artifact", "head_materialization_id", value=None)], id="unmaterialized-head"
        ),
        pytest.param([_cite_second_placement], id="citation-of-second-placement"),
    ],
)
def test_legal_evidence_history_passes_verification(tmp_path, edits):
    assert _verify_edited_outputs(tmp_path / "bundle.zip", _publish_second_version, *edits) == []


HEAD_ERROR = "head_materialization_id does not belong to head_version_id"
BINDING_ERROR = "item effects binding does not match its pinned identities"
BOARD_CITATION_ERROR = "item notes citation does not name evidence placed on this board"
REPORT_CITATION_ERROR = "citation does not name a narrative and its cited evidence in this report"
BOARD_CITATION = ("board", "items", 1, "citations", 0)
REPORT_CITATION = ("report", "citations", 0)
DEPENDENCY = ("artifact", "materializations", 0, "input_manifest", "dependencies", 0)


def _head_keeps_old_evidence(docs: dict[str, Any]) -> None:
    docs["artifact"]["head_materialization_id"] = docs["artifact"]["materializations"][0]["id"]


def _narrative_cites_itself(citation: dict[str, Any], docs: dict[str, Any]) -> None:
    narrative = docs["report"]["items"][1]
    citation.update(
        evidence_item_key="notes",
        cited_artifact_id=narrative["artifact_id"],
        cited_version_id=narrative["version_id"],
        cited_materialization_id=narrative["materialization_id"],
        cited_payload_hash=narrative["payload_hash"],
    )


def _board_narrative_cites_itself(docs: dict[str, Any]) -> None:
    _narrative_cites_itself(docs["board"]["items"][1]["citations"][0], docs)


def _report_narrative_cites_itself(docs: dict[str, Any]) -> None:
    _narrative_cites_itself(docs["report"]["citations"][0], docs)


def _effects_artifact_owns_board_citation(docs: dict[str, Any]) -> None:
    effects, notes = docs["board"]["items"]
    effects.update(kind="markdown:v1", citations=notes["citations"])
    effects["citations"][0]["item_id"] = effects["id"]
    notes["citations"] = []


def _effects_artifact_owns_report_citation(docs: dict[str, Any]) -> None:
    _place_effects_twice(docs)
    docs["report"]["items"][2]["kind"] = "markdown:v1"
    docs["report"]["citations"][0]["narrative_item_key"] = "effects-2"


def _report_item_moves_past_citation(docs: dict[str, Any]) -> None:
    head = docs["artifact"]["materializations"][1]
    docs["report"]["items"][0].update(
        materialization_id=head["id"],
        version_id=head["version_id"],
        payload_hash=head["payload_hash"],
    )
    docs["report"]["manifest"]["items"][0].update(
        materialization_id=head["id"], payload_hash=head["payload_hash"], payload=head["payload"]
    )


@pytest.mark.parametrize(
    ("edit", "error"),
    [
        pytest.param(_head_keeps_old_evidence, HEAD_ERROR, id="head-with-old-evidence"),
        pytest.param(
            _set("artifact", "head_version_id", value=None), HEAD_ERROR, id="head-without-version"
        ),
        pytest.param(
            _set("board", "items", 0, "pinned_version_id", value=None),
            BINDING_ERROR,
            id="pin-without-version",
        ),
        pytest.param(
            _set("board", "items", 0, "pinned_materialization_id", value=None),
            BINDING_ERROR,
            id="pin-without-evidence",
        ),
        pytest.param(
            _set("board", "items", 0, "binding", value="current"),
            BINDING_ERROR,
            id="current-item-with-pin",
        ),
        pytest.param(
            _set("board", "items", 1, "binding", value="pinned"),
            "item notes binding does not match its pinned identities",
            id="pinned-item-without-pin",
        ),
        pytest.param(
            _set(*BOARD_CITATION, "evidence_item_key", value="absent"),
            BOARD_CITATION_ERROR,
            id="board-citation-absent-evidence",
        ),
        pytest.param(
            _board_narrative_cites_itself, BOARD_CITATION_ERROR, id="board-narrative-cites-itself"
        ),
        pytest.param(
            _effects_artifact_owns_board_citation,
            "item effects citation does not belong to this narrative item",
            id="board-citation-of-effects-artifact",
        ),
        pytest.param(
            _set(*BOARD_CITATION, "item_id", value=str(uuid4())),
            "item notes citation does not belong to this narrative item",
            id="board-citation-other-owner",
        ),
        pytest.param(
            _set(*BOARD_CITATION, "narrative_kind", value="effects:v1"),
            "item notes citation does not belong to this narrative item",
            id="board-citation-other-kind",
        ),
        pytest.param(
            _set(*REPORT_CITATION, "evidence_item_key", value="absent"),
            REPORT_CITATION_ERROR,
            id="report-citation-absent-evidence",
        ),
        pytest.param(
            _set(*REPORT_CITATION, "narrative_item_key", value="absent"),
            REPORT_CITATION_ERROR,
            id="report-citation-absent-narrative",
        ),
        pytest.param(
            _report_narrative_cites_itself,
            REPORT_CITATION_ERROR,
            id="report-narrative-cites-itself",
        ),
        pytest.param(
            _effects_artifact_owns_report_citation,
            REPORT_CITATION_ERROR,
            id="report-citation-of-effects-artifact",
        ),
        pytest.param(
            _report_item_moves_past_citation,
            REPORT_CITATION_ERROR,
            id="report-citation-other-evidence",
        ),
        pytest.param(
            _set("effects", "completion_pins", 0, "response_id", value=str(uuid4())),
            "completion pin response does not match capture",
            id="completion-pin-other-response",
        ),
        pytest.param(
            _set("effects", "plan_revision_pins", 0, "response_id", value=str(uuid4())),
            "plan revision pin response does not match capture",
            id="plan-pin-other-response",
        ),
        pytest.param(
            _set(*DEPENDENCY, "capture_id", value=None),
            "Effects dependency names no capture",
            id="dependency-without-capture",
        ),
        pytest.param(
            _set(*DEPENDENCY, "response_id", value=str(uuid4())),
            "names another response or experiment than capture",
            id="dependency-other-response",
        ),
        pytest.param(
            _set(*DEPENDENCY, "experiment_id", value=str(uuid4())),
            "names another response or experiment than capture",
            id="dependency-other-experiment",
        ),
    ],
)
def test_records_that_exist_but_do_not_belong_together_fail(tmp_path, edit, error):
    errors = _verify_edited_outputs(tmp_path / "bundle.zip", _publish_second_version, edit)

    assert len(errors) == 1, errors
    assert error in errors[0]


def test_board_citation_must_name_the_item_that_shows_its_artifact(tmp_path):
    errors = _verify_edited_outputs(
        tmp_path / "bundle.zip",
        _follow_head_on_board,
        _set("board", "items", 0, "artifact_id", value=str(uuid4())),
    )

    assert len(errors) == 2, errors
    assert "item effects references unknown artifact" in errors[0]
    assert BOARD_CITATION_ERROR in errors[1]


EVIDENCE = ("artifact", "materializations", 0)
PUBLISHED = ("report", "manifest", "items")


def _declare_edited_payload(docs: dict[str, Any]) -> None:
    """Edit an artifact payload and every hash of it, but not the payload the report froze."""
    evidence = docs["artifact"]["materializations"][0]
    evidence["payload"]["model_version"] = 47
    evidence["payload_hash"] = payload_digest(evidence["payload"])
    docs["report"]["items"][0]["payload_hash"] = evidence["payload_hash"]
    docs["report"]["manifest"]["items"][0]["payload_hash"] = evidence["payload_hash"]
    docs["report"]["citations"][0]["cited_payload_hash"] = evidence["payload_hash"]
    docs["board"]["items"][1]["citations"][0]["cited_payload_hash"] = evidence["payload_hash"]


def _pin_other_evidence_under_same_key(docs: dict[str, Any]) -> None:
    _publish_second_version(docs)
    head = docs["artifact"]["materializations"][1]
    items = docs["report"]["items"]
    items.append(
        {
            **items[0],
            "ordinal": 2,
            "materialization_id": head["id"],
            "version_id": head["version_id"],
            "payload_hash": head["payload_hash"],
        }
    )
    docs["report"]["item_count"] = len(items)


def _publish_item_twice(docs: dict[str, Any]) -> None:
    items = docs["report"]["manifest"]["items"]
    items.append({**items[0], "payload": {"kind": "effects:v1"}})


@pytest.mark.parametrize(
    ("edit", "error"),
    [
        pytest.param(
            _set(*EVIDENCE, "payload", "model_version", value=47),
            "does not match payload_hash",
            id="artifact-payload-edited",
        ),
        pytest.param(
            _set(*EVIDENCE, "payload", "estimates", value=[float("nan")]),
            "payload has no canonical digest",
            id="artifact-payload-not-finite",
        ),
        pytest.param(
            _set(*PUBLISHED, 0, "payload", "model_version", value=47),
            "report manifest item effects payload digest",
            id="report-payload-edited",
        ),
        pytest.param(
            _declare_edited_payload,
            "report manifest item effects payload digest",
            id="report-payload-differs-from-pinned-artifact",
        ),
        pytest.param(
            lambda docs: docs["report"]["manifest"]["items"].pop(),
            "item notes is missing from the report manifest",
            id="report-payload-missing",
        ),
        pytest.param(
            _pin_other_evidence_under_same_key,
            "item effects is pinned more than once",
            id="report-key-pinned-twice",
        ),
        pytest.param(
            _publish_item_twice,
            "report manifest item effects has no pinned item",
            id="report-payload-without-pin",
        ),
        pytest.param(
            _set(*PUBLISHED, value=None),
            "report manifest items are invalid",
            id="report-payloads-unreadable",
        ),
    ],
)
def test_payload_that_is_not_the_recorded_evidence_fails(tmp_path, edit, error):
    errors = _verify_edited_outputs(tmp_path / "bundle.zip", edit)

    assert len(errors) == 1, errors
    assert error in errors[0]


def test_report_manifest_keeping_the_pins_of_older_evidence_fails(tmp_path):
    def publish_newer_payload(docs: dict[str, Any]) -> None:
        published = docs["report"]["manifest"]["items"][0]
        older = {key: published[key] for key in ("materialization_id", "payload_hash")}
        _report_item_moves_past_citation(docs)
        docs["report"]["citations"] = []
        published.update(older)

    errors = _verify_edited_outputs(
        tmp_path / "bundle.zip", _publish_second_version, publish_newer_payload
    )

    assert len(errors) == 2, errors
    assert "effects materialization_id does not match its pinned item" in errors[0]
    assert "effects payload_hash does not match its pinned item" in errors[1]


def test_payloads_of_an_unknown_report_manifest_version_are_not_judged(tmp_path):
    errors = _verify_edited_outputs(
        tmp_path / "bundle.zip",
        _set("report", "manifest", value={"schema_version": 2, "manifest_kind": "publication:v2"}),
    )

    assert errors == []
