"""Focused scientific inventory, identity and change-detector contracts."""

from uuid import uuid4

import pytest

from tests.scientific_regression.profile import load_profile, validate_profile
from tests.scientific_regression.records import CLASSIFICATION, Identities, check_classification


def test_frozen_profile_is_present_unique_and_hash_pinned():
    profile = load_profile()
    with pytest.raises(ValueError, match="duplicate scientific case"):
        validate_profile(profile.model_copy(update={"cases": profile.cases * 2}))
    case = profile.cases[0]
    changed = case.artifacts[0].model_copy(update={"sha256": "0" * 64})
    with pytest.raises(ValueError, match="fixture hash mismatch"):
        validate_profile(
            profile.model_copy(
                update={"cases": (case.model_copy(update={"artifacts": (changed,)}),)}
            )
        )


def test_every_retained_field_has_exactly_one_treatment():
    for model, groups in CLASSIFICATION.items():
        check_classification(model)
        with pytest.raises(ValueError, match="unclassified"):
            check_classification(
                model, {**groups, "science": groups["science"] + " future_science"}
            )


def test_lineage_rejects_missing_and_ambiguous_origins():
    identities = Identities()
    first = uuid4()
    identities.add(first, "run/source/row:1/column:Product")
    with pytest.raises(ValueError, match="ambiguous origin"):
        identities.add(uuid4(), "run/source/row:1/column:Product")
    with pytest.raises(ValueError, match="missing lineage"):
        identities.canonical(str(uuid4()))
    assert identities.canonical(first) == "run/source/row:1/column:Product"


def test_exact_values_preserve_zero_missing_and_outcome():
    canonical = Identities().canonical
    assert canonical(0.0) != canonical(None)
    assert canonical(-0.0) != canonical(0.0)
    assert canonical({"outcome": "missing", "value": None}) != canonical(
        {"outcome": "incompatible", "value": None}
    )
