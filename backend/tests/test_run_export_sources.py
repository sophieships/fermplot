"""Tests for exporting durable source files and their checksums."""

import hashlib
import tempfile
from datetime import timedelta
from uuid import uuid4

import pytest

from app.db.database import ScientificReadUnavailable
from app.services import run_export
from app.services.run_export_sources import (
    MISSING_SOURCE_FILE,
    NO_DURABLE_UPLOAD,
    NO_SOURCE_PATH,
    UNSAFE_SOURCE_PATH,
)
from app.services.upload_storage import resolve_upload_path
from tests.run_export_fixtures import NOW, _manifest
from tests.run_export_fixtures import export_run as export_run

pytestmark = pytest.mark.integration


def _stored(relative_path, payload=b"time,od600\n0,0.1\n"):
    path = resolve_upload_path(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return relative_path


@pytest.mark.parametrize("checksum", [None, ""])
def test_sources_carry_stored_files_and_name_them_in_the_manifest(export_run, checksum):
    source = export_run.upload(
        "run.csv", _stored(f"{uuid4()}/run.csv", b"time,od\n0,1\n"), checksum=checksum
    )

    _, archive = export_run.bundle({"sources"})

    assert archive.read("sources/run.csv") == b"time,od\n0,1\n"
    assert _manifest(archive)["components"]["sources"] == {
        "included": True,
        "members": [
            {
                "member": "sources/run.csv",
                "filename": "run.csv",
                "data_source_id": str(source.id),
                "sheet": None,
                "source_profile": None,
                "checksum_sha256": None,
                "integrity": "unverified_source",
            }
        ],
        "omitted": [],
    }


def test_sources_report_each_reason_a_file_cannot_travel(export_run):
    expected = [
        {
            "filename": filename,
            "data_source_id": str(source.id),
            "sheet": None,
            "source_profile": None,
            "source_type": "csv_upload",
            "reason": reason,
        }
        for position, (filename, path, reason) in enumerate(
            [
                ("gone.csv", f"{uuid4()}/gone.csv", MISSING_SOURCE_FILE),
                ("nopath.csv", None, NO_SOURCE_PATH),
                ("escape.csv", "../../etc/passwd", UNSAFE_SOURCE_PATH),
                ("absolute.csv", "/missing/absolute.csv", UNSAFE_SOURCE_PATH),
            ]
        )
        for source in [
            export_run.upload(filename, path, created_at=NOW + timedelta(hours=position))
        ]
    ]
    unretained = export_run.source(created_at=NOW + timedelta(days=1))
    expected.append(
        {
            **expected[0],
            "filename": "",
            "data_source_id": str(unretained.id),
            "reason": NO_DURABLE_UPLOAD,
        }
    )

    _, archive = export_run.bundle({"sources"})

    entry = _manifest(archive)["components"]["sources"]
    assert entry["members"] == []
    assert entry["omitted"] == expected


def test_same_named_uploads_stay_distinct_and_traceable(export_run):
    for position, payload in enumerate((b"first\n", b"second\n")):
        export_run.upload(
            "run.csv",
            _stored(f"{uuid4()}/run.csv", payload),
            created_at=NOW + timedelta(hours=position),
        )

    _, archive = export_run.bundle({"sources"})

    assert archive.read("sources/run.csv") == b"first\n"
    assert archive.read("sources/run-2.csv") == b"second\n"
    members = _manifest(archive)["components"]["sources"]["members"]
    assert [entry["filename"] for entry in members] == ["run.csv", "run.csv"]


def test_source_member_names_cannot_escape_the_sources_directory(export_run):
    export_run.upload("..\\..\\evil.csv", _stored(f"{uuid4()}/evil.csv"))

    _, archive = export_run.bundle({"sources"})

    member = archive.namelist()[-1]
    assert member == "sources/.._.._evil.csv"
    tail = member.removeprefix("sources/")
    assert "/" not in tail and "\\" not in tail


@pytest.mark.parametrize("failure", ["size", "deadline", "checksum"])
def test_prepared_bundle_failure_removes_private_artifact(
    tmp_path, monkeypatch, failure, export_run
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    payload = b"a" * 8192
    checksum = hashlib.sha256(payload).hexdigest()
    if failure == "size":
        monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 4096)
        error = run_export.BundleTooLarge
    elif failure == "deadline":
        monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 0)
        error = ScientificReadUnavailable
    else:
        checksum = "0" * 64
        error = run_export.SourceChecksumMismatch
    export_run.upload("run.csv", _stored(f"{uuid4()}/run.csv", payload), checksum=checksum)

    with pytest.raises(error):
        run_export.prepare_run_bundle(
            export_run.db, export_run.actor, export_run.run, frozenset({"sources"})
        )
    assert list(tmp_path.glob("fermplot-run-*.zip")) == []


def test_source_checksum_is_verified_from_copied_bytes(export_run):
    payload = b"time,probe\n0,1\n"
    checksum = hashlib.sha256(payload).hexdigest()
    export_run.upload("run.csv", _stored(f"{uuid4()}/run.csv", payload), checksum=checksum)

    _, archive = export_run.bundle({"sources"})

    member = _manifest(archive)["components"]["sources"]["members"][0]
    assert member["integrity"] == "verified_sha256"
    assert member["checksum_sha256"] == hashlib.sha256(archive.read(member["member"])).hexdigest()
