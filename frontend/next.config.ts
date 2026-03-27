import type { NextConfig } from 'next';

const isDev = process.env.NODE_ENV === 'development';

const nextConfig: NextConfig = {
  output: 'standalone',
  // Enable image optimization (disable only in dev if ever needed)
  images: isDev ? { unoptimized: true } : undefined,
  // Run ESLint in builds except possibly in dev/local CI overrides
  eslint: {
    ignoreDuringBuilds: isDev,
  },
  // Enable compression
  compress: true,
  // Rewrites: proxy frontend /api/* to backend service
  async rewrites() {
    // Use environment variable to determine backend target
    // DOCKER_ENV=true for containers, undefined for local development
    const target =
      process.env.DOCKER_ENV === 'true' ? 'http://backend:8000' : 'http://localhost:8100';
    return [
      {
        source: '/api/:path*',
        destination: `${target}/api/:path*`,
      },
    ];
  },
  // Exclude large generated files from Turbopack file watching (#272)
  experimental: {
    turbo: {
      watchOptions: {
        ignored: ['**/scripts/performance/results/**'],
      },
    },
  },
  // Optimize chunks and exclude performance results from webpack watching
  webpack: (config, { isServer }) => {
    config.watchOptions = {
      ...config.watchOptions,
      ignored: [...((config.watchOptions?.ignored as string[]) || []), '**/scripts/performance/results/**'],
    };
    if (!isServer) {
      config.optimization.splitChunks = {
        ...config.optimization.splitChunks,
        cacheGroups: {
          ...config.optimization.splitChunks?.cacheGroups,
          // Separate ag-grid into its own chunk
          agGrid: {
            test: /[\\/]node_modules[\\/](ag-grid|ag-grid-community|ag-grid-react)[\\/]/,
            name: 'ag-grid',
            chunks: 'all',
            priority: 20,
          },
          // Separate large libraries
          vendor: {
            test: /[\\/]node_modules[\\/]/,
            name: 'vendor',
            chunks: 'all',
            priority: 10,
          },
        },
      };
    }
    return config;
  },
};

export default nextConfig;
