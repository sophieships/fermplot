# Implementation Guide: Branch Organization, Subagent Usage, and Commit Practices

**Companion document to**: `docs/FEATURE_ROADMAP.md`
**Created**: 2026-01-13

---

## Overview

This document outlines the implementation strategy for the FermPlot Feature Roadmap:
1. **Branch organization** - Logical grouping of work for clean PRs
2. **Subagent orchestration** - Maximizing code output per session while conserving context
3. **Commit practices** - Maintaining a clean, reviewable git history

---

## 1. Branch Organization Strategy

### Principle: Feature Branches with Chunk-Based Sub-PRs

The roadmap has 2 major features with ~23 chunks total. Use **stacked branches** for easier review.

### Branch Structure

```
main
├── feat/metric-library-schema          # Chunks 1.1-1.2 (backend schema)
│   └── feat/metric-library-api         # Chunks 1.3-1.6 (backend API)
│       └── feat/metric-library-seed    # Chunk 1.7 (seed data)
│           └── feat/metric-library-csv # Chunk 1.8 (CSV integration)
│               └── feat/metric-library-ui # Chunks 1.9-1.12 (frontend)
│
├── feat/comparison-api                  # Chunks 2.1, 2.11 (backend)
│   └── feat/comparison-ui              # Chunks 2.2-2.10 (frontend)
```

### Branch Grouping Rationale

| Branch | Chunks | Why Grouped |
|--------|--------|-------------|
| `feat/metric-library-schema` | 1.1, 1.2 | Database changes are tightly coupled; migration depends on models |
| `feat/metric-library-api` | 1.3-1.6 | API layer builds on schema; can be reviewed together |
| `feat/metric-library-seed` | 1.7 | Standalone; easy to review separately |
| `feat/metric-library-csv` | 1.8 | Integration point; high-risk, deserves focused review |
| `feat/metric-library-ui` | 1.9-1.12 | Frontend can be developed/reviewed as unit |
| `feat/comparison-api` | 2.1, 2.11 | Backend endpoints for comparison feature |
| `feat/comparison-ui` | 2.2-2.10 | Frontend comparison feature (large but cohesive) |

---

## 2. Subagent Orchestration Strategy

### Principle: One Agent Per Logical Unit, Maximum Context Efficiency

Subagents excel when given:
- **Clear, bounded scope** - One chunk or tightly related chunks
- **Sufficient context** - File paths, patterns, but not entire codebase
- **Explicit deliverables** - Files to create/modify, verification steps

### Context-Sparing Techniques

#### Technique 1: Chunk-Focused Prompts

Instead of loading entire roadmap into agent context, extract only the relevant chunk:

```
Bad (context-heavy):
"Read the entire FEATURE_ROADMAP.md and implement Chunk 1.3"

Good (context-sparse):
"Create Pydantic schemas for the Metrics API in backend/app/schemas/metrics.py.

Required schemas:
- MetricBase: display_name, description, measurement_category, etc.
- MetricCreate: extends MetricBase, no id/code
- MetricUpdate: all fields optional
- MetricResponse: includes id, code, timestamps, sub_metrics
- MetricResolveRequest/Response: for column name resolution

Key patterns from existing codebase:
- See backend/app/schemas/bioprocess.py for schema style
- Use Field(..., alias='name') for DB→API field mapping
- Use Literal types for enums

Verification: python -c 'from app.schemas.metrics import MetricCreate; print(OK)'"
```

#### Technique 2: Provide Relevant File Snippets, Not Paths

```python
# Instead of: "Look at backend/app/models/domain.py for patterns"
# Provide the actual pattern inline:

"""
Existing model pattern (from domain.py):

class MeasurementType(Base):
    __tablename__ = "measurement_types"
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    code = Column(String(50), nullable=False, unique=True)
    ...

Create MetricHierarchy following this pattern:
- Junction table for parent-child metric relationships
- Composite primary key (parent_metric_id, child_metric_id)
- priority column for ordering
"""
```

