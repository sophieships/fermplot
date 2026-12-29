"""Offline verifier for Workspace Bundle v1 ZIP archives."""

from __future__ import annotations

import io
import json
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from .workspace_bundle_csv import verify_run_csvs
from .workspace_bundle_models import (
    AUDIT_MEMBER,
    MANIFEST_MEMBER,
    REQUIRED_RUN_MEMBERS,
    WORKSPACE_BUNDLE_MAX_BYTES,
    WORKSPACE_MEMBER,
    ExperimentBundleRecord,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleManifest,
    WorkspaceBundleMember,
    WorkspaceBundleReport,
    WorkspaceMeta,
    bundle_json_schemas,
)

_STREAM_CHUNK_BYTES = 64 * 1024


class _Hasher(Protocol):
    def update(self, chunk: bytes) -> None: ...
    def hexdigest(self) -> str: ...


def _new_sha256() -> _Hasher:
    """Create a streaming SHA-256 hasher via ``app.core.digests`` (in-repo or wheel)."""
    try:
        from app.core.digests import Sha256Stream
    except ModuleNotFoundError:
        bundled = Path(__file__).with_name("_readers")
        root = bundled if bundled.is_dir() else Path(__file__).resolve().parents[3]
        sys.path.insert(0, str(root))
        try:
            from app.core.digests import Sha256Stream
        finally:
            sys.path.remove(str(root))
    return Sha256Stream()


def _unsafe_member_reason(info: zipfile.ZipInfo) -> str | None:
    name = info.filename
    if not name or name.startswith("/") or name.startswith("\\"):
        return f"unsafe archive path: {name!r}"
    if "\\" in name or "\x00" in name or ":" in name:
        return f"unsafe archive path: {name!r}"
    if info.is_dir():
        return f"unexpected directory entry: {name!r}"
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return f"symlink entry refused: {name!r}"
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return f"path traversal segment refused: {name!r}"
    return None


def _hash_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining_bytes: int,
) -> tuple[str, int]:
    digest = _new_sha256()
    size = 0
    with archive.open(info, "r") as stream:
        while chunk := stream.read(_STREAM_CHUNK_BYTES):
            size += len(chunk)
            if size > remaining_bytes:
                raise ValueError("uncompressed archive bytes exceed budget")
            digest.update(chunk)
    return digest.hexdigest(), size


def _read_bounded_bytes(
    archive: zipfile.ZipFile,
    name: str,
    *,
    max_bytes: int,
) -> bytes:
    chunks: list[bytes] = []
    size = 0
    with archive.open(name, "r") as stream:
        while chunk := stream.read(_STREAM_CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"member {name!r} exceeds budget")
            chunks.append(chunk)
    return b"".join(chunks)


def _verify_json_object(
    archive: zipfile.ZipFile,
    member: str,
    *,
    max_bytes: int,
    errors: list[str],
) -> dict[str, Any] | None:
    try:
        payload = json.loads(_read_bounded_bytes(archive, member, max_bytes=max_bytes))
    except (ValueError, UnicodeDecodeError, KeyError) as exc:
        errors.append(f"{member}: invalid JSON ({exc})")
        return None
    if not isinstance(payload, dict):
        errors.append(f"{member}: expected a JSON object")
        return None
    return payload


def _verify_json_array(
    archive: zipfile.ZipFile,
    member: str,
    *,
    max_bytes: int,
    errors: list[str],
) -> None:
    try:
        payload = json.loads(_read_bounded_bytes(archive, member, max_bytes=max_bytes))
    except (ValueError, UnicodeDecodeError, KeyError) as exc:
        errors.append(f"{member}: invalid JSON ({exc})")
        return
    if not isinstance(payload, list):
        errors.append(f"{member}: expected a JSON array")


def _verify_schemas(
    archive: zipfile.ZipFile,
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    *,
    max_bytes: int,
    errors: list[str],
) -> None:
    expected = bundle_json_schemas()
    declared: set[str] = set()
    for schema_path in manifest.schemas:
        if schema_path in declared:
            errors.append(f"duplicate manifest.schemas entry: {schema_path}")
            continue
        declared.add(schema_path)
        if schema_path not in member_names:
            errors.append(f"declared schema missing: {schema_path}")
    for required_schema in sorted(expected):
        if required_schema not in declared:
            errors.append(f"missing required schema declaration: {required_schema}")
    for name in sorted(member_names):
        if not name.startswith("schemas/"):
            continue
        if not name.endswith(".schema.json"):
            errors.append(f"unexpected schema member path: {name}")
            continue
        if name not in declared:
            errors.append(f"unlisted schema member in manifest.schemas: {name}")
        schema_doc = _verify_json_object(archive, name, max_bytes=max_bytes, errors=errors)
        if schema_doc is None:
            continue
        expected_doc = expected.get(name)
        if expected_doc is not None:
            if schema_doc != expected_doc:
                errors.append(f"{name}: embedded schema does not match generated schema")
        elif not ({"type", "$defs", "properties"} & set(schema_doc)):
            errors.append(f"{name}: missing JSON Schema keywords")


