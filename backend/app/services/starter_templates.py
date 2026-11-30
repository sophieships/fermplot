"""The three immutable code-owned starter templates and the catalogue that lists them.

A template is a declarative definition with a version and a hash: typed binding slots and
one spec per generated item, carrying slot placeholders and no concrete identity of its
own.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException

from app.core.artifact_vocabulary import ArtifactKindName
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.kernel.wire import NO_STORE
from app.schemas.artifact_templates import (
    TemplateItemRead,
    TemplateRead,
    TemplateSlotRead,
    TemplateSlotType,
)
from app.schemas.boards import BoardMode

NARRATIVE_KIND = "markdown:v1"


@dataclass(frozen=True)
class TemplateSlot:
    """One typed value a template requires before any of its items can be prepared."""

    name: str
    slot_type: TemplateSlotType
    required: bool = True
    minimum: int | None = None
    maximum: int | None = None


@dataclass(frozen=True)
class TemplateItem:
    """One artifact a template generates, as a spec carrying slot placeholders.

    A ``per_block`` KPI becomes one KPI per block its prepared summary reports once that
    summary reports a declared block, and stays the single declared KPI otherwise.
    """

    item_key: str
    kind: ArtifactKindName
    title: str
    spec: dict
    cites: tuple[str, ...] = ()
    per_block: bool = False


@dataclass(frozen=True)
class StarterTemplate:
    """One immutable code-owned template: its slots, its items and its content hash."""

    key: str
    version: int
    title: str
    description: str
    mode: BoardMode
    slots: tuple[TemplateSlot, ...]
    items: tuple[TemplateItem, ...]

    def definition(self) -> dict:
        """Return the canonical declarative definition the template hash covers."""
        return {
            "key": self.key,
            "version": self.version,
            "title": self.title,
            "mode": self.mode,
            "slots": [
                {
                    "name": slot.name,
                    "slot_type": slot.slot_type,
                    "required": slot.required,
                    "minimum": slot.minimum,
                    "maximum": slot.maximum,
                }
                for slot in self.slots
            ],
            "items": [
                {
                    "item_key": item.item_key,
                    "kind": item.kind,
                    "title": item.title,
                    "spec": item.spec,
                    "cites": list(item.cites),
                    # Absent unless set, so a template that never expands keeps its hash.
                    **({"per_block": True} if item.per_block else {}),
                }
                for item in self.items
            ],
        }

    @property
    def hash(self) -> str:
        """Return the SHA-256 of this template's canonical declarative definition."""
        return canonical_digest(self.definition(), ARTIFACT_V1)


def _series_spec(title: str) -> dict:
    return {
        "kind": "timeseries:v1",
        "title": {"$titled": title},
        "query": {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": {"$slot": "run_ids"},
            "metric_ids": [{"$slot": "metric_id"}],
            "acquisition_ids": {"$slot": "acquisition_ids"},
        },
    }


def _table_query() -> dict:
    return {
        "kind": "table",
        "experiment_id": {"$slot": "experiment_id"},
        "run_ids": {"$slot": "run_ids"},
    }


def _narrative_spec(title: str) -> dict:
    return {
        "kind": "markdown:v1",
        "title": {"$titled": title},
        "blocks": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "value": {"$slot": "narrative"}}],
            }
        ],
    }


_COMPARISON_SLOTS = (
    TemplateSlot("run_ids", "run_ids", minimum=2, maximum=12),
    TemplateSlot("metric_id", "metric_id"),
    TemplateSlot("acquisition_ids", "acquisition_ids", required=False),
)
_TITLE_SLOTS = (TemplateSlot("title", "title"), TemplateSlot("narrative", "text"))