#### Technique 3: Parallel Agent Execution

When chunks are independent, launch multiple agents simultaneously:

```
Session 1: Orchestrator
├── Agent A: Chunk 1.3 (Pydantic schemas)
├── Agent B: Chunk 1.5 (MetricResolver service)
└── Agent C: Chunk 1.7 (Seed data)
    ↓
    Wait for all agents
    ↓
    Review outputs, integrate, commit
```

### Subagent Assignment Matrix

| Chunk(s) | Agent Type | Context Needed | Estimated Complexity |
|----------|------------|----------------|---------------------|
| 1.1-1.2 | Single | domain.py, alembic patterns | Medium |
| 1.3 | Single | Pydantic patterns, chunk spec | Low |
| 1.4 | Single | FastAPI patterns, main.py | Medium |
| 1.5 | Single | Chunk spec only | Medium |
| 1.6 | Single | 1.5 output, API patterns | Low |
| 1.7 | Single | Metric definitions only | Low |
| 1.8 | Single | csv_processor.py, 1.5 interface | High |
| 1.9 | Single | API client patterns | Low |
| 1.10-1.12 | Single (combined) | React patterns, shadcn/ui | High |
| 2.1 | Single | data.py patterns, chunk spec | Medium |
| 2.2-2.3 | Single (combined) | Page structure patterns | Medium |
| 2.4-2.6 | Single (combined) | ECharts patterns | High |
| 2.7-2.10 | Single (combined) | Component patterns | Medium |
| 2.11 | Single | SQL aggregation patterns | Medium |

### Recommended Agent Workflow Per Session

```
┌─────────────────────────────────────────────────────────────────┐
│ Session Start                                                    │
├─────────────────────────────────────────────────────────────────┤
│ 1. Orchestrator reads chunk requirements from roadmap            │
│ 2. Orchestrator extracts minimal context for each agent          │
│ 3. Launch parallel agents for independent chunks                 │
│                                                                  │
│    ┌──────────┐  ┌──────────┐  ┌──────────┐                     │
│    │ Agent A  │  │ Agent B  │  │ Agent C  │                     │
│    │ Chunk X  │  │ Chunk Y  │  │ Chunk Z  │                     │
│    └────┬─────┘  └────┬─────┘  └────┬─────┘                     │
│         │             │             │                            │
│         ▼             ▼             ▼                            │
│    ┌──────────────────────────────────────┐                     │
│    │ Wait for completion                   │                     │
│    └──────────────────────────────────────┘                     │
│                        │                                         │
│ 4. Orchestrator reviews outputs                                  │
│ 5. Run verification commands                                     │
│ 6. Make atomic commits per chunk                                 │
│ 7. If issues, spawn fix agent with error context                 │
│                                                                  │
│ Session End                                                      │
└─────────────────────────────────────────────────────────────────┘
```

---

## 3. Commit Strategy

### Principle: One Commit Per Logical Unit, Following CLAUDE.md Standards

From CLAUDE.md:
- **One logical change per commit**
- **Imperative mood** ("Add feature" not "Added feature")
- **50 char subject**, explain "why" in body
- **Test before committing**

### Commit Granularity: One Commit Per Chunk

```
feat(backend): add metric library schema extensions

- Add alternative_names, molar_mass, is_timeseries fields to MeasurementType
- Create MetricHierarchy junction table for sub-metrics
- Create RunMetric table for scalar metrics

Implements Chunk 1.1 from Feature Roadmap
```

**Pros**: Easy to review, revert, cherry-pick

### Agent Quality Gates (REQUIRED)

Agents MUST pass all quality gates before committing. No exceptions.

#### Backend Quality Gates

```bash
# 1. Lint check (must pass with zero errors)
cd backend && ruff check app/

# 2. Type check (if using mypy)
cd backend && mypy app/ --ignore-missing-imports

# 3. Run tests for modified modules
cd backend && pytest tests/ -v --tb=short

# 4. Verify imports work
cd backend && python -c "from app.models.domain import *; print('OK')"
```

