"""Run-directory verification stage for Workspace Bundle archives."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from .workspace_bundle_csv import verify_run_csvs
from .workspace_bundle_models import (
    REQUIRED_RUN_MEMBERS,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleManifestBase,
    WorkspaceBundleMember,
)


def _read_json_object(
    read_member: Callable[[str], bytes],
    member: str,
    errors: list[str],
) -> dict[str, Any] | None:
    try:
        payload = json.loads(read_member(member))
    except (ValueError, UnicodeDecodeError, KeyError) as exc:
        errors.append(f"{member}: invalid JSON ({exc})")
        return None
    if not isinstance(payload, dict):
        errors.append(f"{member}: expected a JSON object")
        return None
    return payload


def _verify_json_array(
    read_member: Callable[[str], bytes],
    member: str,
    errors: list[str],
) -> None:
    try:
        payload = json.loads(read_member(member))
    except (ValueError, UnicodeDecodeError, KeyError) as exc:
        errors.append(f"{member}: invalid JSON ({exc})")
        return
    if not isinstance(payload, list):
        errors.append(f"{member}: expected a JSON array")


def verify_run_members(
    archive: zipfile.ZipFile,
    manifest: WorkspaceBundleManifestBase,
    member_names: set[str],
    manifest_map: dict[str, WorkspaceBundleMember],
    experiment_ids: set[str],
    vessel_ids: set[str],
    *,
    read_member: Callable[[str], bytes],
    errors: list[str],
) -> None:
    """Verify per-run members, metadata references, declarations, retained results, and CSVs."""
    runs_members: dict[str, set[str]] = {}
    source_members: set[str] = set()
    for name in sorted(member_names):
        if not name.startswith("runs/"):
            continue
        parts = name.split("/")
        if len(parts) < 3:
            errors.append(f"unexpected run member path: {name}")
            continue
        run_dir_id = parts[1]
        rel = "/".join(parts[2:])
        runs_members.setdefault(run_dir_id, set()).add(rel)
        if parts[2] == "sources":
            if len(parts) != 4:
                errors.append(f"unexpected source member path: {name}")
            else:
                source_members.add(name)
        elif parts[2] == "superseded":
            if manifest.export_scope == "scientific":
                errors.append(f"unexpected superseded snapshot in scientific export: {name}")
            elif len(parts) != 4 or not parts[3].endswith(".jsonl.gz"):
                errors.append(f"unexpected superseded snapshot member path: {name}")

    if len(runs_members) != manifest.counts.runs:
        errors.append("run count does not match manifest.counts.runs")
    if len(source_members) != manifest.counts.sources:
        errors.append("source member count does not match manifest.counts.sources")
    if len(manifest.included_sources) != manifest.counts.sources:
        errors.append("included_sources count does not match manifest.counts.sources")
    if len(manifest.omitted_sources) != manifest.counts.omitted_sources:
        errors.append("omitted_sources count does not match manifest.counts.omitted_sources")

    total_samples = 0

    for run_dir_id, rel_members in sorted(runs_members.items()):
        prefix = f"runs/{run_dir_id}"
        for required in REQUIRED_RUN_MEMBERS:
            if required not in rel_members:
                errors.append(f"{prefix}: missing required member {required}")
        if "run.json" in rel_members:
            run_doc = _read_json_object(read_member, f"{prefix}/run.json", errors)
            if run_doc is not None:
                if str(run_doc.get("id")) != run_dir_id:
                    errors.append(f"{prefix}/run.json: id does not match directory")
                links = run_doc.get("seed_links", [])
                if not isinstance(links, list):
                    errors.append(f"{prefix}/run.json: expected an array of seed links")
                else:
                    for link in links:
                        if not isinstance(link, dict):
                            errors.append(f"{prefix}/run.json: invalid seed link")
                            continue
                        source, target = link.get("source_run_id"), link.get("run_id")
                        if str(target) not in runs_members or (
                            source is not None and str(source) not in runs_members
                        ):
                            errors.append(f"{prefix}/run.json: seed link references unknown run")
                        if run_dir_id not in (source, target) or (
                            source is None and not link.get("bank")
                        ):
                            errors.append(f"{prefix}/run.json: invalid seed link endpoints")
                exp_id = run_doc.get("experiment_id")
                if exp_id is not None and str(exp_id) not in experiment_ids:
                    errors.append(f"{prefix}/run.json: references unknown experiment_id {exp_id}")
                vessel_id = run_doc.get("vessel_id")
                if vessel_id is not None and str(vessel_id) not in vessel_ids:
                    errors.append(f"{prefix}/run.json: references unknown vessel_id {vessel_id}")
        if "curation_actions.json" in rel_members:
            _verify_json_array(read_member, f"{prefix}/curation_actions.json", errors)
        if "declarations.json" in rel_members:
            decl_doc = _read_json_object(read_member, f"{prefix}/declarations.json", errors)
            if decl_doc is not None:
                try:
                    decl = RunDeclarationsRecord.model_validate(decl_doc)
                except ValidationError as exc:
                    errors.append(
                        f"{prefix}/declarations.json: schema validation failed "
                        f"({exc.error_count()})"
                    )
                else:
                    if str(decl.run_id) != run_dir_id:
                        errors.append(f"{prefix}/declarations.json: run_id mismatch")
        if "retained_results.json" in rel_members:
            ret_member = f"{prefix}/retained_results.json"
            try:
                ret_bytes = read_member(ret_member)
            except (ValueError, KeyError) as exc:
                errors.append(f"{ret_member}: unreadable ({exc})")
            else:
                try:
                    retained = RunRetainedResultsRecord.model_validate_json(ret_bytes)
                except ValidationError as exc:
                    errors.append(f"{ret_member}: schema validation failed ({exc.error_count()})")
                else:
                    if str(retained.run_id) != run_dir_id:
                        errors.append(f"{ret_member}: run_id mismatch")
                    for entry in retained.reprocessing_lineage:
                        snapshot = entry.get("snapshot") if isinstance(entry, dict) else None
                        if not isinstance(snapshot, dict):
                            continue
                        bundled = snapshot.get("bundled_member")
                        if not isinstance(bundled, str):
                            continue
                        if not bundled.startswith(f"{prefix}/superseded/"):
                            errors.append(f"{ret_member}: invalid bundled_member {bundled!r}")
                            continue
                        member_entry = manifest_map.get(bundled)
                        if member_entry is None:
                            errors.append(f"{ret_member}: missing bundled snapshot {bundled}")
                            continue
                        if snapshot.get("sha256") != member_entry.sha256:
                            errors.append(f"{ret_member}: snapshot sha256 mismatch for {bundled}")
                        if snapshot.get("bytes") != member_entry.bytes:
                            errors.append(f"{ret_member}: snapshot size mismatch for {bundled}")
        total_samples += verify_run_csvs(
            archive,
            prefix,
            rel_members,
            errors,
            run_bundle_format_version=manifest.run_bundle_format_version,
        )

    if total_samples != manifest.counts.samples:
        errors.append("sample count does not match manifest.counts.samples")

    seen_included_members: set[str] = set()
    seen_data_source_ids: set[str] = set()
    for included in manifest.included_sources:
        if str(included.run_id) not in runs_members:
            errors.append(f"included source references unknown run_id {included.run_id}")
        expected_prefix = f"runs/{included.run_id}/sources/"
        if not included.member.startswith(expected_prefix):
            errors.append(
                f"included source member {included.member!r} does not match run {included.run_id}"
            )
        if included.member in seen_included_members:
            errors.append(f"duplicate included source member: {included.member}")
        seen_included_members.add(included.member)
        source_id = str(included.data_source_id)
        if source_id in seen_data_source_ids:
            errors.append(f"duplicate data_source_id in source manifest: {source_id}")
        seen_data_source_ids.add(source_id)
        if (included.integrity == "verified_sha256") != (included.checksum_sha256 is not None):
            errors.append(f"included source integrity/checksum mismatch for {included.member}")
        member_entry = manifest_map.get(included.member)
        if member_entry is None:
            errors.append(f"included source references missing archive member: {included.member}")
        elif (
            included.checksum_sha256 is not None and included.checksum_sha256 != member_entry.sha256
        ):
            errors.append(f"included source checksum_sha256 mismatch for {included.member}")
    for unlisted_source in sorted(source_members - seen_included_members):
        errors.append(f"source member missing from manifest.included_sources: {unlisted_source}")

    for omitted in manifest.omitted_sources:
        if str(omitted.run_id) not in runs_members:
            errors.append(f"omitted source references unknown run_id {omitted.run_id}")
        source_id = str(omitted.data_source_id)
        if source_id in seen_data_source_ids:
            errors.append(f"duplicate data_source_id in source manifest: {source_id}")
        seen_data_source_ids.add(source_id)
