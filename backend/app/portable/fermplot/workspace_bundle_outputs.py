"""Offline verification for reports, artifacts, boards, and Effects captures."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .workspace_bundle_models import (
    ArtifactBundleRecord,
    BoardBundleRecord,
    ExperimentEffectsCapturesRecord,
    ReportBundleRecord,
    WorkspaceBundleManifestBase,
)

_T = TypeVar("_T", bound=BaseModel)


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
) -> tuple[set[str], dict[str, list[str]]]:
    capture_count = 0
    all_capture_ids: set[str] = set()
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
        capture_ids: set[str] = set()
        for capture in record.captures:
            cid = str(capture.id)
            if cid in capture_ids or cid in all_capture_ids:
                errors.append(f"{name}: duplicate capture id {cid}")
            capture_ids.add(cid)
            all_capture_ids.add(cid)
            if capture.replay_manifest_ids:
                capture_replay_manifests[cid] = [str(mid) for mid in capture.replay_manifest_ids]
        for pin in record.completion_pins:
            if str(pin.capture_id) not in capture_ids:
                errors.append(f"{name}: completion pin references unknown capture {pin.capture_id}")
        for pin in record.plan_revision_pins:
            if str(pin.capture_id) not in capture_ids:
                errors.append(
                    f"{name}: plan revision pin references unknown capture {pin.capture_id}"
                )
        capture_count += len(record.captures)

    if capture_count != manifest.counts.effects_captures:
        errors.append("effects capture count does not match manifest.counts.effects_captures")
    return all_capture_ids, capture_replay_manifests


_MaterializationMeta = tuple[str, str, str, str]


def _verify_artifacts(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    all_capture_ids: set[str],
    capture_replay_manifests: dict[str, list[str]],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> tuple[set[str], dict[str, _MaterializationMeta]]:
    artifact_ids: set[str] = set()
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
        mat_ids = {m.id for m in record.materializations}
        if record.head_version_id is not None and record.head_version_id not in version_ids:
            errors.append(f"{name}: head_version_id not found in versions")
        if (
            record.head_materialization_id is not None
            and record.head_materialization_id not in mat_ids
        ):
            errors.append(f"{name}: head_materialization_id not found in materializations")
        for mat in record.materializations:
            if mat.version_id not in version_ids:
                errors.append(f"{name}: materialization {mat.id} references unknown version")
            if mat.input_manifest.id != mat.input_manifest_id:
                errors.append(f"{name}: materialization {mat.id} input_manifest_id mismatch")
            if len(mat.input_manifest.dependencies) != mat.input_manifest.edge_count:
                errors.append(f"{name}: materialization {mat.id} edge_count mismatch")
            manifest_ids.add(str(mat.input_manifest_id))
            for dep in mat.input_manifest.dependencies:
                if dep.capture_id is not None and str(dep.capture_id) not in all_capture_ids:
                    errors.append(
                        f"{name}: materialization {mat.id} references unknown capture "
                        f"{dep.capture_id}"
                    )
            mat_index[str(mat.id)] = (
                str(record.id),
                str(mat.version_id),
                str(mat.input_manifest_id),
                mat.payload_hash,
            )
        artifact_ids.add(artifact_dir_id)

    for cid, replay_ids in capture_replay_manifests.items():
        for mid in replay_ids:
            if mid not in manifest_ids:
                errors.append(f"capture {cid}: replay_manifest_id {mid} not found in artifacts")

    if len(artifact_ids) != manifest.counts.artifacts:
        errors.append("artifact count does not match manifest.counts.artifacts")
    return artifact_ids, mat_index


def _verify_boards(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    artifact_ids: set[str],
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
        for item in record.items:
            if str(item.artifact_id) not in artifact_ids:
                errors.append(f"{name}: item {item.item_key} references unknown artifact")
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
                if str(citation.cited_artifact_id) not in artifact_ids:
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


def _verify_reports(
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    board_ids: set[str],
    artifact_ids: set[str],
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
            if str(item.artifact_id) not in artifact_ids:
                errors.append(f"{name}: item {item.item_key} references unknown artifact")
            meta = mat_index.get(str(item.materialization_id))
            if meta is None or meta != (
                str(item.artifact_id),
                str(item.version_id),
                str(item.input_manifest_id),
                item.payload_hash,
            ):
                errors.append(f"{name}: item {item.item_key} references mismatched materialization")
        for citation in record.citations:
            if str(citation.cited_artifact_id) not in artifact_ids:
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
    all_capture_ids, capture_replay_manifests = _verify_effects_captures(
        manifest, member_names, experiment_ids, read_member, errors
    )
    artifact_ids, mat_index = _verify_artifacts(
        manifest, member_names, all_capture_ids, capture_replay_manifests, read_member, errors
    )
    board_ids = _verify_boards(manifest, member_names, artifact_ids, mat_index, read_member, errors)
    _verify_reports(manifest, member_names, board_ids, artifact_ids, mat_index, read_member, errors)
