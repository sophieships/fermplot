# fermPlot - Claude Code Development Guide

Last reviewed: 2026-05-08

Note: historical agent task files may be absent; prefer the current docs and discovery script over old task trackers.

This guide provides essential patterns, principles, and discovery methods for Claude Code instances working on the fermPlot platform.

## Project Philosophy

fermPlot is a web-based bioprocess data analysis platform for scientists and engineers in biotechnology. The platform processes complex CSV files with multiple time-series measurements at different sampling frequencies and stores the parsed data in a database. Users can then visualize and analyze all of their data in one place.

## Discovery Guide

**Always explore before coding.** Use the discovery script to understand the current project state:

### Quick Project Discovery
```bash
# Run complete project discovery
bash scripts/discover.sh

# Or run specific sections
bash scripts/discover.sh overview    # Project overview and git status
bash scripts/discover.sh structure  # Directory structure  
bash scripts/discover.sh tech       # Technology stack
bash scripts/discover.sh api        # API endpoints discovery
bash scripts/discover.sh dev        # Development environment
bash scripts/discover.sh data       # Sample data files
bash scripts/discover.sh docs       # Documentation structure
bash scripts/discover.sh health     # Quick health check
```

The discovery script provides:
- **Current project state** - Always accurate, never stale
- **Technology stack** - Runtime versions and dependencies
- **API endpoints** - Live discovery from code
- **Development environment** - Service status and setup
- **Documentation map** - Available guides and references

## Commit Standards

### Commit Structure
```
<type>(<scope>): <subject>

<body>

<footer>
```

### Subject Line Rules
- **Keep under 50 characters**
- **Use imperative mood** ("Add feature" not "Added feature")
- **No period at the end**
- **Capitalize first letter**

### Commit Types
- `feat:` - New features
- `fix:` - Bug fixes
- `docs:` - Documentation changes
- `style:` - Code style changes (formatting, etc.)
- `refactor:` - Code refactoring without functional changes
- `test:` - Adding or updating tests
- `chore:` - Build process, dependencies, tooling

### Examples
```bash
# Good commits
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
refactor(utils): extract common validation logic

# Bad commits
fixed stuff
WIP
updated files
More changes
```

### Best Practices
- **One logical change per commit** - atomic commits
- **Test before committing** - don't break builds
- **Explain the "why"** in commit body when needed
- **Reference issues** when relevant: `Closes #123` or `Fixes #456`
## Contributing

### Development Workflow

