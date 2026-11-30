"""The corpus loader gives each generated organism string its catalogue code and strain."""

import json

import pytest
from sqlalchemy import select, update

from app.db.corpus.loader import load_corpus, read_manifest
from app.db.corpus.organisms import CORPUS_ORGANISMS, CorpusOrganismError
from app.db.database import SessionLocal
from app.models.domain import CorpusLoad, Organism, Run
from scripts.synth_data.campaign_factory import PROGRAMS
from scripts.synth_data.demo_recipes import SANDBOX_MANIFEST
from scripts.synth_data.models import RunRecipe
from tests.corpus_loader_fixtures import PREVIEW_DIR, _one_entry_manifest, _seed_workspace


def _generated_strings() -> set[str]:
    manifests = (SANDBOX_MANIFEST, PREVIEW_DIR / "manifest.jsonl")
    committed = {
        json.loads(line)["organism"]
        for path in manifests
        for line in path.read_text().splitlines()
        if line.strip()
    }
    return {program["organism"] for program in PROGRAMS} | {RunRecipe().organism} | committed


def test_every_string_the_generator_emits_has_a_code_and_a_strain():
    assert _generated_strings() <= set(CORPUS_ORGANISMS)


@pytest.mark.integration
def test_every_mapped_code_is_an_active_catalogue_organism(requires_postgres):
    with SessionLocal() as db:
        active = set(db.scalars(select(Organism.code).where(Organism.is_active.is_(True))))

    assert {code for code, _strain in CORPUS_ORGANISMS.values()} <= active


@pytest.mark.integration
def test_a_loaded_run_names_its_organism_and_strain_and_not_in_metadata(
    requires_postgres, tmp_path
):
    manifest_path = _one_entry_manifest(tmp_path / "corpus", changes={"organism": "CHO-K1"})
    with SessionLocal() as db:
        workspace = _seed_workspace(db, "corpus-organism")

        summary = load_corpus(db, manifest_path, workspace=workspace, actor="organism-test")

        assert summary.created == 1, summary.errors
        run = db.scalars(select(Run).where(Run.workspace_id == workspace.id)).one()
        assert (run.organism_code, run.strain) == ("cricetulus_griseus", "CHO-K1")
        assert "organism" not in run.run_metadata
        assert run.description.startswith("Synthetic CHO-K1 process")


@pytest.mark.integration
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry_run", "load"])
@pytest.mark.parametrize(
    ("organism", "deactivate", "code", "context"),
    [
        (
            "E. coli Nissle 1917",
            None,
            "corpus_organism_unknown",
            {"organism": "E. coli Nissle 1917"},
        ),
        (
            "Bacillus subtilis",
            "bacillus_subtilis",
            "corpus_organism_unavailable",
            {"organism_code": "bacillus_subtilis"},
        ),
    ],
    ids=["unknown", "inactive"],
)
def test_an_unmapped_or_inactive_organism_fails_before_any_write(
    requires_postgres, tmp_path, dry_run, organism, deactivate, code, context
):
    manifest_path = _one_entry_manifest(tmp_path / "corpus", changes={"organism": organism})
    assert read_manifest(manifest_path)[0]["organism"] == organism
    with SessionLocal() as db:
        workspace = _seed_workspace(db, "corpus-organism-refused")
        if deactivate:
            db.execute(update(Organism).where(Organism.code == deactivate).values(is_active=False))
            db.commit()

        with pytest.raises(CorpusOrganismError) as refused:
            load_corpus(
                db,
                manifest_path,
                workspace=workspace,
                actor="organism-test",
                dry_run=dry_run,
                storage_root=tmp_path / "retained",
            )

        assert (refused.value.code, refused.value.context) == (code, context)
        assert next(iter(context.values())) in str(refused.value)
        assert db.query(Run).count() == 0
        assert db.query(CorpusLoad).count() == 0
        assert not (tmp_path / "retained").exists()
