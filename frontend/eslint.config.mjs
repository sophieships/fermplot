import { plugin as shadcn } from '@shadcn/lint';
import importPlugin from 'eslint-plugin-import';
import jsxA11y from 'eslint-plugin-jsx-a11y';
import react from 'eslint-plugin-react';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';
import noDirectSonner from './eslint-rules/no-direct-sonner.mjs';
import noHandwrittenResponseSchema from './eslint-rules/no-handwritten-response-schema.mjs';
import noHelperText from './eslint-rules/no-helper-text.mjs';
import noInternalModuleMock from './eslint-rules/no-internal-module-mock.mjs';
import noLayoutClassAssertions from './eslint-rules/no-layout-class-assertions.mjs';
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
  {
    selector: 'TSAsExpression > TSAsExpression',
    message:
      'Avoid double type assertions (as unknown as); narrow the type instead.',
  },
  ...['JSXText[value=', 'Literal[value=', 'TemplateElement[value.raw='].map((attribute) => ({
    // A refusal fallback, an Error constructor and an unparseable response are not load failures.
    selector:
      `${attribute}/(?<!answer )\\b(could not|couldn't|failed to|unable to|did not|didn't) (be )?(load|loaded|read|refresh|refreshed)\\b/i]` +
      ":not(CallExpression[callee.name='refusalMessage'] > Literal):not(NewExpression > Literal)",
    message: "Render a failed query with LoadError from '@/components/load-error' (#165).",
  })),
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

const runtimeGeometry = [
  'width',
  'min-width',
  'height',
  'left',
  'top',
  'visibility',
  'grid-template-columns',
  'transform',
  'transition',
  'break-before',
];

function keyFactoryRule(feature, factory, factoryPath) {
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
          message: `Build the key with ${factory} from ${factoryPath}.`,
        },
      ],
    },
  };
}

const eslintConfig = [
  { ignores: ['src/lib/api/generated/'] },
  {
    plugins: { react, 'react-hooks': reactHooks, import: importPlugin, 'jsx-a11y': jsxA11y },
    settings: { react: { version: 'detect' } },
    rules: {
      ...react.configs.recommended.rules,
      ...reactHooks.configs.recommended.rules,
      'import/no-anonymous-default-export': 'warn',
      'react/no-unknown-property': 'off',
      'react/react-in-jsx-scope': 'off',
      'react/prop-types': 'off',
      'react/jsx-no-target-blank': 'off',
      'jsx-a11y/alt-text': ['warn', { elements: ['img'] }],
      'jsx-a11y/aria-props': 'warn',
      'jsx-a11y/aria-proptypes': 'warn',
      'jsx-a11y/aria-unsupported-elements': 'warn',
      'jsx-a11y/role-has-required-aria-props': 'warn',
      'jsx-a11y/role-supports-aria-props': 'warn',
    },
  },
  ...tseslint.configs.recommended,
  {
    rules: {
      '@typescript-eslint/no-unused-vars': 'warn',
      '@typescript-eslint/no-unused-expressions': 'warn',
    },
  },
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
      'react-hooks/set-state-in-effect': 'error',
      'react-hooks/immutability': 'off', // Polling cadence and request refs need separate cancellation checks.
      'array-callback-return': 'error',
      'no-empty-character-class': 'error',
    },
  },
  {
    plugins: {
      fermplot: {
        rules: {
          'no-direct-sonner': noDirectSonner,
          'no-handwritten-response-schema': noHandwrittenResponseSchema,
          'no-helper-text': noHelperText,
          'no-internal-module-mock': noInternalModuleMock,
          'no-layout-class-assertions': noLayoutClassAssertions,
          'no-swallowed-errors': noSwallowedErrors,
        },
      },
    },
  },
  {
    files: ['src/**/*.{js,jsx,ts,tsx}'],
    ignores: ['src/lib/toast.ts', '**/*.test.*', '**/__tests__/**'],
    rules: { 'fermplot/no-direct-sonner': 'error' },
  },
  {
    files: ['src/**/*.test.{ts,tsx}', 'src/**/__tests__/**/*.{ts,tsx}'],
    rules: {
      'fermplot/no-internal-module-mock': 'error',
      'fermplot/no-layout-class-assertions': 'error',
    },
  },
  {
    files: ['src/**/*.ts', 'src/**/*.tsx'],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    rules: {
      '@typescript-eslint/consistent-type-assertions': [
        'error',
        { assertionStyle: 'as', objectLiteralTypeAssertions: 'never' },
      ],
      'fermplot/no-swallowed-errors': 'error',
      'fermplot/no-helper-text': 'error',
      'no-restricted-syntax': [
        'error',
        ...restrictedSyntax,
        ...sharedSchemaCopies,
      ],
    },
  },
  {
    files: ['src/**/*.ts', 'src/**/*.tsx'],
    ignores: ['src/**/*.test.ts', 'src/**/*.test.tsx', 'src/**/__tests__/**'],
    plugins: { shadcn },
    rules: {
      'shadcn/no-unknown-classes': ['error', { allow: ['toaster'] }],
      'shadcn/no-raw-colors': 'error',
      'shadcn/no-arbitrary-values': [
        'error',
        { allow: ['layout', 'ring-[3px]', 'transition-[color,box-shadow]'] },
      ],
      'shadcn/no-restyle': [
        'error',
        {
          allow: ['layout'],
          contracts: [
            {
              pattern: '^Table(Cell|Head)$',
              allow: ['layout', 'font-mono', 'tabular-nums', 'font-medium', 'space-x-*', 'space-y-*'],
            },
            { pattern: '^Input$', allow: ['layout', 'font-mono', 'tabular-nums', 'pl-7', 'pl-9'] },
            { pattern: '^PopoverContent$', allow: ['layout', 'p-0'] },
            {
              pattern: '^(Tabs|TabsContent|CardContent|CardFooter)$',
              allow: ['layout', 'space-y-*', 'gap-*'],
            },
            {
              // collapsible.tsx re-exports the Radix parts without classes, so the caller styles them.
              pattern: '^Collapsible(Trigger|Content)$',
              allow: ['layout', 'spacing', 'typography', 'color', 'shape', 'effects', 'motion'],
            },
          ],
        },
      ],
      'shadcn/require-static-classes': 'error',
      'shadcn/no-inline-styles': ['error', { allow: runtimeGeometry }],
    },
  },
  {
    files: ['src/components/ui/**'],
    rules: {
      'shadcn/no-arbitrary-values': 'off',
      'shadcn/no-restyle': 'off',
      'shadcn/require-static-classes': 'off',
    },
  },
  {
    files: ['src/components/charts/series-swatch.tsx'],
    rules: {
      'shadcn/no-inline-styles': ['error', { allow: [...runtimeGeometry, 'background-color'] }],
    },
  },
  {
    // The legend glyph takes the level's resolved series color, which no theme class can name.
    files: ['src/features/experiments/components/results-summary-plot.tsx'],
    rules: {
      'shadcn/no-inline-styles': ['error', { allow: [...runtimeGeometry, 'color'] }],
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
  keyFactoryRule('runs', 'runKeys', 'src/lib/run-query-keys.ts'),
  keyFactoryRule('reports', 'reportKeys', 'src/lib/report-query-keys.ts'),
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
