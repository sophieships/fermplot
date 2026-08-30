"""Fail when any mapped ORM model lacks a substantive class docstring.

One implementation shared by ``make ci-backend-docs-validate`` and the hosted
``docs-validate`` job; the inline one-liner it replaces had drifted into two
copies that could disagree.
"""

from __future__ import annotations

import inspect
import sys
from types import ModuleType

MIN_DOCSTRING_LENGTH = 50


def find_docstring_errors(modules: list[ModuleType], *, min_length: int = MIN_DOCSTRING_LENGTH) -> list[str]:
    """Return one message per mapped model whose docstring is missing or too short."""
    errors: list[str] = []
    for module in modules:
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if not hasattr(obj, "__tablename__"):
                continue
            doc = obj.__doc__
            if not doc:
                errors.append(f"{name}: Missing docstring")
                continue
            length = len(doc.strip())
            if length < min_length:
                errors.append(
                    f"{name}: Docstring too short ({length} chars, min {min_length})"
                )
    return errors


def main() -> int:
    """Validate ``app.models.domain`` and ``app.models.base``."""
    from app.models import base, domain

    errors = find_docstring_errors([domain, base])
    if errors:
        print("\n".join(errors))
        return 1
    print("All models have adequate docstrings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