TEMPLATES: tuple[StarterTemplate, ...] = (
    StarterTemplate(
        key="run-comparison:v1",
        version=1,
        title="Run comparison with interpretation",
        description=(
            "One chart comparing the selected runs on one metric, with a narrative "
            "written against that chart's exact evidence."
        ),
        mode="document",
        slots=_COMPARISON_SLOTS + _TITLE_SLOTS,
        items=(
            TemplateItem(
                "comparison",
                "timeseries:v1",
                "Run comparison",
                _series_spec("comparison"),
            ),
            TemplateItem(
                "narrative",
                NARRATIVE_KIND,
                "Interpretation",
                _narrative_spec("interpretation"),
                cites=("comparison",),
            ),
        ),
    ),
    StarterTemplate(
        key="study-response-review:v2",
        version=2,
        title="Study response table with indicators",
        description=(
            "The prepared response table for the selected cohort, one approved summary "
            "statistic of one response, for each block when the study has blocks, and a "
            "narrative written against them."
        ),
        mode="document",
        slots=(
            TemplateSlot("experiment_id", "experiment_id"),
            TemplateSlot("run_ids", "run_ids", required=False, minimum=1, maximum=500),
            TemplateSlot("response_id", "response_id"),
        )
        + _TITLE_SLOTS,
        items=(
            TemplateItem(
                "response_table",
                "response_table:v1",
                "Response table",
                {
                    "kind": "response_table:v1",
                    "title": {"$titled": "response table"},
                    "query": _table_query(),
                },
            ),
            TemplateItem(
                "indicator",
                "kpi:v1",
                "Mean of the selected response",
                {
                    "kind": "kpi:v1",
                    "title": {"$titled": "mean"},
                    "query": _table_query(),
                    "response_id": {"$slot": "response_id"},
                    "statistic": "mean",
                },
                per_block=True,
            ),
            TemplateItem(
                "narrative",
                NARRATIVE_KIND,
                "Interpretation",
                _narrative_spec("interpretation"),
                cites=("response_table", "indicator"),
            ),
        ),
    ),
    StarterTemplate(
        key="study-review-document:v1",
        version=1,
        title="Study review document",
        description=(
            "A run comparison, the prepared response table for the same study and a "
            "narrative written against both."
        ),
        mode="document",
        slots=_COMPARISON_SLOTS + (TemplateSlot("experiment_id", "experiment_id"),) + _TITLE_SLOTS,
        items=(
            TemplateItem(
                "comparison",
                "timeseries:v1",
                "Run comparison",
                _series_spec("comparison"),
            ),
            TemplateItem(
                "response_table",
                "response_table:v1",
                "Response table",
                {
                    "kind": "response_table:v1",
                    "title": {"$titled": "response table"},
                    "query": _table_query(),
                },
            ),
            TemplateItem(
                "narrative",
                NARRATIVE_KIND,
                "Interpretation",
                _narrative_spec("interpretation"),
                cites=("comparison", "response_table"),
            ),
        ),
    ),
)
_BY_KEY = {template.key: template for template in TEMPLATES}


def template_catalogue() -> list[TemplateRead]:
    """Describe every starter template, its slots and the items it generates."""
    return [
        TemplateRead(
            key=template.key,
            version=template.version,
            hash=template.hash,
            title=template.title,
            description=template.description,
            mode=template.mode,
            slots=[
                TemplateSlotRead(
                    name=slot.name,
                    slot_type=slot.slot_type,
                    required=slot.required,
                    minimum=slot.minimum,
                    maximum=slot.maximum,
                )
                for slot in template.slots
            ],
            items=[
                TemplateItemRead(
                    item_key=item.item_key,
                    kind=item.kind,
                    position=position,
                    title=item.title,
                    cites=list(item.cites),
                )
                for position, item in enumerate(template.items, start=1)
            ],
        )
        for template in TEMPLATES
    ]


def named_template(key: str) -> StarterTemplate:
    """Return one starter template by key.

    Raises:
        HTTPException: No template ships under that key (404).
    """
    template = _BY_KEY.get(key)
    if template is None:
        raise HTTPException(404, detail={"code": "not_found"}, headers=NO_STORE)
    return template