#### Frontend Quality Gates

```bash
# 1. Lint check (must pass)
cd frontend && bun run lint

# 2. Type check (must pass)
cd frontend && bun run type-check   # or: tsc --noEmit

# 3. Run tests
cd frontend && bun run test

# 4. Build check (ensures no build errors)
cd frontend && bun run build
```

#### Test Coverage Standards

| Component | Minimum Coverage | Focus Areas |
|-----------|-----------------|-------------|
| Backend API endpoints | 80% | Happy path + error cases |
| Backend services (MetricResolver) | 90% | Edge cases, disambiguation |
| Frontend hooks | 70% | Data fetching, error states |
| Frontend components | 60% | User interactions, rendering |

**Coverage Commands**:
```bash
# Backend
cd backend && pytest --cov=app --cov-report=term-missing tests/

# Frontend
cd frontend && bun run test -- --coverage
```

### Agent Commit Instructions Template

Include these instructions when spawning implementation agents:

```markdown
## Quality & Commit Instructions

### BEFORE committing, you MUST:

1. **Run linter** - Fix all lint errors
   - Backend: `cd backend && ruff check app/ --fix`
   - Frontend: `cd frontend && bun run lint --fix`

2. **Run type check** - Fix all type errors
   - Backend: `cd backend && mypy app/`
   - Frontend: `cd frontend && tsc --noEmit`

3. **Run tests** - All tests must pass
   - Backend: `cd backend && pytest tests/ -v`
   - Frontend: `cd frontend && bun run test`

4. **Write tests for new code** - Aim for coverage targets:
   - API endpoints: 80%+
   - Services: 90%+
   - Hooks: 70%+
   - Components: 60%+

### ONLY AFTER all gates pass, commit:

1. Stage only the files you created/modified:
   git add <specific-files>

2. Create commit with this format:
   git commit -m "$(cat <<'EOF'
   <type>(<scope>): <subject under 50 chars>

   <body explaining what and why>

   Implements Chunk X.Y from Feature Roadmap
   EOF
   )"

3. Commit types:
   - `feat`: New functionality
   - `fix`: Bug fixes
   - `refactor`: Code restructuring
   - `test`: Adding tests
   - `docs`: Documentation

4. Scopes:
   - `backend`: Python/FastAPI changes
   - `frontend`: React/TypeScript changes
   - `db`: Database schema/migrations

5. Do NOT:
   - Commit code that fails lint or tests
   - Skip writing tests for new functionality
   - Combine unrelated changes
   - Use generic messages ("update files", "fix stuff")
```

### Commit Sequence for Feature 1

```
1. feat(db): add metric library fields to MeasurementType model
2. feat(db): add MetricHierarchy junction table
3. feat(db): add RunMetric table for scalar metrics
4. feat(db): add alembic migration for metric library schema
5. feat(backend): add Pydantic schemas for metrics API
6. feat(backend): implement metrics CRUD endpoints
7. feat(backend): add MetricResolver service
8. feat(backend): add metric resolution endpoint
9. feat(backend): add seed data for common bioprocess metrics
10. feat(backend): integrate MetricResolver into CSV processor
11. feat(frontend): add metrics API client
12. feat(frontend): add metrics list page
13. feat(frontend): add metric detail panel
14. feat(frontend): add metric create/edit form
```

---

## 4. Session Planning

### Recommended Session Breakdown

| Session | Chunks | Branch | Parallelizable |
|---------|--------|--------|----------------|
| 1 | 1.1, 1.2 | feat/metric-library-schema | No (sequential) |
| 2 | 1.3, 1.4, 1.5, 1.6 | feat/metric-library-api | Yes (1.3∥1.5) |
| 3 | 1.7, 1.8 | feat/metric-library-csv | Yes (1.7∥1.8) |
| 4 | 1.9, 1.10, 1.11, 1.12 | feat/metric-library-ui | Partial |
| 5 | 2.1, 2.11 | feat/comparison-api | Yes |
| 6 | 2.2, 2.3, 2.4, 2.5, 2.6 | feat/comparison-ui-charts | Partial |
| 7 | 2.7, 2.8, 2.9, 2.10 | feat/comparison-ui-integration | Yes |

