"""Run-zero clock alignment the study adapter declares on every corpus run."""

import json

import pytest

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.adapt_demo_studies import (
    apply_clock_alignments,
    plan_clock_alignments,
    verify_clock_alignments,
)
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.demo_study_inputs import manifest_run_keys, resolve_corpus_runs
from app.db.study_api import Journal
from tests.corpus_loader_fixtures import PREVIEW_DIR
from tests.study_adapter_fixtures import RUN_IDS, FakeStudyApi, designed_sidecar


def _alignment_puts(api):
    return [c for c in api.calls if c[0] == "PUT" and c[1].endswith("/clock-alignment")]


def test_clock_alignments_are_planned_and_applied_for_relative_frame_sources_only(tmp_path):
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, designed_sidecar())
    declarations = plan_clock_alignments(api, runs)
    assert sorted(d["data_source_id"] for d in declarations) == sorted(
        f"ts-{run_id}" for run_id in RUN_IDS.values()
    )
    journal = Journal(tmp_path / "j.json", {"plan_digest": "d"})
    assert apply_clock_alignments(api, declarations, journal, interval_s=0) == len(RUN_IDS)
    puts = _alignment_puts(api)
    assert {c[2]["kind"] for c in puts} == {"run_zero"}
    assert len({c[3]["Idempotency-Key"] for c in puts}) == len(RUN_IDS)
    assert api.aligned == {f"ts-{run_id}" for run_id in RUN_IDS.values()}
    assert plan_clock_alignments(api, runs) == []
    assert verify_clock_alignments(api, runs) == len(RUN_IDS)


def test_a_resumed_clock_alignment_apply_declares_no_source_twice(tmp_path, monkeypatch):
    monkeypatch.setattr("app.db.adapt_demo_studies.time.sleep", lambda _: None)
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, designed_sidecar())
    declarations = plan_clock_alignments(api, runs)
    path = tmp_path / "j.json"
    journal = Journal(path, {"plan_digest": "d"})
    api.throttle = 1
    assert apply_clock_alignments(api, declarations[:2], journal, interval_s=0) == 2
    first = _alignment_puts(api)
    assert first[0][3] == first[1][3]
    resumed = Journal(path, {"plan_digest": "d"})
    assert apply_clock_alignments(api, declarations, resumed, interval_s=0) == len(RUN_IDS) - 2
    sources = [c[1] for c in _alignment_puts(api)[len(first) :]]
    assert len(sources) == len(set(sources)) == len(RUN_IDS) - 2
    assert not {c[1] for c in first} & set(sources)
    count = len(api.calls)
    assert apply_clock_alignments(api, declarations, resumed, interval_s=0) == 0
    assert api.calls[count:] == []


def test_verify_clock_alignments_refuses_an_unaligned_corpus_source():
    api = FakeStudyApi()
    runs = resolve_corpus_runs(api, designed_sidecar())
    api.aligned = {f"ts-{run_id}" for run_id in RUN_IDS.values()}
    api.aligned.discard(f"ts-{RUN_IDS['camp:B01']}")
    with pytest.raises(RuntimeError, match=f"ts-{RUN_IDS['camp:B01']}"):
        verify_clock_alignments(api, runs)


POOL_RUN_IDS = {"pool:R01": "00000000-0000-0000-0000-00000000c005"}


def _corpus_manifest(directory, run_keys, *, corpus_name="alpha_studies", revision="test"):
    source = json.loads((PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()[0])
    entries = [
        SyntheticRunManifest.model_validate(
            {
                **source,
                "corpus_name": corpus_name,
                "campaign": corpus_name,
                "generator_revision": revision,
                "corpus_run_key": key,
                "expected_run_count": len(run_keys),
            }
        )
        for key in sorted(run_keys)
    ]
    entries = [e.model_copy(update={"entry_fingerprint": entry_fingerprint(e)}) for e in entries]
    corpus = canonical_digest([manifest_fingerprint_payload(e) for e in entries], ASCII_COMPACT)
    lines = [e.model_copy(update={"corpus_fingerprint": corpus}).model_dump_json() for e in entries]
    (directory / "manifest.jsonl").write_text("".join(f"{line}\n" for line in lines))
    return directory / "studies.json"


def test_every_corpus_run_in_the_manifest_gets_its_elapsed_time_source_aligned(tmp_path):
    api = FakeStudyApi(extra_runs=POOL_RUN_IDS)
    sidecar = designed_sidecar()
    sidecar_path = _corpus_manifest(tmp_path, {*RUN_IDS, *POOL_RUN_IDS})
    runs = resolve_corpus_runs(api, sidecar, manifest_run_keys(sidecar_path, sidecar))
    declarations = plan_clock_alignments(api, runs)
    every_run = [*RUN_IDS.values(), *POOL_RUN_IDS.values()]
    assert sorted(d["data_source_id"] for d in declarations) == sorted(
        f"ts-{run_id}" for run_id in every_run
    )
    journal = Journal(tmp_path / "j.json", {"plan_digest": "d"})
    apply_clock_alignments(api, declarations, journal, interval_s=0)
    assert api.aligned == {f"ts-{run_id}" for run_id in every_run}
    assert not any("/assay-" in c[1] for c in _alignment_puts(api))
    assert verify_clock_alignments(api, runs) == len(every_run)


def test_verify_refuses_while_a_corpus_run_in_no_study_is_unaligned(tmp_path):
    api = FakeStudyApi(extra_runs=POOL_RUN_IDS)
    sidecar = designed_sidecar()
    sidecar_path = _corpus_manifest(tmp_path, {*RUN_IDS, *POOL_RUN_IDS})
    runs = resolve_corpus_runs(api, sidecar, manifest_run_keys(sidecar_path, sidecar))
    api.aligned = {f"ts-{run_id}" for run_id in RUN_IDS.values()}
    with pytest.raises(RuntimeError, match=f"ts-{POOL_RUN_IDS['pool:R01']}"):
        verify_clock_alignments(api, runs)


def test_corpus_run_keys_come_only_from_the_manifest_beside_the_sidecar(tmp_path):
    sidecar = designed_sidecar()
    with pytest.raises(ValueError, match="absent from the corpus manifest"):
        manifest_run_keys(_corpus_manifest(tmp_path, {"demo:U01"}), sidecar)
    with pytest.raises(ValueError, match="Manifest beside the sidecar"):
        manifest_run_keys(_corpus_manifest(tmp_path, set(RUN_IDS), corpus_name="other"), sidecar)
    with pytest.raises(ValueError, match="not loaded"):
        resolve_corpus_runs(
            FakeStudyApi(),
            sidecar,
            manifest_run_keys(_corpus_manifest(tmp_path, {*RUN_IDS, *POOL_RUN_IDS}), sidecar),
        )
