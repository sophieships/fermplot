import type { NextConfig } from 'next';

const isDev = process.env.NODE_ENV === 'development';
// The local gate (scripts/ci_gate.py) runs `bun run lint` and `bun run typecheck` as
// their own lane and only starts the build once that lane passed, so it sets
// CI_STATIC_CHECKED=1 to skip Next's repeat of the same analysis. Nothing else sets
// it: a bare `next build` (hosted CI, the Docker image, a developer shell) keeps both.
const staticChecked = process.env.CI_STATIC_CHECKED === '1';

const nextConfig: NextConfig = {
  output: 'standalone',
  // Enable image optimization (disable only in dev if ever needed)
  images: isDev ? { unoptimized: true } : undefined,
  // Run ESLint in builds except possibly in dev/local CI overrides
  eslint: {
    ignoreDuringBuilds: isDev || staticChecked,
  },
  typescript: {
    ignoreBuildErrors: staticChecked,
  },
  // Enable compression
  compress: true,
  // The dashboard lives at "/" -- "/dashboard" is what people type, and what older links
  // and bookmarks point at. Permanent, because the destination is not going to move again.
  async redirects() {
    return [
      {
        source: '/dashboard',
        destination: '/',
        permanent: true,
      },
    ];
  },
  // Rewrites: proxy frontend /api/* to backend service
  async rewrites() {
    // Use environment variable to determine backend target
    // DOCKER_ENV=true for containers, undefined for local development
    //
    // BACKEND_URL overrides the non-docker target so that two checkouts can run their own
    // dev stack on one host at once: parallel worktrees each need a frontend and a backend
    // on distinct ports, and a hard-coded 8100 sends both frontends at the same API.
    const target =
      process.env.DOCKER_ENV === 'true'
        ? 'http://backend:8000'
        : (process.env.BACKEND_URL ?? 'http://localhost:8100');
    return [
      {
        source: '/api/:path*',
        destination: `${target}/api/:path*`,
      },
    ];
  },
  // Next's default `ignored` is a single RegExp, and Webpack's array form takes
  // only glob strings -- the two can't be merged, so replacing it drops the
  // defaults. The first three globs restore them; without them the watcher
  // traverses node_modules/.git/.next. Performance results excluded per #272.
  webpack: (config) => {
    config.watchOptions = {
      ...config.watchOptions,
      ignored: [
        '**/node_modules/**',
        '**/.git/**',
        '**/.next/**',
        '**/scripts/performance/results/**',
      ],
    };
    return config;
  },
};

export default nextConfig;
