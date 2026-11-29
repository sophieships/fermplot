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
    // Next applies matching entries in order and a later key replaces an earlier one, so
    // this entry stays first and the token pages keep no-referrer.
    const security = [
      { key: 'Strict-Transport-Security', value: 'max-age=31536000' },
      { key: 'X-Content-Type-Options', value: 'nosniff' },
      { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
      { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
      { key: 'X-Frame-Options', value: 'DENY' },
      { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
    ];
    return [
      { source: '/:path*', headers: security },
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
