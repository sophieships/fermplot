"""Manifest, preview corpus and visual QA checks for the synthetic generator."""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.csv_processor import CSVProcessor
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.assays import assay_metrics
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.loader import load_corpus
from app.db.corpus.loader import read_manifest as _read_corpus_manifest
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, Run, RunEvent
from app.schemas.scientific_specs import SpecInput
from app.services.run_gas_sources import read_gas_source
from app.services.run_volume_sources import read_volume_source
from scripts.synth_data.campaign_factory import PROGRAMS, build_campaign, generated_campaign_names
from scripts.synth_data.models import Artifact, RunRecipe
from scripts.synth_data.simulator import simulate_campaign
from scripts.synth_data.visual_qa import _load_corpus, _parse_csv, _qa_report, _read_manifest
from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace

pytestmark = pytest.mark.synth

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


def test_committed_preview_phases_cover_real_time():
    for entry in _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl"):
        for phase in entry["phases"]:
            assert phase["end_time_hours"] > phase["start_time_hours"], (
                f"{entry['run_name']} has an empty {phase['phase_type']} phase"
            )


@pytest.mark.parametrize(
    "read_manifest",
    [
        pytest.param(_read_corpus_manifest, id="corpus-loader"),
        pytest.param(_read_manifest, id="visual-qa"),
    ],
)
def test_read_manifest_rejects_invalid_vocabulary(tmp_path, read_manifest):
    base = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")
    entry = base[0]
    entry["anomaly_profile"] = "low_product"
    bad_manifest = tmp_path / "manifest.jsonl"
    bad_manifest.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValidationError):
        read_manifest(bad_manifest)


@pytest.mark.parametrize("event_type", ["temperature_shift", "production_start"])
def test_read_manifest_accepts_production_transition_types(tmp_path, event_type):
    from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
    from app.db.corpus.manifest import SyntheticRunManifest

    entry = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")[0]
    entry["events"][0]["event_type"] = event_type
    entry["expected_run_count"] = 1
    validated = SyntheticRunManifest.model_validate(entry)
    validated.entry_fingerprint = entry_fingerprint(validated)
    validated.corpus_fingerprint = canonical_digest(
        [manifest_fingerprint_payload(validated)], ASCII_COMPACT
    )
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(validated.model_dump_json() + "\n")

    assert _read_corpus_manifest(manifest)[0]["events"][0]["event_type"] == event_type


@pytest.mark.parametrize(
    "mutate",
    [
        lambda entry: entry["phases"][0].__setitem__("phase_type", "bogus"),
        lambda entry: entry["events"][0].__setitem__("event_type", "bogus"),
        lambda entry: entry["phases"][0].__setitem__("unexpected_key", 1),
        lambda entry: entry["events"][0].__setitem__("time_hours", -1.0),
    ],
    ids=["unknown-phase-type", "unknown-event-type", "unexpected-phase-key", "negative-event-time"],
)
def test_read_manifest_rejects_invalid_phase_or_event(tmp_path, mutate):
    base = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")
    entry = base[0]
    mutate(entry)
    bad_manifest = tmp_path / "manifest.jsonl"
    bad_manifest.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValidationError):
        _read_corpus_manifest(bad_manifest)


@pytest.fixture(scope="session")
def preview_campaign(tmp_path_factory):
    """Generate the preview campaign once per session, shared across xdist workers.

    The worker that wins the marker generates; the others wait for the sentinel it
    writes after the generator returns, because the manifest exists, empty, before its
    rows are written.
    """
    shared = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        shared = shared.parent
    out_dir = shared / "preview_campaign"
    done = shared / "preview_campaign.done"
    campaign = build_campaign("company_history_preview")
    try:
        os.mkdir(out_dir)
    except FileExistsError:
        deadline = time.monotonic() + 600
        while not done.exists():
            if time.monotonic() > deadline:
                raise TimeoutError(f"no preview campaign appeared in {out_dir}") from None
            time.sleep(0.5)
    else:
        simulate_campaign(campaign, RunRecipe(), out_dir)
        done.touch()
    artifacts = [
        Artifact(
            csv_path=out_dir / entry["csv_path"],
            truth_path=out_dir / entry["truth_path"],
            truth=json.loads((out_dir / entry["truth_path"]).read_text()),
            manifest=SyntheticRunManifest.model_validate(entry),
        )
        for entry in _read_corpus_manifest(out_dir / "manifest.jsonl")
    ]
    return campaign, out_dir, artifacts


