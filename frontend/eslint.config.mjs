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
        {
          selector:
            "JSXOpeningElement[name.name='DialogContent'] > JSXAttribute[name.name='className'] Literal[value=/(^|\\s)max-w-/]",
          message:
            'Write sm:max-w-* on DialogContent; an unprefixed max-w-* loses to the base sm:max-w-lg (#905).',
        },
        {
          selector:
            "CallExpression[callee.property.name='replaceAll'][arguments.0.value='_'][arguments.1.value=' ']",
          message: "Label a code with humanizeCode from '@/lib/status' (#1400).",
        },
      ],
    },
  },
  {
    files: ['src/lib/**/*.{ts,tsx}', 'src/components/**/*.{ts,tsx}', 'src/hooks/**/*.{ts,tsx}'],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@/features/*', '**/features/*'],
              message: 'Shared lib, components and hooks code must not import a feature module (#884).',
            },
          ],
        },
      ],
    },
  },
];

export default eslintConfig;
