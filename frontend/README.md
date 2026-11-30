# Frontend

Next.js 16 (App Router) in TypeScript strict mode. Tailwind CSS v4 with next-themes,
shadcn/ui on Radix primitives, Apache ECharts (echarts-for-react), TanStack Table and
Query, Zod for input validation and selected API responses, Vitest with happy-dom,
Tabler and Lucide icons.

## Setup

Bun installs dependencies and runs scripts; Node runs the production build.

```bash
curl -fsSL https://bun.sh/install | bash   # or: brew install oven-sh/bun/bun
cd frontend
bun install
bun run dev                                 # http://localhost:3100
```

`npm install` / `npm run <script>` work the same way if Bun is unavailable.

The dev server proxies `/api/*` to the backend (`next.config.ts` rewrites): `BACKEND_URL`
overrides the default `http://localhost:8100`, so two checkouts on one host can each run
their own backend; inside Docker `DOCKER_ENV=true` selects the compose service name. No
other environment variable is required for development; the `NEXT_PUBLIC_*` names are
listed in `../.env.example`.

## Commands

| Script | What it does |
| --- | --- |
| `bun run generate:api-types` | Write `src/lib/api/generated/openapi.d.ts` (not checked in) from `../docs/contracts/fixtures/golden/openapi.json`; `dev`, `build`, `typecheck`, and the ESLint and test scripts run it first |
| `bun run dev` | Dev server with Turbopack |
| `node node_modules/next/dist/bin/next build` | Production build; it typechecks, so generate the API types first. CI and `docker/frontend/Dockerfile` use this form; `bun run build` compiles under Bun and does not match them (#440, #450) |
| `bun run start` | Serve the production build |
| `bun run lint`, `bun run typecheck` | ESLint and feature import checks, `tsc --noEmit` |
| `bun run check`, `bun run format` | Check formatting and import order with Biome; apply both |
| `bun run test`, `bun run test:run`, `bun run test:ui` | Vitest watch; once; with UI |
| `bun run perf`, `perf:dev`, `perf:compare`, `perf:verify` | Performance scripts, see `scripts/performance/README.md` |

From the repo root, `make ci-frontend` runs the static, test and build lanes the way CI does.
Imports between features go through the target feature's root `index.ts`. Run
`make metrics-baseline` from the repo root after removing a known deep import, and commit
the updated baseline files with the change. Repo-gates compares the generated edge list
with the merge base, so new exceptions require `ratchet-loosen`.

## Layout

```
src/
├── app/          # App Router routes
├── components/   # Shared UI
├── features/     # One directory per product area (runs, comparison, upload, ...)
├── hooks/
├── lib/          # api/ (client, endpoints/, schemas), validation
└── providers/
```

Endpoint clients live in `src/lib/api/endpoints/`. `runs` and `catalogue-status` use
generated OpenAPI response types without runtime validation. The other endpoint modules
validate JSON responses with Zod. Reports lists and renders immutable publication
editions. Its routes and navigation require the default-off `reports` capability.

Configuration files: `next.config.ts`, `tsconfig.json`, `vitest.config.ts`,
`eslint.config.mjs`, `biome.json`, `components.json` (shadcn), `postcss.config.mjs`.

Under [ADR-0008](../docs/adr/0008-frontend-reads-are-client-first-with-key-factories.md),
TanStack Query loads data in the browser. The page's Server Component renders only the
shell around the client view. See `../AGENTS.md` for code rules.

## Troubleshooting

- Build failures: `rm -rf .next` and rebuild.
- Dependency problems: `rm -rf node_modules bun.lock && bun install`.
