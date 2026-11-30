"""Map each organism string the synthetic generator emits to a catalogue code and a strain."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import CodedError
from app.models.domain import Organism

CORPUS_ORGANISMS: dict[str, tuple[str, str | None]] = {
    "E. coli BL21(DE3)": ("escherichia_coli", "BL21(DE3)"),
    "E. coli K-12": ("escherichia_coli", "K-12"),
    "CHO-K1": ("cricetulus_griseus", "CHO-K1"),
    "CHO-DG44": ("cricetulus_griseus", "CHO-DG44"),
    "Komagataella phaffii": ("komagataella_phaffii", None),
    "Pichia pastoris MutS": ("komagataella_phaffii", "MutS"),
    "Saccharomyces cerevisiae": ("saccharomyces_cerevisiae", None),
    "Bacillus subtilis": ("bacillus_subtilis", None),
    "Bacillus licheniformis": ("bacillus_licheniformis", None),
    "Penicillium chrysogenum": ("penicillium_chrysogenum", None),
    "Penicillium rubens": ("penicillium_rubens", None),
}


class CorpusOrganismError(CodedError, ValueError):
    """Raised when a manifest names an organism the catalogue cannot give a run."""

    code = "corpus_organism_unknown"


def corpus_organism(entry: dict[str, Any]) -> tuple[str, str | None]:
    """Return the organism code and strain for a manifest entry's organism string.

    Raises:
        CorpusOrganismError: If the string is not one the generator emits.
    """
    organism = entry["organism"]
    if organism not in CORPUS_ORGANISMS:
        raise CorpusOrganismError(
            f"unknown corpus organism {organism!r}", context={"organism": organism}
        )
    return CORPUS_ORGANISMS[organism]


def validate_corpus_organisms(db: Session, entries: list[dict[str, Any]]) -> None:
    """Refuse a manifest whose organisms the active catalogue cannot give its runs.

    Raises:
        CorpusOrganismError: If a string is unknown, or its code has no active row.
    """
    codes = sorted({corpus_organism(entry)[0] for entry in entries})
    active = set(
        db.scalars(
            select(Organism.code).where(Organism.code.in_(codes), Organism.is_active.is_(True))
        )
    )
    for code in codes:
        if code not in active:
            raise CorpusOrganismError(
                f"corpus organism {code!r} is not an active catalogue organism",
                code="corpus_organism_unavailable",
                context={"organism_code": code},
            )
