# Code Simplification Plan

This document outlines the file groupings and execution strategy for running `/code-simplifier` reviews across the fermplot-redesign repo.

## Overview

**Total files to review:** ~188 source files
- Frontend (frontend/src): ~163 TypeScript/TSX/CSS files
- Backend (backend/app): 25 Python files

**Strategy:** Group related files so each subagent has full context of a feature domain. Each group is processed using the `/code-simplifier` skill which analyzes code and implements simplifications.

---

## How to Execute This Plan

### Running the /code-simplifier Skill

For each group listed below, execute the following pattern:

```
/code-simplifier

Target files:
[paste the file list for the group]

Focus on simplifying code while preserving all functionality.
After making changes, verify with the appropriate test commands.
```

The `/code-simplifier` skill should:
1. Read all specified files
2. Identify complexity issues and simplification opportunities
3. Implement the changes directly
4. Report what was changed

### Verification Commands

**After every code change, run the appropriate verification:**

| Area | Verification Commands |
|------|-----------------------|
| Frontend | `cd frontend && bun run build && bun run check && bun run typecheck` |
| Frontend (tests touched) | `cd frontend && bun run test` |
| Backend | `cd backend && ruff check && pytest` |

**Critical:** If any verification fails, revert the change before proceeding.

---

## Subagent Orchestration

### Preferred Approach: Parallel Batch Execution

Since groups work on separate files and only simplify (no functional changes), run multiple `/code-simplifier` subagents in parallel within each batch, collect changes in the working tree, verify, then organize into branches for PRs.

| Batch | Groups | Area | Verification |
|-------|--------|------|--------------|
| A | 7, 8, 9, 10 | Frontend libs & hooks | `bun run build && bun run check && bun run typecheck` |
| B | 1, 2, 3, 4, 5, 6 | Frontend shell & components | `bun run build && bun run check && bun run typecheck` |
| C | 11, 12, 13, 14, 15 | Frontend features | `bun run build && bun run check && bun run typecheck` |
| D | 16, 17, 18, 19, 20, 21 | Backend | `ruff check && pytest` |

**Workflow per batch:**
1. Launch subagents in parallel for all groups in the batch
2. Collect all changes in working tree on main
3. Verify with area-specific commands
4. Create branches: stage each group's files and commit to `simplify/<group>` branch
5. Push and create PRs for each branch
6. Update TODO.md with completion status and PR links

### Alternative: Isolated Worktrees

For fully isolated parallel execution, use git worktrees:

```bash
git switch main && git pull
git worktree add ../fermplot-redesign-simplify-<group> -b simplify/<group>
# Run /code-simplifier inside that worktree
```

---

## Git Commit Strategy

### Branch Structure

```
main
  └── simplify/frontend-app-shell
  └── simplify/frontend-dashboard-pages
  └── simplify/frontend-layout
  └── simplify/frontend-widgets
  └── simplify/frontend-modals
  └── simplify/frontend-ui
  └── simplify/frontend-hooks
  └── simplify/frontend-lib-api
  └── simplify/frontend-lib-validation
  └── simplify/frontend-lib-keyboard
  └── simplify/frontend-feature-analytics
  └── simplify/frontend-feature-runs
  └── simplify/frontend-feature-data-library
  └── simplify/frontend-feature-upload
  └── simplify/frontend-feature-misc
  └── simplify/backend-core
  └── simplify/backend-models
  └── simplify/backend-schemas
  └── simplify/backend-api
  └── simplify/backend-services
  └── simplify/backend-seeds
```

### Commit Workflow for Each Group

1. **Create branch from main:**
   ```bash
   git switch main && git pull
   git switch -c simplify/<group-name>
   ```

2. **Run /code-simplifier on the group files**

3. **Verify changes don't break functionality:**
   ```bash
   # Frontend
   cd frontend && bun run build && bun run check && bun run typecheck

   # Backend
   cd backend && ruff check && pytest
   ```

4. **If verification passes, commit with descriptive message:**
   ```bash
   git add -A
   git commit -m "refactor(<scope>): simplify <description>

   - <specific change 1>
   - <specific change 2>
   - <specific change 3>

   Verified: <verification-command> passes"
   ```

