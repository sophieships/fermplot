import type { NextConfig } from "next";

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
    return [
      {
        source: '/api/:path*',
        destination: 'http://backend:8000/api/:path*',
      },
    ];
  },
  // Optimize chunks
  webpack: (config, { isServer }) => {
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
