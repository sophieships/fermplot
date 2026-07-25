# Multi-stage build for production optimization
# Use Bun for package management and building, Node for production runtime

# Bun stage for dependency installation and building.
# Pinned to the multi-arch index digest of oven/bun:1 as of 2026-07-25, which is
# Bun 1.3.14. Bump deliberately; a floating tag silently adopts new releases.
FROM oven/bun:1@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS bun-base
WORKDIR /app

# Install all dependencies (dev + production)
FROM bun-base AS deps
COPY package.json bun.lock* ./
# puppeteer's postinstall pulls ~630 MB of Chromium into /root/.cache.
# Nothing in any image launches a browser - puppeteer is used only by
# scripts/performance, which .dockerignore keeps out of the build context.
RUN PUPPETEER_SKIP_DOWNLOAD=1 bun install --frozen-lockfile

# Development stage using Node with Bun for package management
FROM node:22-bookworm-slim AS development
WORKDIR /app
COPY --from=bun-base /usr/local/bin/bun /usr/local/bin/bun
COPY --from=deps /app/node_modules ./node_modules
COPY . .

ENV NEXT_TELEMETRY_DISABLED=1
ENV NODE_ENV=development

EXPOSE 3000
CMD ["node", "node_modules/next/dist/bin/next", "dev", "--turbopack"]

# Build stage - use Bun for faster builds
FROM bun-base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Set environment variables for build
ENV NEXT_TELEMETRY_DISABLED=1
ENV NODE_ENV=production

# Build application using Bun
RUN bun run build

# Production image - use Node.js for stable runtime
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