5. **If verification fails:**
   ```bash
   git restore .
   # Re-run /code-simplifier with more conservative approach
   ```

6. **Push and create PR:**
   ```bash
   git push -u origin simplify/<group-name>
   gh pr create --title "refactor(<scope>): simplify <description>" --body "..."
   ```

7. **Merge PR, then update TODO.md to mark group complete**

### Commit Message Format

```
refactor(<scope>): <short description>

- Removed unused imports in <file>
- Simplified conditional logic in <function>
- Extracted repeated code into <helper>

Verified: <verification-command> passes
```

**Scopes:** `frontend`, `backend`

---

## File Groupings for Code Simplification Review

### Group 1: Frontend - App Shell & Root Routes (6 files)

```
frontend/src/app/layout.tsx
frontend/src/app/page.tsx
frontend/src/app/error.tsx
frontend/src/app/global-error.tsx
frontend/src/app/not-found.tsx
frontend/src/app/globals.css
```

**Simplification focus:** Server/client separation, error boundaries, layout composition.

---

### Group 2: Frontend - Dashboard Route Pages (12 files)

```
frontend/src/app/(dashboard)/analytics/page.tsx
frontend/src/app/(dashboard)/analytics/error.tsx
frontend/src/app/(dashboard)/analytics/demo-data/types.ts
frontend/src/app/(dashboard)/runs/page.tsx
frontend/src/app/(dashboard)/reports/page.tsx
frontend/src/app/(dashboard)/team/page.tsx
frontend/src/app/(dashboard)/projects/page.tsx
frontend/src/app/(dashboard)/data-library/page.tsx
frontend/src/app/(dashboard)/data-library/metrics/page.tsx
frontend/src/app/(dashboard)/upload/page.tsx
frontend/src/app/(dashboard)/equipment/page.tsx
frontend/src/app/(dashboard)/analytics/demo-data/bioprocess-data.json
```

**Simplification focus:** Route-level data wiring, error handling, page composition.

---

### Group 3: Frontend - Layout & Navigation (13 files)

```
frontend/src/components/app-sidebar.tsx
frontend/src/components/site-header.tsx
frontend/src/components/nav-main.tsx
frontend/src/components/nav-secondary.tsx
frontend/src/components/nav-user.tsx
frontend/src/components/nav-data.tsx
frontend/src/components/theme-provider.tsx
frontend/src/components/theme-toggle.tsx
frontend/src/components/query-provider.tsx
frontend/src/components/keyboard-shortcuts-provider.tsx
frontend/src/components/performance-monitor.tsx
frontend/src/components/error-boundary.tsx
frontend/src/components/feature-error-boundary.tsx
frontend/src/components/async-error-boundary.tsx
```

**Simplification focus:** Navigation state, provider composition, boundary ergonomics.

---

### Group 4: Frontend - Dashboard Widgets (6 files)

```
frontend/src/components/dashboard/widget-registry.tsx
frontend/src/components/dashboard/stats-cards.tsx
frontend/src/components/dashboard/sortable-widget.tsx
frontend/src/components/dashboard/quick-actions.tsx
frontend/src/components/dashboard/usage-chart.tsx
frontend/src/components/dashboard/recent-activity.tsx
```

**Simplification focus:** Widget composition, chart props, data aggregation.

---

### Group 5: Frontend - Modals (4 files)

```
frontend/src/components/modals/help-modal.tsx
frontend/src/components/modals/keyboard-shortcuts-modal.tsx
frontend/src/components/modals/search-modal.tsx
frontend/src/components/modals/settings-modal.tsx
```

**Simplification focus:** Modal state, keyboard handling, consistent layout.

---

### Group 6: Frontend - UI Primitives (19 files)

