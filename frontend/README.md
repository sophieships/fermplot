# Frontend

Next.js 16 (App Router) in TypeScript strict mode. The UI uses Tailwind CSS v4 with
next-themes, shadcn/ui on Radix primitives, and Tabler and Lucide icons. Apache ECharts
(echarts-for-react) renders charts. The frontend uses TanStack Table and Query for
data. Zod checks input and selected API responses. Vitest runs tests with happy-dom.

## Setup

Bun installs dependencies and runs scripts. Node runs the production build.

```bash
curl -fsSL https://bun.sh/install | bash   # or: brew install oven-sh/bun/bun
cd frontend
bun install
bun run dev                                 # http://localhost:3100
```

`npm install` / `npm run <script>` work the same way if Bun is unavailable.

The dev server proxies `/api/*` to the backend using `next.config.ts` rewrites.
`BACKEND_URL` overrides `http://localhost:8100` so each checkout can run its own backend.
Inside Docker, `DOCKER_ENV=true` selects the compose service name. Local development
needs no environment variables. `../.env.example` lists the `NEXT_PUBLIC_*` names.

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
validate JSON responses with Zod. The Reports area lists and renders report editions.
Its routes and navigation require the `reports` capability, which defaults to off.

Configuration files: `next.config.ts`, `tsconfig.json`, `vitest.config.ts`,
`eslint.config.mjs`, `biome.json`, `components.json` (shadcn), `postcss.config.mjs`.

Under [ADR-0008](../docs/adr/0008-the-browser-fetches-all-data.md),
TanStack Query loads data in the browser. The page's Server Component renders only the
shell around the client view. See `../AGENTS.md` for code rules.

## Reads and writes

- Workspace requests use `src/lib/api/client.ts`, which sets `X-Workspace-ID` from
  the active workspace. Session refresh uses `fetch` in `src/lib/api/auth-session.ts`.
- A page's Server Component renders only the frame around its client view. The server
  holds no workspace identity and fetches no data for the browser.
- A new read is a TanStack Query whose `queryFn` calls an endpoint module.
- A query key that holds a data revision comes from the key factory of its resource, so
  one function places the revision in the key (`runKeys` in
  `src/features/runs/lib/query-keys.ts`). ESLint refuses a literal `queryKey` array in
  `src/features/runs` and `src/features/reports`; elsewhere a key without a revision may
  be a literal array.
- Receipt-returning writes can use `useReceiptCommand` (`src/hooks/use-receipt-command.ts`),
  directly or through a feature hook such as `useRunCommand`. The hook runs one command
  at a time and keeps its key while the outcome is unknown. After success or a server
  refusal, it invalidates the query keys the caller names. Study authoring manages its
  own retry. Batch ingestion has no batch-level key and writes its result to the cache.
  `../docs/agents/write-path.md` names the rest of the chain.

## Troubleshooting

- Build failures: `rm -rf .next` and rebuild.
- Dependency problems: `rm -rf node_modules bun.lock && bun install`.
