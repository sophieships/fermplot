"""Tests for exporting durable source files and their checksums."""

import hashlib
import tempfile
from types import SimpleNamespace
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
from tests.run_export_fixtures import (
    NOW,
    FakeExportDB,
    _bundle,
    _manifest,
    export_run,
)
from tests.run_export_fixtures import (
    stub_run_export_catalog as stub_run_export_catalog,
)


def _data_source(source_type="csv_upload"):
    return SimpleNamespace(
        id=uuid4(),
        source_type=source_type,
        created_at=NOW,
        checksum=None,
        source_profile_revision_id=None,
    )


def _upload(filename, file_path):
    return SimpleNamespace(id=uuid4(), filename=filename, file_path=file_path, created_at=NOW)


def _stored(relative_path, payload=b"time,od600\n0,0.1\n"):

    path = resolve_upload_path(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


@pytest.mark.parametrize("checksum", [None, ""])
def test_sources_carry_stored_files_and_name_them_in_the_manifest(principal_factory, checksum):
    data_source_id = str(uuid4())
    stored = _stored(f"{data_source_id}/run.csv")
    run = export_run()
    data_source = _data_source()
    data_source.checksum = checksum
    db = FakeExportDB(
        data_source_uploads=[
            (data_source, _upload("run.csv", f"{data_source_id}/run.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    assert archive.read("sources/run.csv") == stored.read_bytes()
    assert _manifest(archive)["components"]["sources"] == {
        "included": True,
        "members": [
            {
                "member": "sources/run.csv",
                "filename": "run.csv",
                "data_source_id": str(data_source.id),
                "sheet": None,
                "source_profile": None,
                "checksum_sha256": None,
                "integrity": "unverified_source",
            }
        ],
        "omitted": [],
    }


@pytest.mark.parametrize(
    ("upload", "reason"),
    [
        (_upload("gone.csv", f"{uuid4()}/gone.csv"), MISSING_SOURCE_FILE),
        (_upload("nopath.csv", None), NO_SOURCE_PATH),
        (_upload("escape.csv", "../../etc/passwd"), UNSAFE_SOURCE_PATH),
        (_upload("absolute.csv", "/missing/absolute.csv"), UNSAFE_SOURCE_PATH),
        (None, NO_DURABLE_UPLOAD),
    ],
)
def test_sources_report_each_reason_a_file_cannot_travel(upload, reason, principal_factory):
    run = export_run()
    data_source = _data_source()
    db = FakeExportDB(data_source_uploads=[(data_source, upload)])

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    entry = _manifest(archive)["components"]["sources"]
    assert entry["members"] == []
    assert entry["omitted"] == [
        {
            "filename": upload.filename if upload is not None else "",
            "data_source_id": str(data_source.id),
            "sheet": None,
            "source_profile": None,
            "source_type": "csv_upload",
            "reason": reason,
        }
    ]


def test_same_named_uploads_stay_distinct_and_traceable(principal_factory):
    first_id, second_id = str(uuid4()), str(uuid4())
    _stored(f"{first_id}/run.csv", b"first\n")
    _stored(f"{second_id}/run.csv", b"second\n")
    run = export_run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("run.csv", f"{first_id}/run.csv")),
            (_data_source(), _upload("run.csv", f"{second_id}/run.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    assert archive.read("sources/run.csv") == b"first\n"
    assert archive.read("sources/run-2.csv") == b"second\n"
    members = _manifest(archive)["components"]["sources"]["members"]
    assert [entry["filename"] for entry in members] == ["run.csv", "run.csv"]


def test_source_member_names_cannot_escape_the_sources_directory(principal_factory):
    data_source_id = str(uuid4())
    _stored(f"{data_source_id}/evil.csv")
    run = export_run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("..\\..\\evil.csv", f"{data_source_id}/evil.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    member = archive.namelist()[-1]
    assert member == "sources/.._.._evil.csv"
    tail = member.removeprefix("sources/")
    assert "/" not in tail and "\\" not in tail


@pytest.mark.parametrize("failure", ["size", "deadline", "checksum"])
def test_prepared_bundle_failure_removes_private_artifact(
    tmp_path, monkeypatch, failure, principal_factory
):

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    data_source_id = str(uuid4())
    payload = b"a" * 8192
    _stored(f"{data_source_id}/run.csv", payload)
    source = _data_source()
    source.checksum = hashlib.sha256(payload).hexdigest()
    if failure == "size":
        monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 4096)
        error = run_export.BundleTooLarge
    elif failure == "deadline":
        monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 0)
        error = ScientificReadUnavailable
    else:
        source.checksum = "0" * 64
        error = run_export.SourceChecksumMismatch
    db = FakeExportDB(
        data_source_uploads=[(source, _upload("run.csv", f"{data_source_id}/run.csv"))]
    )
    with pytest.raises(error):
        run_export.prepare_run_bundle(
            db, principal_factory("admin"), export_run(), frozenset({"sources"})
        )
    assert list(tmp_path.glob("fermplot-run-*.zip")) == []


def test_source_checksum_is_verified_from_copied_bytes(principal_factory):

    data_source_id = str(uuid4())
    payload = b"time,probe\n0,1\n"
    _stored(f"{data_source_id}/run.csv", payload)
    source = _data_source()
    source.checksum = hashlib.sha256(payload).hexdigest()
    db = FakeExportDB(
        data_source_uploads=[(source, _upload("run.csv", f"{data_source_id}/run.csv"))]
    )
    _, archive = _bundle(principal_factory, db, export_run(), {"sources"})
    member = _manifest(archive)["components"]["sources"]["members"][0]
    assert member["integrity"] == "verified_sha256"
    assert member["checksum_sha256"] == hashlib.sha256(archive.read(member["member"])).hexdigest()