def _verify_bundle_contents(
    archive: zipfile.ZipFile,
    manifest: WorkspaceBundleManifest,
    member_names: set[str],
    manifest_map: dict[str, WorkspaceBundleMember],
    *,
    max_bytes: int,
    errors: list[str],
) -> None:
    _verify_schemas(archive, manifest, member_names, max_bytes=max_bytes, errors=errors)

    vessel_ids: set[str] = set()
    if WORKSPACE_MEMBER not in member_names:
        errors.append(f"missing required member: {WORKSPACE_MEMBER}")
    else:
        workspace_doc = _verify_json_object(
            archive, WORKSPACE_MEMBER, max_bytes=max_bytes, errors=errors
        )
        if workspace_doc is not None:
            try:
                workspace_meta = WorkspaceMeta.model_validate(workspace_doc)
            except ValidationError as exc:
                errors.append(f"{WORKSPACE_MEMBER}: schema validation failed ({exc.error_count()})")
            else:
                if workspace_meta.workspace.id != manifest.workspace.id:
                    errors.append("workspace.json workspace.id does not match manifest")
                if len(workspace_meta.vessels) != manifest.counts.vessels:
                    errors.append("workspace.json vessel count does not match manifest.counts")
                vessel_ids = {str(vessel.id) for vessel in workspace_meta.vessels}

    if manifest.export_scope == "scientific":
        if AUDIT_MEMBER in member_names:
            errors.append(f"unexpected member for scientific export: {AUDIT_MEMBER}")
        if manifest.counts.audit_events != 0:
            errors.append("scientific export must declare manifest.counts.audit_events == 0")
    elif AUDIT_MEMBER not in member_names:
        errors.append(f"missing required member: {AUDIT_MEMBER}")
    else:
        audit_count = 0
        try:
            with archive.open(AUDIT_MEMBER, "r") as raw:
                for line_no, line in enumerate(io.TextIOWrapper(raw, encoding="utf-8"), start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    record = json.loads(stripped)
                    if not isinstance(record, dict):
                        errors.append(f"{AUDIT_MEMBER}:{line_no}: expected JSON object")
                        break
                    audit_count += 1
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"{AUDIT_MEMBER}: invalid JSONL ({exc})")
        else:
            if audit_count != manifest.counts.audit_events:
                errors.append("audit.jsonl line count does not match manifest.counts.audit_events")

    experiment_ids: set[str] = set()
    for name in sorted(member_names):
        if not name.startswith("experiments/"):
            continue
        parts = name.split("/")
        if len(parts) != 3 or parts[2] != "experiment.json":
            errors.append(f"unexpected experiment member path: {name}")
            continue
        exp_dir_id = parts[1]
        exp_doc = _verify_json_object(archive, name, max_bytes=max_bytes, errors=errors)
        if exp_doc is not None:
            try:
                record = ExperimentBundleRecord.model_validate(exp_doc)
            except ValidationError as exc:
                errors.append(f"{name}: schema validation failed ({exc.error_count()})")
            else:
                if str(record.id) != exp_dir_id:
                    errors.append(f"{name}: experiment id does not match directory {exp_dir_id}")
                if record.workspace_id != manifest.workspace.id:
                    errors.append(f"{name}: workspace_id does not match manifest")
                experiment_ids.add(exp_dir_id)

    if len(experiment_ids) != manifest.counts.experiments:
        errors.append("experiment count does not match manifest.counts.experiments")

    runs_members: dict[str, set[str]] = {}
    source_count = 0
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
        if len(parts) == 4 and parts[2] == "sources":
            source_count += 1
        elif parts[2] == "superseded":
            if manifest.export_scope == "scientific":
                errors.append(f"unexpected superseded snapshot in scientific export: {name}")
            elif len(parts) != 4 or not parts[3].endswith(".jsonl.gz"):
                errors.append(f"unexpected superseded snapshot member path: {name}")

    if len(runs_members) != manifest.counts.runs:
        errors.append("run count does not match manifest.counts.runs")
    if source_count != manifest.counts.sources:
        errors.append("source member count does not match manifest.counts.sources")
    if len(manifest.omitted_sources) != manifest.counts.omitted_sources:
        errors.append("omitted_sources count does not match manifest.counts.omitted_sources")

    for run_dir_id, rel_members in sorted(runs_members.items()):
        prefix = f"runs/{run_dir_id}"
        for required in REQUIRED_RUN_MEMBERS:
            if required not in rel_members:
                errors.append(f"{prefix}: missing required member {required}")
        if "run.json" in rel_members:
            run_doc = _verify_json_object(
                archive, f"{prefix}/run.json", max_bytes=max_bytes, errors=errors
            )
            if run_doc is not None:
                if str(run_doc.get("id")) != run_dir_id:
                    errors.append(f"{prefix}/run.json: id does not match directory")
                exp_id = run_doc.get("experiment_id")
                if exp_id is not None and str(exp_id) not in experiment_ids:
                    errors.append(f"{prefix}/run.json: references unknown experiment_id {exp_id}")
                vessel_id = run_doc.get("vessel_id")
                if vessel_id is not None and str(vessel_id) not in vessel_ids:
                    errors.append(f"{prefix}/run.json: references unknown vessel_id {vessel_id}")
        if "curation_actions.json" in rel_members:
            _verify_json_array(
                archive, f"{prefix}/curation_actions.json", max_bytes=max_bytes, errors=errors
            )
        if "declarations.json" in rel_members:
            decl_doc = _verify_json_object(
                archive, f"{prefix}/declarations.json", max_bytes=max_bytes, errors=errors
            )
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
                ret_bytes = _read_bounded_bytes(archive, ret_member, max_bytes=max_bytes)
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
        verify_run_csvs(archive, prefix, rel_members, errors)

    for omitted in manifest.omitted_sources:
        if str(omitted.run_id) not in runs_members:
            errors.append(f"omitted source references unknown run_id {omitted.run_id}")


