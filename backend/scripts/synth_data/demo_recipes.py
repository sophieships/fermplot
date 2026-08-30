"""Build checked-in manifests for the curated demo-data profiles."""

from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.core.csv_processor import CSVProcessor
from scripts.synth_data.models import Event, Phase, SyntheticRunManifest
from scripts.synth_data.simulator import (
    _entry_fingerprint,
    _manifest_fingerprint_payload,
    _sha256_json,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = BACKEND_DIR / "sample-data"
SANDBOX_MANIFEST = SAMPLE_DATA_DIR / "sandbox_manifest.jsonl"
SANDBOX_CORPUS_NAME = "development_sandbox"
SANDBOX_GENERATOR_REVISION = "sandbox-adapter-v1"


@dataclass(frozen=True)
class SandboxFixture:
    """Metadata adapting one existing v1/v2 fixture into the sandbox corpus."""

    csv_path: str
    truth_path: str | None
    run_name: str
    seed: int
    anomaly_profile: str
    tags: tuple[str, ...]


SANDBOX_FIXTURES = (
    SandboxFixture(
        csv_path="synthetic_data_01.csv",
        truth_path=None,
        run_name="synthetic_data_01",
        seed=1,
        anomaly_profile="normal",
        tags=("baseline", "legacy-v1", "golden_batch_candidate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1001_clean.csv",
        truth_path="v2/qa/run_1001_clean.truth.json",
        run_name="run_1001_clean",
        seed=1001,
        anomaly_profile="normal",
        tags=("qa", "clean", "golden_batch_candidate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1002_do_probe_spike.csv",
        truth_path="v2/qa/run_1002_do_probe_spike.truth.json",
        run_name="run_1002_do_probe_spike",
        seed=1002,
        anomaly_profile="pathology",
        tags=("qa", "do_probe_spike", "investigate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1003_ph_probe_flatline.csv",
        truth_path="v2/qa/run_1003_ph_probe_flatline.truth.json",
        run_name="run_1003_ph_probe_flatline",
        seed=1003,
        anomaly_profile="pathology",
        tags=("qa", "ph_probe_flatline", "investigate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1004_temp_warmup.csv",
        truth_path="v2/qa/run_1004_temp_warmup.truth.json",
        run_name="run_1004_temp_warmup",
        seed=1004,
        anomaly_profile="pathology",
        tags=("qa", "temp_warmup", "investigate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1005_negative_glucose.csv",
        truth_path="v2/qa/run_1005_negative_glucose.truth.json",
        run_name="run_1005_negative_glucose",
        seed=1005,
        anomaly_profile="pathology",
        tags=("qa", "negative_glucose", "investigate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1006_range_excursion.csv",
        truth_path="v2/qa/run_1006_range_excursion.truth.json",
        run_name="run_1006_range_excursion",
        seed=1006,
        anomaly_profile="pathology",
        tags=("qa", "range_excursion", "investigate"),
    ),
    SandboxFixture(
        csv_path="v2/qa/run_1007_dropout.csv",
        truth_path="v2/qa/run_1007_dropout.truth.json",
        run_name="run_1007_dropout",
        seed=1007,
        anomaly_profile="pathology",
        tags=("qa", "dropout", "investigate"),
    ),
)

_PHASES = [
    Phase(phase_type="batch", start_time_hours=0.0, end_time_hours=8.0),
    Phase(phase_type="feed", start_time_hours=8.0, end_time_hours=12.0),
    Phase(phase_type="production", start_time_hours=12.0, end_time_hours=48.0),
]
_EVENTS = [
    Event(event_type="inoculation", description="Synthetic inoculation", time_hours=0.0),
    Event(event_type="feed_start", description="Synthetic feed start", time_hours=8.0),
    Event(event_type="induction", description="Synthetic induction", time_hours=12.0),
    Event(event_type="harvest", description="Synthetic harvest", time_hours=48.0),
]


def build_sandbox_manifest(
    output_path: Path = SANDBOX_MANIFEST,
    *,
    fixtures: tuple[SandboxFixture, ...] = SANDBOX_FIXTURES,
    corpus_name: str = SANDBOX_CORPUS_NAME,
    sample_data_dir: Path = SAMPLE_DATA_DIR,
) -> list[SyntheticRunManifest]:
    """Adapt curated fixtures into one canonical manifest.

    The defaults produce the checked-in eight-run sandbox. Tests pass a subset
    (see ``tests/test_demo_data.py``) to build a small deterministic corpus with
    the same adapter, so the ordinary lifecycle test and the production-sized
    scale scenario share one manifest recipe rather than two.
    """
    manifests: list[SyntheticRunManifest] = []
    placeholder = "0" * 64
    parser = CSVProcessor(require_db=False)
    for index, fixture in enumerate(fixtures, start=1):
        csv_path = sample_data_dir / fixture.csv_path
        truth_path = sample_data_dir / fixture.truth_path if fixture.truth_path else None
        parsed = parser.parse_to_raw(str(csv_path))
        if not parsed.get("success"):
            raise RuntimeError(f"could not inventory {fixture.csv_path}: {parsed.get('error')}")
        manifest = SyntheticRunManifest(
            corpus_name=corpus_name,
            corpus_run_key=f"sandbox:{index:04d}",
            corpus_fingerprint=placeholder,
            entry_fingerprint=placeholder,
            expected_run_count=len(fixtures),
            campaign=corpus_name,
            generator_revision=SANDBOX_GENERATOR_REVISION,
            run_name=fixture.run_name,
            seed=fixture.seed,
            model_key="ecoli_glucose",
            organism="E. coli K-12",
            product="recombinant protein",
            operation_mode="fed_batch",
            program="Development Sandbox",
            site="Local development",
            scale_l=2.0,
            anomaly_profile=fixture.anomaly_profile,
            run_start_day=index - 1,
            csv_path=fixture.csv_path,
            truth_path=fixture.truth_path,
            csv_sha256=_sha256_file(csv_path),
            truth_sha256=_sha256_file(truth_path) if truth_path else None,
            expected_measurement_count=len(parsed["raw_records"]),
            tags=list(fixture.tags),
            phases=_PHASES,
            events=_EVENTS,
            expected_demo_tags=list(fixture.tags),
        )
        manifests.append(
            manifest.model_copy(update={"entry_fingerprint": _entry_fingerprint(manifest)})
        )

    corpus_fingerprint = _sha256_json(
        [
            _manifest_fingerprint_payload(manifest)
            for manifest in sorted(manifests, key=lambda item: item.corpus_run_key)
        ]
    )
    finalized = [
        manifest.model_copy(update={"corpus_fingerprint": corpus_fingerprint})
        for manifest in manifests
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("".join(manifest.model_dump_json() + "\n" for manifest in finalized))
    return finalized


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Regenerate the checked-in sandbox manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=SANDBOX_MANIFEST)
    args = parser.parse_args()
    manifests = build_sandbox_manifest(args.output)
    print(f"wrote {len(manifests)} runs to {args.output}")


if __name__ == "__main__":
    main()
