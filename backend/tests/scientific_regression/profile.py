"""Validate the closed corpus inventory before any database work."""

import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from app.schemas.retained_balance_results import BalanceBasis, BalanceUnit
from app.schemas.scientific_specs import BalanceMethod, ScalarMethodName, ScientificSpecV1

BACKEND = Path(__file__).resolve().parents[2]
FIXTURES = BACKEND / "tests" / "fixtures" / "scientific_regression"


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Artifact(Closed):
    path: str
    sha256: str


class RateDefinition(Closed):
    fit: Literal["linear", "log_linear"]
    input_basis_unit: str


class Response(Closed):
    key: str
    metric: str
    method: ScalarMethodName
    unit: str
    coverage: tuple[str, ...]
    overrides: dict = {}
    source_kind: Literal["measurements", "assay_results"] = "measurements"
    assay_method: str | None = None
    binding_missing: bool = False
    rate: RateDefinition | None = None

    @model_validator(mode="after")
    def rate_parameters_match_method(self):
        if (self.method == "rate:v1") != (self.rate is not None):
            raise ValueError("Rate responses require an explicit fit and input basis")
        return self


class Case(Closed):
    key: str
    kind: Literal["preview", "quality", "edge", "censoring", "rate", "aligned"]
    run_origin: Literal["declared", "derived", "none"] = "declared"
    manifest_key: str | None = None
    model: str
    artifacts: tuple[Artifact, ...]
    responses: tuple[Response, ...]
    quality_setup: dict = {}


class BalanceResponse(Closed):
    key: str
    method: BalanceMethod
    unit: BalanceUnit
    basis: BalanceBasis | None = None
    expected: float | tuple[float, float]


class BalanceCase(Closed):
    key: str
    kind: Literal["balance"]
    responses: tuple[BalanceResponse]


class Profile(Closed):
    schema_version: Literal[1]
    cases: tuple[Case | BalanceCase, ...]


def validate_profile(profile: Profile, root: Path = BACKEND) -> Profile:
    if not profile.cases:
        raise ValueError("scientific profile must contain cases")
    keys = [case.key for case in profile.cases]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate scientific case key")
    for case in profile.cases:
        responses = [response.key for response in case.responses]
        if not responses or len(responses) != len(set(responses)):
            raise ValueError(f"{case.key}: empty or duplicate response keys")
        if isinstance(case, BalanceCase):
            continue
        for response in case.responses:
            ScientificSpecV1.model_validate(
                {
                    "input": {
                        "metric_id": UUID(int=1),
                        "source_kind": response.source_kind,
                        "assay_method": response.assay_method,
                    },
                    "calculation": {
                        "method": response.method,
                        **(
                            {
                                "parameters": {
                                    "fit": response.rate.fit,
                                    "input_basis": {"unit_id": UUID(int=3)},
                                }
                            }
                            if response.rate is not None
                            else {}
                        ),
                    },
                    "output": {"unit_id": UUID(int=2)},
                    **response.overrides,
                }
            )
        for artifact in case.artifacts:
            actual = hashlib.sha256((root / artifact.path).read_bytes()).hexdigest()
            if actual != artifact.sha256:
                raise ValueError(f"{case.key}: fixture hash mismatch: {artifact.path}")
    return profile


def load_profile() -> Profile:
    return validate_profile(
        Profile.model_validate(json.loads((FIXTURES / "profile.json").read_text()))
    )
