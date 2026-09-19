"""Designed alpha studies: definitions, campaign recipes and the ``studies.json`` sidecar."""

from scripts.synth_data.studies.definitions import STUDIES, StudySpec, sidecar_studies
from scripts.synth_data.studies.recipes import ALPHA_STUDIES_CAMPAIGN, build_alpha_studies
from scripts.synth_data.studies.sidecar import build_sidecar, write_sidecar

__all__ = [
    "ALPHA_STUDIES_CAMPAIGN",
    "STUDIES",
    "StudySpec",
    "build_alpha_studies",
    "build_sidecar",
    "sidecar_studies",
    "write_sidecar",
]
