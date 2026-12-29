import { RuleTester } from 'eslint';
import { expect, it } from 'vitest';
import { parseAllowlist } from './internal-mock-allowlist.mjs';
import rule from './no-internal-module-mock.mjs';

const ruleTester = new RuleTester();
const listed = { filename: 'src/listed.test.ts', options: [{ 'src/listed.test.ts': 2 }] };

ruleTester.run('no-internal-module-mock', rule, {
  valid: [
    "vi.mock('sonner', () => ({ toast: {} }));",
    "vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));",
    "vi.mock('@tanstack/react-router');",
    "vi.mock('@/components/charts/echart', () => ({ EChart: () => null }));",
    "vi.mock('@/components/charts/metric-panel', () => ({ MetricPanel: () => null }));",
    "vi.mock(import('@/features/artifacts/components/artifact-chart-canvas'));",
    "vi.unmock('@/providers/auth-provider');",
    "vi.spyOn(api, 'mock');",
    "jest.mock('@/providers/auth-provider');",
    'vi.mock(specifier);',
    'vi.mock(`@/components/charts/metric-panel`);',
    "const chart = '@/components/charts/echart'; vi.mock(chart);",
    "let target = '@/lib/download'; vi.mock(target);",
    { ...listed, code: "vi.mock('@/lib/a'); vi.mock('./b'); vi.mock('sonner');" },
    'vi.mock();',
  ],
  invalid: [
    ...[
      '@/providers/auth-provider',
      '@/lib/api/endpoints/runs',
      '@/hooks/use-session-capabilities',
      '@/components/charts/metric-panel-chart',
      '@/components/charts/run-time-series-chart',
      './compare-view-fixtures',
      '../hooks/use-comparison-data',
      '../components/artifact-chart-canvas',
    ].map((specifier) => ({
      code: `vi.mock('${specifier}', () => ({}));`,
      errors: [{ messageId: 'internalMock', data: { specifier } }],
    })),
    {
      code: "vi.doMock('@/lib/download');",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vi.mock(import('@/lib/download'), async () => ({}));",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vi['mock']('@/lib/download');",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: 'vi.mock(`@/lib/api/endpoints/${name}`);',
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vi.mock(`@/components/charts/metric-panel${'-chart'}`);",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "const target = '@/lib/download'; describe('x', () => { vi.doMock(target); });",
      errors: [{ messageId: 'internalMock', data: { specifier: '@/lib/download' } }],
    },
    {
      ...listed,
      code: "vi.mock('@/lib/a'); vi.mock('./b'); vi.mock('@/lib/c');",
      errors: [{ messageId: 'internalMock', data: { specifier: '@/lib/c' } }],
    },
    {
      ...listed,
      code: "vi.mock('@/lib/a');",
      errors: [{ messageId: 'staleAllowance', data: { allowed: 2, count: 1 } }],
    },
    {
      ...listed,
      code: "vi.mock('sonner');",
      errors: [{ messageId: 'staleAllowance', data: { allowed: 2, count: 0 } }],
    },
    {
      ...listed,
      filename: 'src/unlisted.test.ts',
      code: "vi.mock('@/lib/a');",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vitest.mock('@/lib/download');",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vi.mock('@/lib/download'); vi.mock('sonner'); vi.mock('./run');",
      errors: [{ messageId: 'internalMock' }, { messageId: 'internalMock' }],
    },
  ],
});

it('reads the allowlist and refuses malformed, duplicate or unsorted lines', () => {
  expect(parseAllowlist('# note\nsrc/a.test.ts 1\nsrc/b.test.ts 12\n')).toEqual({
    'src/a.test.ts': 1,
    'src/b.test.ts': 12,
  });
  for (const line of ['src/a.test.ts', 'src/a.test.ts 0', 'src/a.test.ts -1'])
    expect(() => parseAllowlist(line)).toThrow('Malformed');
  for (const next of ['src/a.test.ts 1', 'src/b.test.ts 2'])
    expect(() => parseAllowlist(`src/b.test.ts 1\n${next}`)).toThrow('not sorted');
});
