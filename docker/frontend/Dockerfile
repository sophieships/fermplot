# Bun is the package installer only; Vite runs under Node. Bun's JavaScriptCore ignores V8
# flags, so --max-old-space-size cannot bound it, and it segfaulted under Turbopack in
# portfolio-platform (#440).

# Pinned by digest (Bun 1.3.14): a floating tag adopts releases silently.
FROM oven/bun:1@sha256:3aa040e5445efa09d75bb428a64ba50db13e2b3ac9b6b0c7f145615f62b2ee18 AS bun-src

FROM node:24-bookworm-slim AS base
WORKDIR /app

# Bun 1.3.14 links only libc/libm/libpthread/libdl and bundles its own CA roots, so no
# ca-certificates. `bun --version` fails the build here if a bump acquires a shared library.
COPY --from=bun-src /usr/local/bin/bun /usr/local/bin/bun
RUN bun --version

FROM base AS deps
COPY package.json bun.lock* ./
# devDependencies are needed for TypeScript and Tailwind during the build.
# PUPPETEER_SKIP_DOWNLOAD: the postinstall pulls ~630 MB of Chromium that every later stage inherits.
RUN PUPPETEER_SKIP_DOWNLOAD=1 bun install --frozen-lockfile

FROM deps AS development
ENV NODE_ENV=development
COPY . .

EXPOSE 3000
CMD ["node", "node_modules/vite/bin/vite.js", "--host", "0.0.0.0", "--port", "3000", "--strictPort"]

FROM deps AS builder
ENV NODE_ENV=production
COPY . .

# The named context `golden` is docs/contracts/fixtures/golden; /docs beside /app keeps the
# generator's repository-relative path to the snapshot valid.
COPY --from=golden openapi.json /docs/contracts/fixtures/golden/openapi.json
RUN bun run build
# The manifest is for the bundle budget; nginx would serve it from dist.
RUN rm -r dist/.vite

FROM nginx/nginx-unprivileged:1.31.10-alpine@sha256:0b6e0a5899ea3f5f9cb08ffa346501ffce05bc2e7b88f45e1289386667eaaf97 AS runner

USER root

# The named context `nginx-config` is docker/frontend.
COPY --from=nginx-config nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=nginx-config security-headers.conf /etc/nginx/fermplot/security-headers.conf
COPY --from=builder /app/dist /usr/share/nginx/fermplot

RUN chown -R root:root /etc/nginx && chmod -R go-w /etc/nginx
USER 101

EXPOSE 3000

# The base entrypoint's hooks can rewrite the baked-in config.
ENTRYPOINT []
CMD ["nginx", "-g", "daemon off;"]
