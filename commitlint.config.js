// Shared commitlint config for fermplot-redesign and portfolio-platform
// Copy to repo root as commitlint.config.js

module.exports = {
  extends: ['@commitlint/config-conventional'],
  rules: {
    'co-authored-by-agent': [2, 'always'],
  },
  plugins: [
    {
      rules: {
        'co-authored-by-agent': ({ raw, branch }) => {
          // Only enforce on agent/* branches
          const isAgentBranch =
            branch && /^agent\//.test(branch);
          if (!isAgentBranch) {
            return [true, ''];
          }
          const hasTrailer = /Co-authored-by:/m.test(raw);
          return [
            hasTrailer,
            'Agent branches must include a Co-authored-by trailer',
          ];
        },
      },
    },
  ],
};
