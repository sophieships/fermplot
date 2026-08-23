# Multi-stage build: one Node base, bun for installs, and a slim runtime that
# carries only the built output.
#
# Bun is the package installer only. Every Next.js entrypoint in this image -
# the dev server and `next build` alike - runs under real Node. Bun's
# JavaScriptCore ignores V8 flags, so a --max-old-space-size cap can never bound
# a Bun process, and Bun has segfaulted under Turbopack compile pressure in the
# sibling portfolio-platform app (its PR #429; background in #440).

# Source of the bun binary only; nothing is built in this image.
# Pinned to the multi-arch index digest of oven/bun:1 as of 2026-07-25, which is
# Bun 1.3.14. Bump deliberately; a floating tag silently adopts new releases.
FROM oven/bun:1@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS bun-src

# Node base carrying bun, shared by every stage that installs or builds.
FROM node:22-bookworm-slim AS base
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

# Bun 1.3.14 needs nothing installed alongside it here: `ldd` shows it links
# only libc, libm, libpthread and libdl, all present in node:22-bookworm-slim,
# and it bundles its own CA roots, so `bun install` reaches the registry over
# TLS without ca-certificates. `bun --version` is the guard: if a future bun
# bump acquires a shared-library dependency, the build fails here rather
# than mid-install.
COPY --from=bun-src /usr/local/bin/bun /usr/local/bin/bun
RUN bun --version

FROM base AS deps
COPY package.json bun.lock* ./
# devDependencies are installed deliberately: next build runs ESLint and the
# TypeScript and Tailwind toolchains.
#
# puppeteer's postinstall pulls ~630 MB of Chromium into /root/.cache, which
# development and builder would then inherit from this stage. Nothing in any
# image launches a browser - puppeteer is used only by scripts/performance,
# which .dockerignore keeps out of the build context.
RUN PUPPETEER_SKIP_DOWNLOAD=1 bun install --frozen-lockfile

FROM deps AS development
ENV NODE_ENV=development
COPY . .

EXPOSE 3000
CMD ["node", "node_modules/next/dist/bin/next", "dev", "--turbopack"]

FROM deps AS builder
ENV NODE_ENV=production
COPY . .

# Next inlines every process.env.NEXT_PUBLIC_* reference at compile time, so a
# value supplied to the running container can never reach built client code:
# each one has to arrive here, as a build arg, before `next build` runs (#491).
#
# An arg nobody passes resolves to an empty string, and the ENV block below then
# defines the variable as "". Every reader must therefore treat empty as absent -
# use `||` or an equality test against the wanted literal, never `??` and never
# `in process.env`, both of which would see "" as a real value and skip the
# default. scripts/check-next-public-args.sh keeps this list matched to what
# frontend/src reads, to PUBLISH_ENV_VARS in the Makefile (the names
# publish-images passes when it builds the images the deploy host pulls), and to
# .env.publish.example.
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_AUTH_MODE
ARG NEXT_PUBLIC_DOCS_URL
ARG NEXT_PUBLIC_SHOW_PLANNED_SURFACES
ARG NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_PUBLIC_AUTH_MODE=$NEXT_PUBLIC_AUTH_MODE \
    NEXT_PUBLIC_DOCS_URL=$NEXT_PUBLIC_DOCS_URL \
    NEXT_PUBLIC_SHOW_PLANNED_SURFACES=$NEXT_PUBLIC_SHOW_PLANNED_SURFACES \
    NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED=$NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED

# Invoked through Node rather than `bun run build`, which would run the whole
# compile - the most memory-intensive phase of the pipeline - under Bun.
RUN node node_modules/next/dist/bin/next build

# Production image - alpine carrying only the standalone output, no toolchain
FROM node:22-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Create non-root user
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

# Copy the built application
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000

ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

CMD ["node", "server.js"]
