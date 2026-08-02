---
name: docstring-tiers
description: fermPlot docstring standards and documentation tiers. Use when writing or reviewing Python docstrings in this repo, when touching a model listed in backend/docs/sphinx/database/models.rst, when working on Sphinx or autodoc output, or when the Validate Docstring Quality or Docstring style CI jobs fail on docstring length or style.
---

# Docstring Tiers

### Python Docstrings (Google Style)

**Module docstrings**: 1-3 sentences describing purpose. Skip feature lists unless truly helpful.

```python
"""CSV parsing utilities for multi-frequency bioprocess measurements."""
```

**Function docstrings**: Summary line + sections only when needed.

```python
# Simple function - one line is enough
def _extract_unit(self, column_name: str) -> Optional[str]:
    """Extract unit symbol from parentheses in column header."""

# Complex function - add sections
def process_file(self, file_path: str) -> Dict[str, Any]:
    """Parse CSV with multiple time columns and sampling frequencies.

    Args:
        file_path: Path to CSV file.

    Returns:
        Dict with 'success', 'measurements', 'variables', and 'metadata' keys.

    Raises:
        Exception: Caught and returned as success=False with error message.
    """
```

**Class docstrings**: Brief purpose + Attributes section. Skip extensive examples for simple models.

```python
class Unit(Base):
    """Measurement units with conversion factors.

    Attributes:
        symbol: Short unit symbol (e.g., '°C', '%').
        name: Full unit name.
        unit_type: Category ('temperature', 'concentration', etc.).
        conversion_factor: Multiplier to base unit (optional).
        base_unit_id: Reference to base unit (optional).
    """
```

**Avoid:**
- Repeating type annotations in Attributes descriptions
- Multi-paragraph explanations for simple models
- Extensive Examples blocks unless usage is genuinely non-obvious
- Bullet lists describing standard database/ORM concepts

### Enforcement

- **Python**: Use `ruff check` (config in `backend/pyproject.toml`)
- **TypeScript**: ESLint handles style; no mandatory JSDoc enforcement
- **Code review**: Flag comments that restate obvious code

### Documentation Tiers

**Tier 1: Sphinx-autodoc files** (files referenced in `backend/docs/sphinx/database/models.rst`)
These generate user-facing documentation via Sphinx autodoc. Keep comprehensive docstrings:
- Class docstrings with full Attributes sections
- Examples when usage is non-obvious
- Must pass CI validation (50+ character minimum, enforced by the `Validate Docstring Quality` job in `.github/workflows/ci.yml`)

Check `models.rst` for the current list of autodoc modules before simplifying any model file.

**Tier 2: Developer-only Python** (all other backend files)
Follow Google-style docstrings, validated by `ruff check` in CI (the `Docstring style (ruff)` job in `.github/workflows/ci.yml`):
- Module docstring: 1-2 sentences max
- Function docstrings: One-line summary; add Args/Returns only if non-obvious from type hints
- Class docstrings: Brief purpose only
- Inline comments: "Why" not "what" - one line max
- No Examples sections

**Tier 3: Frontend** (TypeScript/React)
Minimal comments - code should be self-documenting.
