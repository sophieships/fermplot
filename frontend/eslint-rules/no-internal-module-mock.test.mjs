import { RuleTester } from 'eslint';
import rule from './no-internal-module-mock.mjs';

const ruleTester = new RuleTester();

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
      code: "vitest.mock('@/lib/download');",
      errors: [{ messageId: 'internalMock' }],
    },
    {
      code: "vi.mock('@/lib/download'); vi.mock('sonner'); vi.mock('./run');",
      errors: [{ messageId: 'internalMock' }, { messageId: 'internalMock' }],
    },
  ],
});