```
frontend/src/components/ui/avatar.tsx
frontend/src/components/ui/badge.tsx
frontend/src/components/ui/breadcrumb.tsx
frontend/src/components/ui/button.tsx
frontend/src/components/ui/card.tsx
frontend/src/components/ui/checkbox.tsx
frontend/src/components/ui/collapsible.tsx
frontend/src/components/ui/dialog.tsx
frontend/src/components/ui/drawer.tsx
frontend/src/components/ui/dropdown-menu.tsx
frontend/src/components/ui/input.tsx
frontend/src/components/ui/label.tsx
frontend/src/components/ui/select.tsx
frontend/src/components/ui/separator.tsx
frontend/src/components/ui/sheet.tsx
frontend/src/components/ui/sidebar.tsx
frontend/src/components/ui/skeleton.tsx
frontend/src/components/ui/table.tsx
frontend/src/components/ui/tabs.tsx
frontend/src/components/ui/toggle.tsx
frontend/src/components/ui/toggle-group.tsx
frontend/src/components/ui/tooltip.tsx
frontend/src/components/ui/sonner.tsx
```

**Simplification focus:** Component API consistency, prop cleanup, accessibility.

---

### Group 7: Frontend - Shared Hooks (2 files)

```
frontend/src/hooks/use-dashboard-layout.ts
frontend/src/hooks/use-mobile.ts
```

**Simplification focus:** Hook ergonomics and dependency clarity.

---

### Group 8: Frontend - Lib (API, Errors, Utils) (11 files)

```
frontend/src/lib/api/index.ts
frontend/src/lib/api/client.ts
frontend/src/lib/api/interceptors.ts
frontend/src/lib/api/types.ts
frontend/src/lib/api/errors.ts
frontend/src/lib/api/endpoints/analytics.ts
frontend/src/lib/api/endpoints/bioprocess.ts
frontend/src/lib/api/endpoints/equipment.ts
frontend/src/lib/api/endpoints/files.ts
frontend/src/lib/api/endpoints/metrics.ts
frontend/src/lib/error-utils.ts
frontend/src/lib/query-client.ts
frontend/src/lib/utils.ts
frontend/src/lib/metrics-admin.ts
frontend/src/lib/api/__tests__/client.test.ts
frontend/src/lib/api/__tests__/errors.test.ts
frontend/src/lib/api/__tests__/interceptors.test.ts
```

**Simplification focus:** Error handling consistency, API typing, duplication removal.

---

### Group 9: Frontend - Validation Schemas & Tests (18 files)

```
frontend/src/lib/validation/index.ts
frontend/src/lib/validation/common.schema.ts
frontend/src/lib/validation/bioprocess.schema.ts
frontend/src/lib/validation/measurement.schema.ts
frontend/src/lib/validation/metrics.schema.ts
frontend/src/lib/validation/equipment.schema.ts
frontend/src/lib/validation/project.schema.ts
frontend/src/lib/validation/report.schema.ts
frontend/src/lib/validation/file-upload.schema.ts
frontend/src/lib/validation/demo-data.schema.ts
frontend/src/lib/validation/user.schema.ts
frontend/src/lib/validation/utils.ts
frontend/src/lib/validation/__tests__/common.schema.test.ts
frontend/src/lib/validation/__tests__/bioprocess.schema.test.ts
frontend/src/lib/validation/__tests__/demo-data.schema.test.ts
frontend/src/lib/validation/__tests__/file-upload.schema.test.ts
frontend/src/lib/validation/__tests__/integration.test.ts
frontend/src/lib/validation/__tests__/utils.test.ts
```

**Simplification focus:** Schema reuse, validation helpers, test duplication.

---

### Group 10: Frontend - Keyboard Shortcuts (4 files)

```
frontend/src/lib/keyboard-shortcuts/index.ts
frontend/src/lib/keyboard-shortcuts/config.ts
frontend/src/lib/keyboard-shortcuts/types.ts
frontend/src/lib/keyboard-shortcuts/utils.ts
```

**Simplification focus:** Shortcut normalization, config reuse.

---

### Group 11: Frontend - Feature: Analytics (14 files)

```
frontend/src/features/analytics/analytics-view.tsx
frontend/src/features/analytics/analytics-view-skeleton.tsx
frontend/src/features/analytics/lib/data.ts
frontend/src/features/analytics/hooks/use-analysis.ts
frontend/src/features/analytics/hooks/use-bioprocess-data.ts
frontend/src/features/analytics/components/analysis-controls.tsx
frontend/src/features/analytics/components/analysis-section.tsx
frontend/src/features/analytics/components/analysis-results.tsx
frontend/src/features/analytics/components/bioprocess-chart-echarts.tsx
frontend/src/features/analytics/components/bioprocess-realtime-chart.tsx
frontend/src/features/analytics/components/bioprocess-grid.tsx
frontend/src/features/analytics/components/recent-activity.tsx
frontend/src/features/analytics/components/summary-metrics.tsx
```

