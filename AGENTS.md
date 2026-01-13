# fermPlot - Agent Development Guide

Last reviewed: 2025-09-03

Note: Agent task files `.agents/TODO.md` and `.claude/TODO.md` are agent-scoped and may be empty.

This guide provides essential patterns, principles, and discovery methods for AI agents working on the fermPlot platform.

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
2. Make your changes, commiting as you go based on the commit standards in ([Commit Standards](AGENTS.md#commit-standards))
3. Write/update tests as needed
4. Ensure all tests pass
5. Submit a pull request

### Code Standards

- **TypeScript**: Strict mode enforced
- **Linting**: ESLint configuration must pass
- **Testing**: Write tests for new functionality
- **Commit Standards**: Follow conventional commits - see ([Commit Standards](AGENTS.md#commit-standards))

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

## Python Docstrings (Google)

- Summary on the first line; then a blank line. End with a period.
- Document public modules, packages, classes, and functions.
- Prefer concise one-liners for simple items; add sections when helpful:
  - Args: parameter names and meaning (don’t repeat types already annotated)
  - Returns/Yields: semantics of the value(s)
  - Raises: relevant exceptions surfaced by the API
  - Examples: short, runnable usage blocks when non-obvious
- Classes: document public attributes under an "Attributes:" section in the class docstring.
- Avoid per-attribute string literals after Column assignments; keep a single authoritative Attributes section.
- Keep style consistent within a file (imperative vs descriptive).
- Use `ruff check` (config in `backend/ruff.toml`); Sphinx Napoleon renders Google-style sections.

Example (function):

"""Fetch rows for keys.

Args:
  keys: Sequence of row keys.

Returns:
  Mapping from key bytes to row tuples.
"""

## Quick Reference

### Key Documentation
- **Setup & Commands**: `README.md` (root), `frontend/README.md`, `backend/README.md`
- **API Documentation**: `backend/docs/API.md`
- **Docker Operations**: `docker/README.md`
- **Agent Development Guides**: `AGENTS.md` and `CLAUDE.md`
- **Task Tracking**: `.agents/TODO.md` and `.claude/TODO.md`

### Testing
- **Frontend**: Vitest (`cd frontend && bun run test`)
- **Backend**: pytest (`cd backend && pytest`)

### Environment Requirements
- **Bun**: For frontend development (faster than npm)
- **UV**: For backend development (faster than pip)
- **Python**: 3.13+ (for backend)
- **Docker**: For full-stack development
