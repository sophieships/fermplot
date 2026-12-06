"""Declare the schema fields checked by the analysis choice guard."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NotAChoice:
    """Record why a schema field carries no analysis choice."""

    reason: str


def choice_bearing[Model](path: str | None = None) -> Callable[[type[Model]], type[Model]]:
    """Opt a schema into analysis choice coverage under its register path."""

    def mark(model: type[Model]) -> type[Model]:
        type.__setattr__(model, "__analysis_choice_path__", path or model.__name__)
        return model

    return mark
