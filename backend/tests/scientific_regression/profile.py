"""Validate the closed corpus inventory before any database work."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

BACKEND = Path(__file__).resolve().parents[2]
FIXTURES = BACKEND / "tests" / "fixtures" / "scientific_regression"


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Artifact(Closed):
    path: str
    sha256: str


class Response(Closed):
    key: str
    metric: str
    method: str
    unit: str
    coverage: tuple[str, ...]
    overrides: dict = {}


class Case(Closed):
    key: str
    kind: Literal["preview", "quality", "edge"]
    manifest_key: str | None = None
    model: str
    artifacts: tuple[Artifact, ...]
    responses: tuple[Response, ...]


class Profile(Closed):
    schema_version: Literal[1]
    cases: tuple[Case, ...]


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
        for artifact in case.artifacts:
            actual = hashlib.sha256((root / artifact.path).read_bytes()).hexdigest()
            if actual != artifact.sha256:
                raise ValueError(f"{case.key}: fixture hash mismatch: {artifact.path}")
    return profile


def load_profile() -> Profile:
    return validate_profile(
        Profile.model_validate(json.loads((FIXTURES / "profile.json").read_text()))
    )