def verify_workspace_bundle(
    path: str | Path,
    *,
    max_bytes: int = WORKSPACE_BUNDLE_MAX_BYTES,
) -> WorkspaceBundleReport:
    """Verify a Workspace Bundle v1 ZIP offline without touching any database."""
    errors: list[str] = []
    try:
        archive = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        return WorkspaceBundleReport(ok=False, errors=[f"cannot open zip archive: {exc}"])

    with archive:
        infos = archive.infolist()
        seen_names: set[str] = set()
        declared_total = 0
        for info in infos:
            reason = _unsafe_member_reason(info)
            if reason is not None:
                errors.append(reason)
            if info.filename in seen_names:
                errors.append(f"duplicate archive member: {info.filename!r}")
            seen_names.add(info.filename)
            declared_total += info.file_size

        if declared_total > max_bytes:
            errors.append(f"declared uncompressed size {declared_total} exceeds budget {max_bytes}")
        if errors:
            return WorkspaceBundleReport(
                ok=False,
                member_count=len(infos),
                total_bytes=declared_total,
                errors=errors,
            )

        if MANIFEST_MEMBER not in seen_names:
            return WorkspaceBundleReport(
                ok=False,
                member_count=len(infos),
                total_bytes=declared_total,
                errors=[f"missing required member: {MANIFEST_MEMBER}"],
            )

        actual_total = 0
        actual_members: dict[str, tuple[str, int]] = {}
        try:
            manifest_bytes = _read_bounded_bytes(archive, MANIFEST_MEMBER, max_bytes=max_bytes)
            actual_total += len(manifest_bytes)
            for info in infos:
                if info.filename == MANIFEST_MEMBER:
                    continue
                digest, size = _hash_member(archive, info, remaining_bytes=max_bytes - actual_total)
                actual_total += size
                actual_members[info.filename] = (digest, size)
        except (ValueError, zipfile.BadZipFile, RuntimeError) as exc:
            return WorkspaceBundleReport(
                ok=False,
                member_count=len(infos),
                total_bytes=actual_total,
                errors=[str(exc)],
            )

        try:
            manifest_raw = json.loads(manifest_bytes)
            manifest = WorkspaceBundleManifest.model_validate(manifest_raw)
        except (ValueError, UnicodeDecodeError, ValidationError) as exc:
            return WorkspaceBundleReport(
                ok=False,
                member_count=len(infos),
                total_bytes=actual_total,
                errors=[f"invalid manifest.json: {exc}"],
            )

        manifest_map: dict[str, WorkspaceBundleMember] = {}
        for entry in manifest.members:
            if entry.path == MANIFEST_MEMBER:
                errors.append("manifest.json must not list itself in manifest.members")
                continue
            if entry.path in manifest_map:
                errors.append(f"duplicate manifest.members entry: {entry.path}")
                continue
            manifest_map[entry.path] = entry

        verified = 0
        for member_path, entry in manifest_map.items():
            actual = actual_members.get(member_path)
            if actual is None:
                errors.append(f"missing member listed in manifest: {member_path}")
                continue
            actual_sha, actual_size = actual
            if actual_size != entry.bytes:
                errors.append(
                    f"size mismatch for {member_path}: manifest={entry.bytes} actual={actual_size}"
                )
            elif actual_sha != entry.sha256:
                errors.append(f"sha256 mismatch for {member_path}")
            else:
                verified += 1

        for extra_path in sorted(set(actual_members) - set(manifest_map)):
            errors.append(f"unlisted archive member: {extra_path}")

        _verify_bundle_contents(
            archive,
            manifest,
            set(actual_members),
            manifest_map,
            max_bytes=max_bytes,
            errors=errors,
        )

        return WorkspaceBundleReport(
            ok=not errors,
            bundle_format=manifest.bundle_format,
            bundle_format_version=manifest.bundle_format_version,
            run_bundle_format_version=manifest.run_bundle_format_version,
            export_scope=manifest.export_scope,
            workspace_id=str(manifest.workspace.id),
            workspace_name=manifest.workspace.name,
            member_count=len(actual_members),
            total_bytes=actual_total,
            verified_members=verified,
            errors=errors,
        )
