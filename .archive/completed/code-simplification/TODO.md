# Code Simplification Progress Tracker

Track the progress of code simplification across fermplot-redesign.

**Reference:** See `PLAN.md` for detailed file lists and execution instructions.

---

## Quick Reference

| Status | Meaning |
|--------|---------|
| ` ` | Not started |
| `~` | In progress |
| `x` | Completed |
| `-` | Skipped (no changes needed) |

---

## Frontend (frontend/src)

### Phase 1: Libraries & Hooks

| Status | Group | Description | Branch | PR |
|--------|-------|-------------|--------|-----|
| [x] | 8 | Lib (API, Errors, Utils) | `simplify/frontend-lib-api` | [#38](https://github.com/sophieships/fermplot-redesign/pull/38) |
| [x] | 9 | Validation Schemas & Tests | `simplify/frontend-lib-validation` | [#39](https://github.com/sophieships/fermplot-redesign/pull/39) |
| [x] | 10 | Keyboard Shortcuts | `simplify/frontend-lib-keyboard` | [#40](https://github.com/sophieships/fermplot-redesign/pull/40) |
| [x] | 7 | Shared Hooks | `simplify/frontend-hooks` | [#37](https://github.com/sophieships/fermplot-redesign/pull/37) |

**Verification:** `cd frontend && bun run build && bun run check && bun run typecheck`

### Phase 2: App Shell & Components

| Status | Group | Description | Branch | PR |
|--------|-------|-------------|--------|-----|
| [x] | 1 | App Shell & Root Routes | `simplify/frontend-app-shell` | [#41](https://github.com/sophieships/fermplot-redesign/pull/41) |
| [x] | 2 | Dashboard Route Pages | `simplify/frontend-dashboard-pages` | [#42](https://github.com/sophieships/fermplot-redesign/pull/42) |
| [x] | 3 | Layout & Navigation | `simplify/frontend-layout` | [#43](https://github.com/sophieships/fermplot-redesign/pull/43) |
| [x] | 4 | Dashboard Widgets | `simplify/frontend-widgets` | [#44](https://github.com/sophieships/fermplot-redesign/pull/44) |
| [x] | 5 | Modals | `simplify/frontend-modals` | [#45](https://github.com/sophieships/fermplot-redesign/pull/45) |
| [x] | 6 | UI Primitives | `simplify/frontend-ui` | [#46](https://github.com/sophieships/fermplot-redesign/pull/46) |

**Verification:** `cd frontend && bun run build && bun run check && bun run typecheck`

### Phase 3: Feature Domains

| Status | Group | Description | Branch | PR |
|--------|-------|-------------|--------|-----|
| [x] | 11 | Feature: Analytics | `simplify/frontend-feature-analytics` | [#47](https://github.com/sophieships/fermplot-redesign/pull/47) |
| [x] | 12 | Feature: Runs | `simplify/frontend-feature-runs` | [#48](https://github.com/sophieships/fermplot-redesign/pull/48) |
| [x] | 13 | Feature: Data Library | `simplify/frontend-feature-data-library` | [#49](https://github.com/sophieships/fermplot-redesign/pull/49) |
| [x] | 14 | Feature: Upload | `simplify/frontend-feature-upload` | [#50](https://github.com/sophieships/fermplot-redesign/pull/50) |
| [-] | 15 | Feature: Misc Views | `simplify/frontend-feature-misc` | Already minimal |

**Verification:** `cd frontend && bun run build && bun run check && bun run typecheck`

---

## Backend (backend/app)

| Status | Group | Description | Branch | PR |
|--------|-------|-------------|--------|-----|
| [x] | 16 | Core & App Setup | `simplify/backend-core` | [#51](https://github.com/sophieships/fermplot-redesign/pull/51) |
| [x] | 17 | Models | `simplify/backend-models` | [#52](https://github.com/sophieships/fermplot-redesign/pull/52) |
| [x] | 18 | Schemas | `simplify/backend-schemas` | [#53](https://github.com/sophieships/fermplot-redesign/pull/53) |
| [x] | 19 | API Endpoints | `simplify/backend-api` | [#54](https://github.com/sophieships/fermplot-redesign/pull/54) |
| [x] | 20 | Services | `simplify/backend-services` | [#55](https://github.com/sophieships/fermplot-redesign/pull/55) |
| [x] | 21 | Seeds | `simplify/backend-seeds` | [#56](https://github.com/sophieships/fermplot-redesign/pull/56) |

**Verification:** `cd backend && ruff check && pytest`

---

## Implementation Workflow

For each group:

1. **Create branch:**
   ```bash
   git switch main && git pull
   git switch -c simplify/<group-name>
   ```

2. **Run /code-simplifier:**
   ```
   /code-simplifier

   Target files:
   [paste file list from PLAN.md]

   Focus on simplifying code while preserving all functionality.
   ```

3. **Verify changes:**
   ```bash
   # Run the appropriate verification command for the area
   ```

4. **If verification passes:**
   ```bash
   git add -A
   git commit -m "refactor(<scope>): simplify <description>"
   git push -u origin simplify/<group-name>
   gh pr create --title "refactor(<scope>): simplify <description>" --body "..."
   ```

5. **Update this file:**
   - Change `[ ]` to `[x]` for completed group
   - Add PR link

6. **Merge PR and continue to next group**

---

## Notes

- Backend model docstrings are tied to Sphinx docs (`backend/docs/sphinx/database/models.rst`). Preserve required docstring structure.
- Use isolated worktrees if running subagents in parallel to avoid conflicts.
- Keep commits atomic and aligned to the conventional commit format in `AGENTS.md`.