def test_company_history_preview_manifest_covers_all_model_keys(preview_campaign):
    _campaign, tmp_path, artifacts = preview_campaign

    assert len(artifacts) == 12
    manifest_rows = [
        json.loads(line) for line in (tmp_path / "manifest.jsonl").read_text().splitlines() if line
    ]
    model_keys = {row["model_key"] for row in manifest_rows}
    assert model_keys == {
        "ecoli_recombinant",
        "cho_fed_batch",
        "pichia_methanol",
        "yeast_ethanol",
        "bacillus_secreted",
        "penicillium_penicillin",
    }
    assert {
        (
            row["manifest_schema_version"],
            row["campaign"],
        )
        for row in manifest_rows
    } == {(2, "company_history_preview")}
    assert all((tmp_path / row["csv_path"]).exists() for row in manifest_rows)
    assert all((tmp_path / row["truth_path"]).exists() for row in manifest_rows)
    assert all(row["expected_measurement_count"] > 0 for row in manifest_rows)
    assert sum(row["expected_measurement_count"] for row in manifest_rows) == 112389


def _verified_preview_manifest(directory):
    rows = [json.loads(line) for line in (directory / "manifest.jsonl").read_text().splitlines()]
    manifests = [SyntheticRunManifest.model_validate(row) for row in rows]
    for manifest in manifests:
        for path, expected_hash in (
            (manifest.csv_path, manifest.csv_sha256),
            (manifest.truth_path, manifest.truth_sha256),
        ):
            assert hashlib.sha256((directory / path).read_bytes()).hexdigest() == expected_hash
        assert entry_fingerprint(manifest) == manifest.entry_fingerprint
    fingerprint = canonical_digest(
        [
            manifest_fingerprint_payload(manifest)
            for manifest in sorted(manifests, key=lambda item: item.corpus_run_key)
        ],
        ASCII_COMPACT,
    )
    assert all(manifest.corpus_fingerprint == fingerprint for manifest in manifests)
    return rows


def _assert_preview_matches_committed(generated_dir):
    committed = sorted(p for p in PREVIEW_DIR.iterdir() if p.is_file())
    assert committed, "no committed preview fixtures found"
    assert {p.name for p in generated_dir.iterdir() if p.is_file()} == {p.name for p in committed}

    committed_rows = _verified_preview_manifest(PREVIEW_DIR)
    generated_rows = _verified_preview_manifest(generated_dir)
    # The portable balance diagnostics can change the hashes across platforms.
    for rows in (committed_rows, generated_rows):
        for row in rows:
            for key in ("truth_sha256", "entry_fingerprint", "corpus_fingerprint"):
                del row[key]
    assert json.dumps(generated_rows, sort_keys=True) == json.dumps(committed_rows, sort_keys=True)

    for path in committed:
        regenerated = generated_dir / path.name
        if path.name == "manifest.jsonl":
            continue
        if path.name.endswith(".truth.json"):
            expected = json.loads(path.read_text())
            actual = json.loads(regenerated.read_text())
            # Linux and macOS reductions differ by up to 13 ULPs in these balance diagnostics.
            for key in ("evaporated_volume_l", "maximum_working_volume_l"):
                reference = expected["balance"][key]
                value = actual["balance"][key]
                assert type(value) is type(reference)
                assert math.isfinite(reference) and math.isfinite(value)
                assert (
                    math.nextafter(reference, -math.inf, steps=16)
                    <= value
                    <= math.nextafter(reference, math.inf, steps=16)
                ), f"{path.name}: balance.{key} exceeds 16 ULPs"
                actual["balance"][key] = reference
            assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), (
                f"{path.name} drifted outside the portable balance diagnostics"
            )
        else:
            assert regenerated.read_bytes() == path.read_bytes(), (
                f"{path.name} drifted from committed fixture"
            )