**Simplification focus:** Data flow, chart props, component responsibilities.

---

### Group 12: Frontend - Feature: Runs (16 files)

```
frontend/src/features/runs/runs-view.tsx
frontend/src/features/runs/types/index.ts
frontend/src/features/runs/hooks/use-runs-selection.ts
frontend/src/features/runs/hooks/use-runs-filters.ts
frontend/src/features/runs/lib/grouping.ts
frontend/src/features/runs/lib/export.ts
frontend/src/features/runs/lib/mock-data.ts
frontend/src/features/runs/components/runs-table.tsx
frontend/src/features/runs/components/runs-empty-state.tsx
frontend/src/features/runs/components/runs-filters.tsx
frontend/src/features/runs/components/runs-skeleton.tsx
frontend/src/features/runs/components/group-header-renderer.tsx
frontend/src/features/runs/components/selection-toolbar.tsx
frontend/src/features/runs/__tests__/setup.ts
frontend/src/features/runs/__tests__/test-utils.tsx
frontend/src/features/runs/__tests__/integration.test.tsx
frontend/src/features/runs/__tests__/grouping.test.tsx
frontend/src/features/runs/__tests__/hooks-and-utils.test.tsx
frontend/src/features/runs/__tests__/pagination.test.tsx
frontend/src/features/runs/__tests__/selection.test.tsx
```

**Simplification focus:** Selection state, grouping logic, table rendering.

---

### Group 13: Frontend - Feature: Data Library (12 files)

```
frontend/src/features/data-library/data-library-view.tsx
frontend/src/features/data-library/types/index.ts
frontend/src/features/data-library/lib/category-helpers.ts
frontend/src/features/data-library/hooks/use-metrics-admin.ts
frontend/src/features/data-library/hooks/use-metrics.ts
frontend/src/features/data-library/hooks/use-metric-detail.ts
frontend/src/features/data-library/hooks/use-metric-mutations.ts
frontend/src/features/data-library/components/metrics-page.tsx
frontend/src/features/data-library/components/metrics-list.tsx
frontend/src/features/data-library/components/metrics-skeleton.tsx
frontend/src/features/data-library/components/metrics-empty-state.tsx
frontend/src/features/data-library/components/metric-form.tsx
frontend/src/features/data-library/components/metric-detail-panel.tsx
frontend/src/features/data-library/components/alternative-names-editor.tsx
frontend/src/features/data-library/components/sub-metrics-editor.tsx
```

**Simplification focus:** Form state, mutation hooks, list composition.

---

### Group 14: Frontend - Feature: Upload (4 files)

```
frontend/src/features/upload/upload-view.tsx
frontend/src/features/upload/upload-view-skeleton.tsx
frontend/src/features/upload/components/file-upload.tsx
frontend/src/features/upload/components/upload-status.tsx
frontend/src/features/upload/types/upload.types.ts
```

**Simplification focus:** Upload state machine, status rendering.

---

### Group 15: Frontend - Feature: Misc Views (4 files)

```
frontend/src/features/equipment/equipment-view.tsx
frontend/src/features/projects/projects-view.tsx
frontend/src/features/reports/reports-view.tsx
frontend/src/features/team/team-view.tsx
```

**Simplification focus:** View scaffolding and prop flow.

---

### Group 16: Backend - Core & App Setup (7 files)

```
backend/app/__init__.py
backend/app/main.py
backend/app/core/__init__.py
backend/app/core/csv_processor.py
backend/app/core/calculations.py
backend/app/db/__init__.py
backend/app/db/database.py
```

**Simplification focus:** Initialization, shared helpers, CSV parsing flow.

---

### Group 17: Backend - Models (3 files)

```
backend/app/models/__init__.py
backend/app/models/base.py
backend/app/models/domain.py
```

**Simplification focus:** ORM clarity, relationship setup.

---

### Group 18: Backend - Schemas (3 files)

