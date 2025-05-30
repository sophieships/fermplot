import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Optimize images
  images: {
    formats: ['image/webp', 'image/avif'],
  },
  // Enable compression
  compress: true,
  // Optimize chunks
  webpack: (config, { isServer }) => {
    if (!isServer) {
      config.optimization.splitChunks = {
        ...config.optimization.splitChunks,
        cacheGroups: {
          ...config.optimization.splitChunks?.cacheGroups,
          // Separate plotly into its own chunk
          plotly: {
            test: /[\\/]node_modules[\\/](plotly\.js|react-plotly\.js)/,
            name: 'plotly',
            chunks: 'all',
            priority: 20,
          },
          // Separate ag-grid into its own chunk
          agGrid: {
            test: /[\\/]node_modules[\\/](ag-grid)/,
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