def test_committed_preview_fixtures_match_fresh_generator_output(preview_campaign):
    _, out_dir, _ = preview_campaign
    _assert_preview_matches_committed(out_dir)


PREVIEW_ANCHORS = {
    300001: ("induction", 14.013, 48.0),
    300002: ("induction", 12.946, 36.0),
    300003: ("temperature_shift", 144.0, 336.0),
    300004: ("temperature_shift", 144.0, 312.0),
    300005: ("induction", 45.3, 120.0),
    300006: ("induction", 49.741, 132.0),
    300007: ("production_start", 8.451, 48.0),
    300008: ("production_start", 10.246, 60.0),
    300009: ("production_start", 21.523, 72.0),
    300010: ("production_start", 20.992, 84.0),
    300011: ("production_start", 70.27, 220.0),
    300012: ("production_start", 67.371, 196.0),
}
PREVIEW_SEEDS = [entry["seed"] for entry in _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")]


def test_every_committed_preview_run_has_a_typed_anchor():
    assert sorted(PREVIEW_SEEDS) == sorted(PREVIEW_ANCHORS)


# One run per case: a whole-corpus load took about 176 s on CI and held a whole shard.
@pytest.mark.integration
@pytest.mark.parametrize(("index", "seed"), enumerate(PREVIEW_SEEDS), ids=PREVIEW_SEEDS)
def test_committed_preview_loads_gas_working_volume_and_typed_anchors(
    requires_postgres, tmp_path, index, seed
):
    manifest = _one_entry_manifest(
        tmp_path / "corpus", corpus_name="company_history_preview", index=index
    )
    with SessionLocal() as db:
        workspace = _seed_workspace(db)
        loaded = load_corpus(
            db,
            manifest,
            workspace=workspace,
            actor="preview-test",
            storage_root=tmp_path / "retained",
        )
        assert loaded.created == 1, loaded.errors
        run = db.scalars(select(Run).where(Run.workspace_id == workspace.id)).one()
        assert run.run_metadata is not None
        assert run.run_metadata["seed"] == seed
        gas = read_gas_source(db, workspace.id, run.id)
        inlet_oxygen = gas.gas.lines["inlet"].oxygen
        assert isinstance(inlet_oxygen, SpecInput)
        assert inlet_oxygen.metric_id != gas.gas.outlet.oxygen.metric_id
        volume = read_volume_source(db, workspace.id, run.id).volume_source
        assert volume is not None
        assert (volume.source, volume.reading, volume.metric.code) == (
            "measured",
            "ungassed_volume",
            "vessel_volume",
        )
        channels = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.run_id == run.id,
                MeasurementChannel.measurement_type_id == volume.metric.id,
            )
        ).all()
        kind, production_hour, harvest_hour = PREVIEW_ANCHORS[seed]
        assert min(channel.first_time_hours for channel in channels) == 0.0
        assert max(channel.last_time_hours for channel in channels) == harvest_hour
        readings = {value for channel in channels for value in channel.value if value is not None}
        assert len(readings) > 1
        events = db.scalars(
            select(RunEvent)
            .where(RunEvent.run_id == run.id, RunEvent.event_type != "feed_start")
            .order_by(RunEvent.event_ts_utc)
        ).all()
        origin = run.origin_ts_utc
        assert origin is not None
        assert [(event.event_kind, event.event_ts_utc) for event in events] == [
            ("inoculation", origin),
            (kind, origin + timedelta(hours=production_hour)),
            ("final_harvest", origin + timedelta(hours=harvest_hour)),
        ]


