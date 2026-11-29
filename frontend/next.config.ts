import type { NextConfig } from 'next';

const isDev = process.env.NODE_ENV === 'development';
// scripts/ci_gate.py sets CI_STATIC_CHECKED=1 when typechecking runs in its own lane.
const staticChecked = process.env.CI_STATIC_CHECKED === '1';

const nextConfig: NextConfig = {
  output: 'standalone',
  images: isDev ? { unoptimized: true } : undefined,
  typescript: {
    ignoreBuildErrors: staticChecked,
  },
  compress: true,
  async headers() {
    // These pages keep the token in their URL; without this, every asset and API request
    // they make carries it in the Referer, where access logs record it.
    const noReferrer = [{ key: 'Referrer-Policy', value: 'no-referrer' }];
    return [
      { source: '/invite/accept', headers: noReferrer },
      { source: '/reset-password', headers: noReferrer },
    ];
  },
  async redirects() {
    return [
      {
        source: '/dashboard',
        destination: '/',
        permanent: true,
      },
    ];
  },
  async rewrites() {
    // BACKEND_URL overrides the non-docker target so two checkouts can run their own dev
    // stack on one host.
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
};

export default nextConfig;