### Session 2 Example: Parallel Agent Execution

```
Orchestrator spawns:
├── Agent A: "Implement Chunk 1.3 (Pydantic schemas)"
│   Context: schema patterns, field mappings
│   Output: backend/app/schemas/metrics.py
│
├── Agent B: "Implement Chunk 1.5 (MetricResolver)"
│   Context: fuzzy matching algorithm, disambiguation rules
│   Output: backend/app/services/metric_resolver.py
│
└── Wait for both...

Orchestrator continues:
├── Review outputs
├── Run verifications
├── Commit each chunk separately
│
├── Agent C: "Implement Chunk 1.4 (API endpoints)"
│   Context: Agent A output (schemas), FastAPI patterns
│   Output: backend/app/api/endpoints/metrics.py
│
├── Agent D: "Implement Chunk 1.6 (Resolution endpoint)"
│   Context: Agent B output (resolver), Agent A output (schemas)
│   Output: Addition to metrics.py
│
└── Final verification and commits
```

---

## 5. Risk Mitigation

### Risk: Agent Output Conflicts

**Problem**: Two agents modify the same file
**Mitigation**:
- Assign clear file ownership per agent
- Use orchestrator to merge if needed
- Prefer creating new files over modifying existing

### Risk: Context Drift

**Problem**: Agent loses track of project patterns
**Mitigation**:
- Include 2-3 relevant code snippets in prompt
- Reference specific line numbers for patterns
- Use verification commands as checkpoints

### Risk: Large Chunks Exhaust Context

**Problem**: Chunks 1.10-1.12 and 2.4-2.6 are large
**Mitigation**:
- Split into sub-agents if needed
- Agent A: List component + hooks
- Agent B: Detail panel
- Agent C: Form + mutations

### Risk: Code Quality Issues

**Problem**: Agents produce code that doesn't pass lint/tests
**Mitigation** (Quality-First Approach):
- **Mandatory quality gates**: Agents MUST run lint, type check, and tests before committing
- **Test-first mindset**: Agents write tests alongside implementation, not after
- **No bypass**: If quality gates fail, agent must fix before proceeding
- **Coverage targets**: Enforce minimum coverage (80% API, 90% services, 70% hooks, 60% components)

### Risk: Commit History Pollution

**Problem**: Agents make messy commits
**Mitigation**:
- Provide explicit commit template in agent prompt
- Quality gates prevent committing broken code
- Orchestrator reviews commits before push
- Use `git rebase -i` to clean up if needed

---

## 6. Decisions Made

| Question | Decision |
|----------|----------|
| Branch strategy | **Stacked branches** - 5-7 smaller PRs per feature for easier review |
| Commit granularity | **One commit per chunk** - Clean history, easy to revert |
| Error handling | **Quality-first** - Agents must pass lint/tests before committing; no broken code allowed |

---

## Summary

| Aspect | Decision |
|--------|----------|
| **Branches** | Stacked feature branches, ~5-7 per feature |
| **Agents** | One agent per chunk, parallel when independent |
| **Context** | Extract minimal context, provide patterns inline |
| **Commits** | One atomic commit per chunk, CLAUDE.md format |
| **Quality Gates** | Mandatory lint + type check + tests before commit |
| **Test Coverage** | 80% API, 90% services, 70% hooks, 60% components |
| **Sessions** | 7 sessions total |

---

## Next Steps

When ready to implement:

1. **Create first branch**: `git checkout -b feat/metric-library-schema`
2. **Spawn agent for Chunk 1.1**: Provide domain.py patterns, quality gate instructions
3. **Verify and commit**: Run quality gates, commit with chunk reference
4. **Continue to Chunk 1.2**: Migration depends on 1.1
5. **Repeat** for remaining chunks per session plan