def test_company_history_1k_factory_declares_company_scale_corpus():
    campaign = build_campaign("company_history_1k")

    assert len(campaign.runs) == 1000
    assert len({run.seed for run in campaign.runs}) == 1000
    assert len({run.name for run in campaign.runs}) == 1000
    assert [run.corpus_run_key for run in campaign.runs[:12]] == [
        run.corpus_run_key for run in build_campaign("company_history_preview").runs
    ]
    assert {run.overrides["site"] for run in campaign.runs} == {
        "Redwood City PD",
        "Durham GMP",
        "Basel Pilot",
        "Singapore MSAT",
        "Cork Supply",
    }
    assert {run.overrides["scale_l"] for run in campaign.runs} == {2.0, 15.0, 250.0, 2000.0}


def test_generated_campaigns_keep_induction_at_or_after_feed_start():
    """Jitter must never invert feed-start/induction order (#549)."""
    bases = {program["program"]: program for program in PROGRAMS}
    assert any(program["induction_h"] == program["feed_start_h"] for program in PROGRAMS), (
        "no tied program left to exercise the clamp"
    )

    for name in generated_campaign_names():
        runs = build_campaign(name).runs
        assert runs
        for run in runs:
            overrides = run.overrides
            base = bases.get(overrides.get("program"))
            if base is None:
                # The alpha QA fixtures keep their TOML recipes and no program.
                continue
            assert overrides["operation_mode"] == "fed_batch"
            if float(base["induction_h"]) >= float(base["feed_start_h"]):
                assert overrides["induction_h"] >= overrides["feed_start_h"], run.name


def test_generated_manifest_has_canonical_identity_and_artifact_hashes(preview_campaign):
    campaign, _tmp_path, artifacts = preview_campaign

    fingerprints = {artifact.manifest.corpus_fingerprint for artifact in artifacts}
    assert len(fingerprints) == 1
    assert len(next(iter(fingerprints))) == 64
    assert [artifact.manifest.corpus_run_key for artifact in artifacts] == [
        run.corpus_run_key for run in campaign.runs
    ]
    for artifact in artifacts:
        manifest = artifact.manifest
        assert manifest.expected_run_count == 12
        assert manifest.csv_sha256 == hashlib.sha256(artifact.csv_path.read_bytes()).hexdigest()
        assert manifest.truth_sha256 == hashlib.sha256(artifact.truth_path.read_bytes()).hexdigest()
        assert len(manifest.entry_fingerprint) == 64


def test_company_history_preview_csvs_parse_with_assay_metrics():
    base = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
    manifest = [
        json.loads(line)
        for line in (base / "manifest.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert manifest
    for entry in manifest:
        truth = json.loads((base / entry["truth_path"]).read_text())
        assert assay_metrics(truth), entry["csv_path"]
        parsed = CSVProcessor().parse_to_raw(str(base / entry["csv_path"]))
        assert parsed["success"], entry["csv_path"]


def test_company_history_preview_passes_visual_qa(preview_campaign):
    _campaign, tmp_path, _artifacts = preview_campaign

    manifest = _read_manifest(tmp_path / "manifest.jsonl")
    corpus = _load_corpus(tmp_path, manifest)
    report = _qa_report(manifest, corpus)

    assert report["run_count"] == 12
    assert report["failed_checks"] == []
    assert report["warnings"] == []


def test_parse_csv_raises_on_non_numeric_cell(tmp_path):
    csv_path = tmp_path / "run.csv"
    csv_path.write_text("Time (h),Glucose (g/L)\n0.0,1.5\n1.0,not_a_number\n")

    with pytest.raises(ValueError, match="non-numeric value for metric 'Glucose"):
        _parse_csv(csv_path)


def test_parse_csv_skips_empty_cells_without_raising(tmp_path):
    csv_path = tmp_path / "run.csv"
    csv_path.write_text("Time (h),Glucose (g/L)\n0.0,1.5\n1.0,\n2.0,2.5\n")

    series = _parse_csv(csv_path)

    assert series["Glucose (g/L)"] == [(0.0, 1.5), (2.0, 2.5)]