```
backend/app/schemas/__init__.py
backend/app/schemas/bioprocess.py
backend/app/schemas/metrics.py
```

**Simplification focus:** Schema reuse, validation cleanup.

---

### Group 19: Backend - API Endpoints (7 files)

```
backend/app/api/__init__.py
backend/app/api/endpoints/__init__.py
backend/app/api/endpoints/analysis.py
backend/app/api/endpoints/data.py
backend/app/api/endpoints/docs.py
backend/app/api/endpoints/metrics.py
backend/app/api/endpoints/upload.py
```

**Simplification focus:** Endpoint consistency, dependency reuse.

---

### Group 20: Backend - Services (2 files)

```
backend/app/services/__init__.py
backend/app/services/metric_resolver.py
```

**Simplification focus:** Resolver clarity, shared helpers.

---

### Group 21: Backend - Seeds (3 files)

```
backend/app/db/seeds/__init__.py
backend/app/db/seeds/metrics.py
backend/app/db/seeds/runner.py
```

**Simplification focus:** Seeding flow, duplicate data handling.

---

## Execution Order

Process groups in this order (dependencies flow from earlier to later):

| Phase | Groups | Description | Branch Name |
|-------|--------|-------------|-------------|
| 1 | 8-10 | Frontend libs & shortcuts | `simplify/frontend-lib-api` |
| 2 | 7 | Frontend hooks | `simplify/frontend-hooks` |
| 3 | 1 | App shell & root pages | `simplify/frontend-app-shell` |
| 4 | 2 | Dashboard pages | `simplify/frontend-dashboard-pages` |
| 5 | 3 | Layout & navigation | `simplify/frontend-layout` |
| 6 | 4 | Dashboard widgets | `simplify/frontend-widgets` |
| 7 | 5 | Modals | `simplify/frontend-modals` |
| 8 | 6 | UI primitives | `simplify/frontend-ui` |
| 9 | 11 | Analytics feature | `simplify/frontend-feature-analytics` |
| 10 | 12 | Runs feature | `simplify/frontend-feature-runs` |
| 11 | 13 | Data Library feature | `simplify/frontend-feature-data-library` |
| 12 | 14 | Upload feature | `simplify/frontend-feature-upload` |
| 13 | 15 | Misc feature views | `simplify/frontend-feature-misc` |
| 14 | 17-18 | Backend models & schemas | `simplify/backend-models` |
| 15 | 19 | Backend API endpoints | `simplify/backend-api` |
| 16 | 20 | Backend services | `simplify/backend-services` |
| 17 | 16 | Backend core | `simplify/backend-core` |
| 18 | 21 | Backend seeds | `simplify/backend-seeds` |

---

## Ensuring Code Changes Don’t Break Functionality

### Pre-Change Checklist

Before running `/code-simplifier` on any group:

1. **Ensure clean working tree:**
   ```bash
   git status
   ```

2. **Run discovery for context:**
   ```bash
   bash scripts/discover.sh overview
   ```

3. **Verify tests pass before changes:**
   ```bash
   cd frontend && bun run build && bun run check && bun run typecheck
   cd backend && ruff check && pytest
   ```

### Documentation Guardrails

- `backend/app/models/*` are referenced by Sphinx (`backend/docs/sphinx/database/models.rst`).
- Maintain docstring length and Google-style formatting; do not remove Attributes sections for Tier 1 modules.

### Rollback Strategy

If a merged PR causes issues:

```bash
git revert -m 1 <merge-commit-hash>
git push
```

---

## What /code-simplifier Should Look For

### Do Simplify

1. Dead code removal
2. Overly complex conditionals
3. Duplicated logic
4. Unclear names
5. Excessive nesting
6. Redundant comments
7. Functions doing too much

### Don’t Change

1. Public API contracts without updating all callers
2. Performance-critical paths without tests/benchmarking
3. Docstring requirements for Tier 1 backend modules
4. Code that is already clear and minimal

---

## Summary

| Area | Groups | Verification |
|------|--------|--------------|
| Frontend | 1-15 | `bun run build && bun run check && bun run typecheck` |
| Backend | 16-21 | `ruff check && pytest` |

Track progress in `docs/code-simplification/TODO.md`.
