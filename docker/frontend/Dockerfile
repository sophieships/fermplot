# Bun is the package installer only; every Next entrypoint runs under Node. Bun's
# JavaScriptCore ignores V8 flags, so --max-old-space-size cannot bound it, and it
# segfaulted under Turbopack in portfolio-platform (#440).

# Pinned by digest (Bun 1.3.14): a floating tag adopts releases silently.
FROM oven/bun:1@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS bun-src

FROM node:22-bookworm-slim AS base
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

# Bun 1.3.14 links only libc/libm/libpthread/libdl and bundles its own CA roots, so no
# ca-certificates. `bun --version` fails the build here if a bump acquires a shared library.
COPY --from=bun-src /usr/local/bin/bun /usr/local/bin/bun
RUN bun --version

FROM base AS deps
COPY package.json bun.lock* ./
# devDependencies are needed: next build runs ESLint, TypeScript and Tailwind.
# PUPPETEER_SKIP_DOWNLOAD: the postinstall pulls ~630 MB of Chromium that every later stage inherits.
RUN PUPPETEER_SKIP_DOWNLOAD=1 bun install --frozen-lockfile

FROM deps AS development
ENV NODE_ENV=development
COPY . .

EXPOSE 3000
CMD ["node", "node_modules/next/dist/bin/next", "dev", "--turbopack"]

FROM deps AS builder
ENV NODE_ENV=production
COPY . .

# The named context `golden` is docs/contracts/fixtures/golden; /docs beside /app keeps the
# generator's repository-relative path to the snapshot valid.
COPY --from=golden openapi.json /docs/contracts/fixtures/golden/openapi.json
RUN node scripts/generate-api-types.mjs

# NEXT_PUBLIC_* is inlined at compile time, so each value must arrive as a build arg (#491).
# An unpassed arg becomes "" in the ENV block below, so readers treat empty as absent (`||`, never `??`).
# scripts/check-next-public-args.sh keeps this list matched to frontend/src, PUBLISH_ENV_VARS and .env.publish.example.
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_AUTH_MODE
ARG NEXT_PUBLIC_DOCS_URL
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_PUBLIC_AUTH_MODE=$NEXT_PUBLIC_AUTH_MODE \
    NEXT_PUBLIC_DOCS_URL=$NEXT_PUBLIC_DOCS_URL

# Through Node, not `bun run build`: the compile must not run under Bun.
RUN node node_modules/next/dist/bin/next build

FROM node:22-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000

ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

CMD ["node", "server.js"]
