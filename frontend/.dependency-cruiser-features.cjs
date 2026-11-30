const { options } = require('./.dependency-cruiser.cjs');

module.exports = {
  forbidden: [
    {
      name: 'no-cross-feature-internals',
      severity: 'error',
      from: { path: '^src/features/([^/]+)/' },
      to: {
        path: '^src/features/[^/]+/',
        pathNot: '^src/features/(?:$1/|[^/]+/index\\.ts$)',
      },
    },
  ],
  options: { ...options, includeOnly: '^src/features/' },
};
