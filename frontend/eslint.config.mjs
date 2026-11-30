import nextVitals from 'eslint-config-next/core-web-vitals';
import nextTypescript from 'eslint-config-next/typescript';
import noHandwrittenResponseSchema from './eslint-rules/no-handwritten-response-schema.mjs';
import noSwallowedErrors from './eslint-rules/no-swallowed-errors.mjs';

const restrictedSyntax = [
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
];

const sharedSchemaCopies = [
  {
    selector:
      "CallExpression[callee.property.name='nonnegative'][callee.object.callee.property.name='int'][callee.object.callee.object.callee.property.name='number'][callee.object.callee.object.callee.object.name='z']",
    message: 'Use CountSchema from @/lib/validation/common.schema (#1399).',
  },
  {
    selector:
      "CallExpression[callee.property.name='uuid'][callee.object.callee.property.name='string'][callee.object.callee.object.name='z']",
    message: 'Use UuidSchema from @/lib/validation/common.schema (#1399).',
  },
];

function keyFactoryRule(feature, factory) {
  return {
    files: [`src/features/${feature}/**/*.{ts,tsx}`],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    rules: {
      'no-restricted-syntax': [
        'error',
        ...restrictedSyntax,
        ...sharedSchemaCopies,
        {
          selector: "Property[key.name='queryKey'] > ArrayExpression",
          message: `Build the key with ${factory} from src/features/${feature}/lib/query-keys.ts.`,
        },
      ],
    },
  };
}

const eslintConfig = [
  { ignores: ['src/lib/api/generated/'] },
  ...nextVitals,
  ...nextTypescript,
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      '@typescript-eslint/no-floating-promises': 'error',
      '@typescript-eslint/no-misused-promises': 'error',
      '@typescript-eslint/await-thenable': 'error',
      '@typescript-eslint/switch-exhaustiveness-check': 'error',
    },
  },
  {
    rules: {
      'react-hooks/refs': 'off', // Chart callbacks and workspace recovery need separate lifecycle changes.
      'react-hooks/set-state-in-effect': 'off', // Form resets and hydration need separate render and interaction checks.
      'react-hooks/immutability': 'off', // Polling cadence and request refs need separate cancellation checks.
      'array-callback-return': 'error',
      'no-empty-character-class': 'error',
    },
  },
  {
    plugins: {
      fermplot: {
        rules: {
          'no-handwritten-response-schema': noHandwrittenResponseSchema,
          'no-swallowed-errors': noSwallowedErrors,
        },
      },
    },
  },
  {
    files: ['src/**/*.ts', 'src/**/*.tsx'],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    rules: {
      'fermplot/no-swallowed-errors': 'error',
      'no-restricted-syntax': [
        'error',
        ...restrictedSyntax,
        ...sharedSchemaCopies,
      ],
    },
  },
  {
    files: ['src/lib/validation/common.schema.ts'],
    rules: { 'no-restricted-syntax': ['error', ...restrictedSyntax] },
  },
  {
    files: ['src/lib/api/**/*.{js,jsx,ts,tsx}'],
    ignores: ['**/*.test.*', '**/__tests__/**'],
    rules: { 'fermplot/no-handwritten-response-schema': 'error' },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/app/**', 'src/lib/navigation.tsx', 'src/proxy.ts', 'src/__tests__/proxy.test.ts'],
    rules: {
      // The base no-restricted-imports below holds the feature boundary; a second one would replace it.
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['next', 'next/*'],
              message: "Import Link, dynamic and the router hooks from '@/lib/navigation' (#2684).",
            },
          ],
        },
      ],
    },
  },
  keyFactoryRule('runs', 'runKeys'),
  keyFactoryRule('reports', 'reportKeys'),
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
