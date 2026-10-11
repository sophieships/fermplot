import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { FlatCompat } from '@eslint/eslintrc';
import noSwallowedErrors from './eslint-rules/no-swallowed-errors.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

const compat = new FlatCompat({
  baseDirectory: __dirname,
});

const eslintConfig = [
  ...compat.extends('next/core-web-vitals', 'next/typescript'),
  {
    files: ['src/**/*.ts', 'src/**/*.tsx'],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    plugins: { fermplot: { rules: { 'no-swallowed-errors': noSwallowedErrors } } },
    rules: {
      'fermplot/no-swallowed-errors': 'error',
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='lazyUpdate'], Property[key.name='lazyUpdate']",
          message:
            'lazyUpdate parks setOption until a frame arrives; with none, the chart keeps its previous frame (#449).',
        },
      ],
    },
  },
];

export default eslintConfig;
