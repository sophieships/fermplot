"""Offline verification for reports, artifacts, boards, and Effects captures."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel, ValidationError

from ._digests import load_digests
from .workspace_bundle_models import (
    ArtifactBundleRecord,
    BoardBundleRecord,
    ExperimentEffectsCapturesRecord,
    ReportBundleRecord,
    ReportPublicationItemRecord,
    WorkspaceBundleManifestBase,
)

_T = TypeVar("_T", bound=BaseModel)
_CaptureScope = tuple[UUID, UUID]
_NARRATIVE_KIND = "markdown:v1"
_PUBLICATION_VERSION = ("publication:v1", 1)


class _PublishedItem(BaseModel):
    item_key: str
    materialization_id: UUID
    payload_hash: str
    payload: dict[str, Any]


class _PublicationItems(BaseModel):
    """The evidence a ``publication:v1`` report manifest carries."""

    items: list[_PublishedItem]


def _verify_payload(
    label: str, payload: dict[str, Any], payload_hash: str, errors: list[str]
) -> None:
    try:
        actual = load_digests().payload_digest(payload)
    except ValueError as exc:
        errors.append(f"{label} payload has no canonical digest ({exc})")
        return
    if actual != payload_hash:
        errors.append(f"{label} payload digest {actual} does not match payload_hash {payload_hash}")


def _validate_model_member(
    model_type: type[_T],
    member: str,
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> _T | None:
    try:
        raw = read_member(member)
    except (ValueError, KeyError) as exc:
        errors.append(f"{member}: unreadable ({exc})")
        return None
    try:
        return model_type.model_validate_json(raw)
    except ValidationError as exc:
        errors.append(f"{member}: schema validation failed ({exc.error_count()})")
        return None


def _verify_effects_captures(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    experiment_ids: set[str],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> tuple[dict[UUID, _CaptureScope], dict[str, list[str]]]:
    capture_count = 0
    capture_scopes: dict[UUID, _CaptureScope] = {}
    capture_replay_manifests: dict[str, list[str]] = {}
    for name in sorted(member_names):
        if not name.startswith("experiments/"):
            continue
        parts = name.split("/")
        if len(parts) != 3 or parts[2] != "effects_captures.json":
            continue
        exp_dir_id = parts[1]
        if exp_dir_id not in experiment_ids:
            errors.append(f"{name}: references unknown experiment_id {exp_dir_id}")
        record = _validate_model_member(ExperimentEffectsCapturesRecord, name, read_member, errors)
        if record is None:
            continue
        if str(record.experiment_id) != exp_dir_id:
            errors.append(f"{name}: experiment_id does not match directory {exp_dir_id}")
        if record.workspace_id != manifest.workspace.id:
            errors.append(f"{name}: workspace_id does not match manifest")
        for capture in record.captures:
            cid = str(capture.id)
            if capture.id in capture_scopes:
                errors.append(f"{name}: duplicate capture id {cid}")
            capture_scopes[capture.id] = (capture.response_id, record.experiment_id)
            if capture.replay_manifest_ids:
                capture_replay_manifests[cid] = [str(mid) for mid in capture.replay_manifest_ids]
        for label, pins in (
            ("completion pin", record.completion_pins),
            ("plan revision pin", record.plan_revision_pins),
        ):
            for pin in pins:
                response_id, experiment_id = capture_scopes.get(pin.capture_id, (None, None))
                if experiment_id != record.experiment_id:
                    errors.append(f"{name}: {label} references unknown capture {pin.capture_id}")
                elif response_id != pin.response_id:
                    errors.append(
                        f"{name}: {label} response does not match capture {pin.capture_id}"
                    )
        capture_count += len(record.captures)

    if capture_count != manifest.counts.effects_captures:
        errors.append("effects capture count does not match manifest.counts.effects_captures")
    return capture_scopes, capture_replay_manifests


_MaterializationMeta = tuple[str, str, str, str]


def _verify_artifacts(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    capture_scopes: dict[UUID, _CaptureScope],
    capture_replay_manifests: dict[str, list[str]],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> tuple[dict[str, str], dict[str, _MaterializationMeta]]:
    artifact_kinds: dict[str, str] = {}
    mat_index: dict[str, _MaterializationMeta] = {}
    manifest_ids: set[str] = set()
    for name in sorted(member_names):
        if not name.startswith("artifacts/"):
            continue
        parts = name.split("/")
        if len(parts) != 3 or parts[2] != "artifact.json":
            errors.append(f"unexpected artifact member path: {name}")
            continue
        artifact_dir_id = parts[1]
        record = _validate_model_member(ArtifactBundleRecord, name, read_member, errors)
        if record is None:
            continue
        if str(record.id) != artifact_dir_id:
            errors.append(f"{name}: artifact id does not match directory {artifact_dir_id}")
        if record.workspace_id != manifest.workspace.id:
            errors.append(f"{name}: workspace_id does not match manifest")
        if record.version_count != len(record.versions):
            errors.append(f"{name}: version_count does not match versions length")
        version_ids = {v.id for v in record.versions}
        mat_versions = {m.id: m.version_id for m in record.materializations}
        if record.head_version_id is not None and record.head_version_id not in version_ids:
            errors.append(f"{name}: head_version_id not found in versions")
        if record.head_materialization_id is not None:
            if record.head_materialization_id not in mat_versions:
                errors.append(f"{name}: head_materialization_id not found in materializations")
            elif mat_versions[record.head_materialization_id] != record.head_version_id:
                errors.append(f"{name}: head_materialization_id does not belong to head_version_id")
        for mat in record.materializations:
            if mat.version_id not in version_ids:
                errors.append(f"{name}: materialization {mat.id} references unknown version")
            if mat.input_manifest.id != mat.input_manifest_id:
                errors.append(f"{name}: materialization {mat.id} input_manifest_id mismatch")
            if len(mat.input_manifest.dependencies) != mat.input_manifest.edge_count:
                errors.append(f"{name}: materialization {mat.id} edge_count mismatch")
            _verify_payload(
                f"{name}: materialization {mat.id}", mat.payload, mat.payload_hash, errors
            )
            manifest_ids.add(str(mat.input_manifest_id))
            for dep in mat.input_manifest.dependencies:
                if dep.capture_id is None:
                    if dep.edge_kind == "effects_capture":
                        errors.append(
                            f"{name}: materialization {mat.id} Effects dependency names no capture"
                        )
                    continue
                if dep.capture_id not in capture_scopes:
                    errors.append(
                        f"{name}: materialization {mat.id} references unknown capture "
                        f"{dep.capture_id}"
                    )
                elif (dep.response_id, dep.experiment_id) != capture_scopes[dep.capture_id]:
                    errors.append(
                        f"{name}: materialization {mat.id} names another response or experiment "
                        f"than capture {dep.capture_id}"
                    )
            mat_index[str(mat.id)] = (
                str(record.id),
                str(mat.version_id),
                str(mat.input_manifest_id),
                mat.payload_hash,
            )
        artifact_kinds[artifact_dir_id] = record.kind

    for cid, replay_ids in capture_replay_manifests.items():
        for mid in replay_ids:
            if mid not in manifest_ids:
                errors.append(f"capture {cid}: replay_manifest_id {mid} not found in artifacts")

    if len(artifact_kinds) != manifest.counts.artifacts:
        errors.append("artifact count does not match manifest.counts.artifacts")
    return artifact_kinds, mat_index


def _verify_boards(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    artifact_kinds: dict[str, str],
    mat_index: dict[str, _MaterializationMeta],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> set[str]:
    board_ids: set[str] = set()
    for name in sorted(member_names):
        if not name.startswith("boards/"):
            continue
        parts = name.split("/")
        if len(parts) != 3 or parts[2] != "board.json":
            errors.append(f"unexpected board member path: {name}")
            continue
        board_dir_id = parts[1]
        record = _validate_model_member(BoardBundleRecord, name, read_member, errors)
        if record is None:
            continue
        if str(record.id) != board_dir_id:
            errors.append(f"{name}: board id does not match directory {board_dir_id}")
        if record.workspace_id != manifest.workspace.id:
            errors.append(f"{name}: workspace_id does not match manifest")
        if record.item_count != len(record.items):
            errors.append(f"{name}: item_count does not match items length")
        evidence = {
            (item.item_key, item.artifact_id)
            for item in record.items
            if artifact_kinds.get(str(item.artifact_id)) != _NARRATIVE_KIND
        }
        for item in record.items:
            if str(item.artifact_id) not in artifact_kinds:
                errors.append(f"{name}: item {item.item_key} references unknown artifact")
            pins = (item.pinned_version_id, item.pinned_materialization_id)
            if pins.count(None) != (0 if item.binding == "pinned" else 2):
                errors.append(
                    f"{name}: item {item.item_key} binding does not match its pinned identities"
                )
            if item.pinned_materialization_id is not None:
                meta = mat_index.get(str(item.pinned_materialization_id))
                if meta is None or meta[0] != str(item.artifact_id):
                    errors.append(
                        f"{name}: item {item.item_key} references unknown pinned materialization"
                    )
                elif item.pinned_version_id is not None and meta[1] != str(item.pinned_version_id):
                    errors.append(
                        f"{name}: item {item.item_key} pinned version mismatches materialization"
                    )
            for citation in item.citations:
                kinds = {
                    item.kind,
                    citation.narrative_kind,
                    artifact_kinds.get(str(item.artifact_id)),
                }
                if citation.item_id != item.id or kinds != {_NARRATIVE_KIND}:
                    errors.append(
                        f"{name}: item {item.item_key} citation does not belong to this "
                        "narrative item"
                    )
                # A citation may pin evidence older than the item now shows.
                if (citation.evidence_item_key, citation.cited_artifact_id) not in evidence:
                    errors.append(
                        f"{name}: item {item.item_key} citation does not name evidence "
                        "placed on this board"
                    )
                if str(citation.cited_artifact_id) not in artifact_kinds:
                    errors.append(f"{name}: citation references unknown artifact")
                cmeta = mat_index.get(str(citation.cited_materialization_id))
                if cmeta is None or (cmeta[0], cmeta[1], cmeta[3]) != (
                    str(citation.cited_artifact_id),
                    str(citation.cited_version_id),
                    citation.cited_payload_hash,
                ):
                    errors.append(f"{name}: citation references mismatched materialization")
        board_ids.add(board_dir_id)

    if len(board_ids) != manifest.counts.boards:
        errors.append("board count does not match manifest.counts.boards")
    return board_ids


def _verify_published_payloads(name: str, record: ReportBundleRecord, errors: list[str]) -> None:
    manifest = record.manifest
    if (manifest.get("manifest_kind"), manifest.get("schema_version")) != _PUBLICATION_VERSION:
        return
    try:
        published = _PublicationItems.model_validate(manifest)
    except ValidationError as exc:
        errors.append(f"{name}: report manifest items are invalid ({exc.error_count()})")
        return
    pins: dict[str, ReportPublicationItemRecord] = {}
    for pin in record.items:
        if pin.item_key in pins:
            errors.append(f"{name}: item {pin.item_key} is pinned more than once")
        else:
            pins[pin.item_key] = pin
    for item in published.items:
        label = f"{name}: report manifest item {item.item_key}"
        matched = pins.pop(item.item_key, None)
        if matched is None:
            errors.append(f"{label} has no pinned item")
            continue
        for field in ("materialization_id", "payload_hash"):
            if getattr(item, field) != getattr(matched, field):
                errors.append(f"{label} {field} does not match its pinned item")
        _verify_payload(label, item.payload, matched.payload_hash, errors)
    errors.extend(f"{name}: item {key} is missing from the report manifest" for key in pins)


def _verify_reports(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    board_ids: set[str],
    artifact_kinds: dict[str, str],
    mat_index: dict[str, _MaterializationMeta],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> None:
    report_ids: set[str] = set()
    for name in sorted(member_names):
        if not name.startswith("reports/"):
            continue
        parts = name.split("/")
        if len(parts) != 3 or parts[2] != "report.json":
            errors.append(f"unexpected report member path: {name}")
            continue
        pub_dir_id = parts[1]
        record = _validate_model_member(ReportBundleRecord, name, read_member, errors)
        if record is None:
            continue
        if str(record.id) != pub_dir_id:
            errors.append(f"{name}: report id does not match directory {pub_dir_id}")
        if record.workspace_id != manifest.workspace.id:
            errors.append(f"{name}: workspace_id does not match manifest")
        if record.item_count != len(record.items):
            errors.append(f"{name}: item_count does not match items length")
        if str(record.board_id) not in board_ids:
            errors.append(f"{name}: references unknown board_id {record.board_id}")
        for item in record.items:
            if str(item.artifact_id) not in artifact_kinds:
                errors.append(f"{name}: item {item.item_key} references unknown artifact")
            meta = mat_index.get(str(item.materialization_id))
            if meta is None or meta != (
                str(item.artifact_id),
                str(item.version_id),
                str(item.input_manifest_id),
                item.payload_hash,
            ):
                errors.append(f"{name}: item {item.item_key} references mismatched materialization")
        _verify_published_payloads(name, record, errors)
        narratives = {
            item.item_key
            for item in record.items
            if artifact_kinds.get(str(item.artifact_id)) == _NARRATIVE_KIND
        }
        evidence = {
            (item.item_key, item.materialization_id)
            for item in record.items
            if item.item_key not in narratives
        }
        for citation in record.citations:
            if (
                citation.narrative_item_key not in narratives
                or (citation.evidence_item_key, citation.cited_materialization_id) not in evidence
            ):
                errors.append(
                    f"{name}: citation does not name a narrative and its cited evidence "
                    "in this report"
                )
            if str(citation.cited_artifact_id) not in artifact_kinds:
                errors.append(f"{name}: citation references unknown artifact")
            cmeta = mat_index.get(str(citation.cited_materialization_id))
            if cmeta is None or (cmeta[0], cmeta[1], cmeta[3]) != (
                str(citation.cited_artifact_id),
                str(citation.cited_version_id),
                citation.cited_payload_hash,
            ):
                errors.append(f"{name}: citation references mismatched materialization")
        report_ids.add(pub_dir_id)

    if len(report_ids) != manifest.counts.reports:
        errors.append("report count does not match manifest.counts.reports")


def verify_output_members(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    experiment_ids: set[str],
    *,
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> None:
    """Validate effects captures, artifacts, boards, and reports in a Workspace Bundle."""
    capture_scopes, capture_replay_manifests = _verify_effects_captures(
        manifest, member_names, experiment_ids, read_member, errors
    )
    artifact_kinds, mat_index = _verify_artifacts(
        manifest, member_names, capture_scopes, capture_replay_manifests, read_member, errors
    )
    board_ids = _verify_boards(
        manifest, member_names, artifact_kinds, mat_index, read_member, errors
    )
    _verify_reports(
        manifest, member_names, board_ids, artifact_kinds, mat_index, read_member, errors
    )
