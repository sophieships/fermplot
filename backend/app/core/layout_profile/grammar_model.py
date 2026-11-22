"""The base of every layout profile model: closed, frozen, strict, and no NUL in any text."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator


class GrammarModel(BaseModel):
    """A grammar model that refuses an unknown field, a value of the wrong type and a NUL."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    @field_validator("*")
    @classmethod
    def _no_nul(cls, value: object) -> object:
        """Refuse a NUL character in any text, which no stored JSON or text column holds."""
        texts = value if isinstance(value, tuple) else (value,)
        if any(isinstance(text, str) and "\x00" in text for text in texts):
            raise ValueError("must not contain a NUL character")
        return value
