# Frontend

A single-page app built by Vite, with TanStack Router, in TypeScript strict mode. The UI
uses Tailwind CSS v4, shadcn/ui on Radix primitives, and Tabler and Lucide icons. Apache ECharts
(echarts-for-react) renders charts. The frontend uses TanStack Table and Query for
data. Zod checks input and selected API responses. Vitest runs tests with happy-dom.

## Setup

Bun installs dependencies and runs scripts.

```bash
curl -fsSL https://bun.sh/install | bash   # or: brew install oven-sh/bun/bun
cd frontend
bun install
bun run dev                                 # http://localhost:3000
```

`npm install` / `npm run <script>` work the same way if Bun is unavailable.

The dev and preview servers proxy `/api/*` to the backend (`vite.config.ts`).
`BACKEND_URL` overrides `http://localhost:8100` so each checkout can run its own backend.
Inside Docker, `DOCKER_ENV=true` selects the compose service name. The build reads no
environment variables: the app asks `GET /api/auth/mode` for the auth mode before it renders.

## Commands

| Script | What it does |
| --- | --- |
| `bun run generate:api-types` | Write `src/lib/api/generated/openapi.d.ts` (not checked in) from `../docs/contracts/fixtures/golden/openapi.json`; `dev`, `build`, `typecheck`, and the ESLint and test scripts run it first |
| `bun run dev` | Vite dev server |
| `bun run build` | Static build into `dist/`; it does not typecheck |
| `bun run preview` | Serve `dist/` with the same `/api` proxy |
| `bun run lint`, `bun run typecheck` | ESLint and feature import checks, `tsc --noEmit` |
| `bun run check`, `bun run format` | Check formatting and import order with Biome; apply both |
| `bun run test`, `bun run test:run`, `bun run test:ui` | Vitest watch; once; with UI |

From the repo root, `make ci-frontend` runs the static, test and build lanes the way CI does.
Imports between features go through the target feature's root `index.ts`. Run
`make metrics-baseline` from the repo root after removing a known deep import, and commit
the updated baseline files with the change. Repo-gates compares the generated edge list
with the merge base, so new exceptions require `ratchet-loosen`.

## Layout

```
src/
├── main.tsx      # Loads the auth mode, then renders the router
├── router.tsx    # One route per page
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

Configuration files: `vite.config.ts`, `index.html`, `tsconfig.json`, `vitest.config.ts`,
`eslint.config.mjs`, `biome.json`, `components.json` (shadcn), `postcss.config.mjs`.

TanStack Query loads all workspace data in the browser (`../docs/architecture.md`). Keeping workspace fetches in the browser avoids duplicating workspace scoping and revision sync between server and client. In a signed-in application, database queries rather than initial HTML delivery dominate page latency. See `../AGENTS.md` for code rules.

## Routes and serving

- Each page is one route in `src/router.tsx`. A new page is a new route there.
- The frontend image is nginx with `dist/` (`docker/frontend/nginx.conf`). A path that is
  not a file gets `index.html`. A missing file under `/assets/` gets a 404.
- The security headers are in `docker/frontend/security-headers.conf`. The content
  security policy allows scripts only from the same origin, so `index.html` holds no
  inline script. `public/theme.js` sets the theme before the first paint.
- `src/main.tsx` reads `GET /api/auth/mode` before it renders. In `jwt` mode, a `401` from
  `/api/auth/me` on a private page sends the browser to `/login?next=<path>`.

## Reads and writes

- Workspace requests use `src/lib/api/client.ts`, which sets `X-Workspace-ID` from
  the active workspace. Session refresh uses `fetch` in `src/lib/api/auth-session.ts`.
- A new read is a TanStack Query whose `queryFn` calls an endpoint module.
- A query key that holds a data revision comes from the key factory of its resource, so
  one function places the revision in the key (`runKeys` in
  `src/lib/run-query-keys.ts`). ESLint refuses a literal `queryKey` array in
  `src/features/runs` and `src/features/reports`; elsewhere a key without a revision may
  be a literal array.
- Receipt-returning writes can use `useReceiptCommand` (`src/hooks/use-receipt-command.ts`),
  directly or through a feature hook such as `useRunCommand`. The hook runs one command
  at a time and keeps its key while the outcome is unknown. After success or a server
  refusal, it invalidates the query keys the caller names. Study authoring manages its
  own retry. Batch ingestion has no batch-level key and writes its result to the cache.
  `../docs/agents/write-path.md` names the rest of the chain.

## Troubleshooting

- Dependency problems: `rm -rf node_modules bun.lock && bun install`.
