# Frontend

React 19 SPA built with Vite, TanStack Router/Query/Table, TypeScript strict, Tailwind CSS
v4, shadcn/ui (Radix), Apache ECharts, Zod, and Vitest (happy-dom).

## Setup and commands

```bash
curl -fsSL https://bun.sh/install | bash   # or: brew install oven-sh/bun/bun
cd frontend && bun install && bun run dev  # http://localhost:3000
```

`npm` works the same way if Bun is unavailable. Dev/preview servers proxy `/api/*` to
`BACKEND_URL` (default `http://localhost:8100`; inside Docker `DOCKER_ENV=true` selects
the Compose service). The build bakes in no env vars; `src/main.tsx` fetches
`GET /api/auth/mode` before rendering.

| Script | Purpose |
| --- | --- |
| `bun run generate:api-types` | Generate `src/lib/api/generated/openapi.d.ts` (gitignored) from `../docs/contracts/fixtures/golden/openapi.json` (auto-run by `dev`/`build`/`typecheck`/lint/test) |
| `bun run dev` / `bun run preview` | Dev server / serve `dist/` with `/api` proxy |
| `bun run build` | Production build into `dist/` (does not typecheck) |
| `bun run lint` / `bun run typecheck` | ESLint + feature import boundaries / `tsc --noEmit` |
| `bun run check` / `bun run format` | Biome format/import check and fix |
| `bun run test` / `bun run test:run` | Vitest watch / single run |

From repo root, `make ci-frontend` runs static, test, and build lanes. Cross-feature
imports must go through the target feature's `index.ts` (run `make metrics-baseline` after
removing a legacy deep import; new exceptions require `ratchet-loosen`).

## Architecture and conventions

```
src/
├── main.tsx, router.tsx   # Auth-mode boot + route table
├── components/            # Shared UI
├── features/              # Product areas (runs, comparison, upload, ...)
├── hooks/, providers/
└── lib/                   # api/ (client, endpoints/, schemas), validation
```

- **SPA & serving:** Workspace fetches stay in the browser via TanStack Query rather than
  SSR to avoid duplicating workspace scoping and revision sync (`../docs/architecture.md`).
  Production nginx (`docker/frontend/nginx.conf`, `security-headers.conf`) serves `dist/`
  with strict same-origin CSP (no inline scripts in `index.html`; `public/theme.js` sets
  theme before first paint).
- **API reads & writes:** Workspace calls use `src/lib/api/client.ts` (attaching
  `X-Workspace-ID`); auth refresh uses `src/lib/api/auth-session.ts`. Revision-keyed
  queries must use resource key factories (`runKeys` in `src/lib/run-query-keys.ts`;
  ESLint blocks literal `queryKey` arrays in `src/features/runs` and `src/features/reports`).
  Receipt-returning writes use `useReceiptCommand` (`src/hooks/use-receipt-command.ts`).
  See `../AGENTS.md` for OpenAPI response-type migration (#53) and UI copy rules.
- **Troubleshooting:** Dependency issues: `rm -rf node_modules bun.lock && bun install`.
