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
    WorkspaceBundleManifest,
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
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    experiment_ids: set[str],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> None:
    capture_count = 0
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
            if cid in capture_ids:
                errors.append(f"{name}: duplicate capture id {cid}")
            capture_ids.add(cid)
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


def _verify_artifacts(
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> set[str]:
    artifact_ids: set[str] = set()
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
        artifact_ids.add(artifact_dir_id)

    if len(artifact_ids) != manifest.counts.artifacts:
        errors.append("artifact count does not match manifest.counts.artifacts")
    return artifact_ids


def _verify_boards(
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    artifact_ids: set[str],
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
            for citation in item.citations:
                if str(citation.cited_artifact_id) not in artifact_ids:
                    errors.append(f"{name}: citation references unknown artifact")
        board_ids.add(board_dir_id)

    if len(board_ids) != manifest.counts.boards:
        errors.append("board count does not match manifest.counts.boards")
    return board_ids


def _verify_reports(
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    board_ids: set[str],
    artifact_ids: set[str],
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
        for citation in record.citations:
            if str(citation.cited_artifact_id) not in artifact_ids:
                errors.append(f"{name}: citation references unknown artifact")
        report_ids.add(pub_dir_id)

    if len(report_ids) != manifest.counts.reports:
        errors.append("report count does not match manifest.counts.reports")


def verify_output_members(
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    experiment_ids: set[str],
    *,
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> None:
    """Validate effects captures, artifacts, boards, and reports in a Workspace Bundle v1."""
    _verify_effects_captures(manifest, member_names, experiment_ids, read_member, errors)
    artifact_ids = _verify_artifacts(manifest, member_names, read_member, errors)
    board_ids = _verify_boards(manifest, member_names, artifact_ids, read_member, errors)
    _verify_reports(manifest, member_names, board_ids, artifact_ids, read_member, errors)