1. Create a feature branch from `main`
2. Make your changes, commiting as you go based on the commit standards in ([Commit Standards](CLAUDE.md#commit-standards))
3. Write/update tests as needed
4. Ensure all tests pass
5. Submit a pull request

### Code Standards

- **TypeScript**: Strict mode enforced
- **Linting**: ESLint configuration must pass
- **Testing**: Write tests for new functionality
- **Commit Standards**: Follow conventional commits - see ([Commit Standards](CLAUDE.md#commit-standards))

## Code Comment Standards

**Philosophy: Comments explain WHY, code explains WHAT.**

Good code is self-documenting through clear naming and structure. Comments should add context that code cannot express—business rules, non-obvious decisions, and edge case reasoning.

### When to Comment

**DO comment:**
- Non-obvious business logic or domain rules
- Workarounds with links to issues/bugs
- Complex algorithms (brief summary, not line-by-line)
- Regex patterns (what they match)
- Security-sensitive code decisions

**DON'T comment:**
- What the code literally does (let code speak)
- Type information already in annotations
- Obvious operations (`# increment counter` before `i += 1`)
- Closing braces or trivial control flow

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

### Inline Comments

```python
# Good: explains WHY
# Use iloc to handle duplicate column labels in the CSV
subset = df.iloc[:, [time_col_idx, var_col_idx]]

# Bad: explains WHAT (obvious from code)
# Build a two-column view by POSITION (not name) to handle duplicate
# column labels like repeated "Time (h)" blocks in the CSV.
# Using iloc avoids selecting all columns that share the same label.
subset = df.iloc[:, [time_col_idx, var_col_idx]]
```

### TypeScript/React Comments

**Prefer self-documenting code** - the frontend should have minimal comments.

```typescript
// Good: JSDoc for exported interfaces/types
/** Navigation item configuration for sidebar menu. */
interface NavItem {
  title: string;
  url?: string;
  icon?: React.ComponentType;
}

// Good: brief inline comment for non-obvious logic
// Skip keyboard shortcuts when user is typing in form fields
if (target instanceof HTMLInputElement) return;

// Avoid: extensive JSDoc for internal components
// Avoid: comments restating prop types
```

**Comment sparingly:**
- One-line JSDoc for exported types/interfaces
- Brief "why" comments for workarounds or edge cases
- TODO/FIXME with issue references

### Enforcement

- **Python**: Use `ruff check` (config in `backend/pyproject.toml`)
- **TypeScript**: ESLint handles style; no mandatory JSDoc enforcement
- **Code review**: Flag comments that restate obvious code

### Documentation Tiers

**Tier 1: Sphinx-autodoc files** (files referenced in `backend/docs/sphinx/database/models.rst`)
These generate user-facing documentation via Sphinx autodoc. Keep comprehensive docstrings:
- Class docstrings with full Attributes sections
- Examples when usage is non-obvious
- Must pass CI validation (50+ character minimum per `docs-validate.yml`)

Check `models.rst` for the current list of autodoc modules before simplifying any model file.

**Tier 2: Developer-only Python** (all other backend files)
Follow Google-style docstrings, validated by `ruff check` in CI (`backend-docstyle.yml`):
- Module docstring: 1-2 sentences max
- Function docstrings: One-line summary; add Args/Returns only if non-obvious from type hints
- Class docstrings: Brief purpose only
- Inline comments: "Why" not "what" - one line max
- No Examples sections

**Tier 3: Frontend** (TypeScript/React)
Minimal comments - code should be self-documenting.

## Development Patterns

### Frontend Architecture

#### 1. Server Components by Default
```typescript
// Default: Server Component
export default async function Page() {
  const data = await fetch(...);
  return <Component data={data} />;
}

// Only use client when needed
"use client";
export function InteractiveComponent() {
  const [state, setState] = useState();
  return <div onClick={() => setState(...)}>...</div>;
}
```

#### 2. Type Safety Requirements
- **No `any` types allowed** - Use proper typing
- **Validate external data** - Use Zod schemas for API responses
- **Explicit interfaces** - Define clear data contracts

#### 3. Error Boundaries
Wrap each feature in error boundaries to prevent cascade failures

#### 4. File Naming Conventions
- **Components**: `component-name.tsx` (kebab-case file, PascalCase export)
- **Hooks**: `use-hook-name.ts`
- **Types**: `[domain].types.ts`
- **Schemas**: `[domain].schema.ts`

## Quick Reference

### Key Documentation
- **Setup & Commands**: `README.md` (root), `frontend/README.md`, `backend/README.md`
- **API Documentation**: `backend/docs/API.md`
- **Design Contracts**: `docs/contracts/` — locked decisions for metric identity and measurement read/write. **Read before working on any metric, quality, curation, or comparison issue.**
- **Docker Operations**: `docker/README.md`
- **Comment Standards**: [Code Comment Standards](#code-comment-standards) (this file)

### Testing
- **Frontend**: Vitest (`cd frontend && bun run test`)
- **Backend**: pytest (`cd backend && uv run pytest`)

### Linting & Formatting
- **Frontend lint**: `cd frontend && bun run lint` (ESLint)
- **Frontend typecheck**: `cd frontend && bun run typecheck` (TypeScript)
- **Frontend check**: `cd frontend && bun run check` (Biome formatting/lint checks)
- **Frontend build**: `cd frontend && node node_modules/next/dist/bin/next build`
  (production build; invoked through Node rather than `bun run build` so it
  matches `docker/frontend/Dockerfile` — see #440)
- **Frontend format**: `cd frontend && bun run format` (auto-fix formatting)
- **Backend lint**: `cd backend && uv run ruff check .`
- **Backend docs**: `cd backend/docs/sphinx && make html`

### Environment Requirements
- **Bun**: For frontend development (faster than npm)
- **UV**: For backend development (faster than pip)
- **Python**: 3.13+ (for backend)
- **Docker**: For full-stack development
