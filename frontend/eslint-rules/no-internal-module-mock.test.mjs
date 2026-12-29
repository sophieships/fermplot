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
    'vi.mock(`@/components/charts/metric-panel`);',
    "const chart = '@/components/charts/echart'; vi.mock(chart);",
    "let target = '@/lib/download'; vi.mock(target);",
    'vi.mock();',
    'vi.spyOn();',
    "vi.mock('/srcset');",
    "import { vi as testVi } from 'vitest'; testVi.mock('sonner'); testVi.spyOn(window, 'open');",
    "import { fn as testVi } from 'vitest'; testVi.mock('@/lib/a');",
    "import { vi } from './other-runner'; vi.mock('@/lib/a');",
    "import * as other from './other-runner'; other.vi.mock('@/lib/a');",
    ...[
      'window',
      'window.location',
      'document',
      'console',
      'URL',
      'globalThis',
      'localStorage',
      'Date',
      'Math',
      'HTMLElement.prototype',
    ].map((target) => `vi.spyOn(${target}, 'method');`),
    "import { QueryClient } from '@tanstack/react-query'; vi.spyOn(new QueryClient(), 'clear');",
    "import { render } from '@/lib/a'; const { router } = render(); vi.spyOn(router, 'navigate');",
    "import { api } from '@/lib/a'; test('x', (api) => { vi.spyOn(api, 'get'); });",
    "import { api } from '@/lib/a'; vi.spyOn(window, api.name);",
    "const loop = loop.next; vi.spyOn(loop, 'get');",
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
      '/src/lib/api/client',
      '/src',
    ].map((specifier) => ({
      code: `vi.mock('${specifier}', () => ({}));`,
      errors: [{ messageId: 'internalMock', data: { specifier } }],
    })),
    ...[
      "vi.doMock('/src/lib/a');",
      "import { vi as testVi } from 'vitest'; testVi.mock('/src/lib/a');",
      "import { vi as testVi } from 'vitest'; testVi.doMock('/src/lib/a');",
      "import { vitest as testVi } from 'vitest'; testVi.mock('/src/lib/a');",
      "import * as v from 'vitest'; v.vi.mock('/src/lib/a');",
    ].map((code) => ({
      code,
      errors: [{ messageId: 'internalMock', data: { specifier: '/src/lib/a' } }],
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
    ...[
      "import { apiClient } from '@/lib/client'; vi.spyOn(apiClient, 'request');",
      "import { vi as t } from 'vitest'; import { a } from '@/lib/client'; t.spyOn(a, 'get');",
      "import * as v from 'vitest'; import { a } from '@/lib/client'; v.vi.spyOn(a, 'get');",
      "import apiClient from '@/lib/client'; vi.spyOn(apiClient, method);",
      "import * as client from '@/lib/client'; vitest.spyOn(client, 'request');",
      "import * as client from '@/lib/client'; vi['spyOn'](client.apiClient, 'request');",
      "import { Client } from '@/lib/client'; vi.spyOn(Client.prototype, 'request');",
      "import { Client } from '@/lib/client'; const c = new Client(); vi.spyOn(c, 'get');",
      "import { apiClient } from '@/lib/client'; const c = apiClient; vi.spyOn(c, 'request');",
      "import { apiClient } from '@/lib/client'; vi.spyOn(vi.mocked(apiClient), 'request');",
      "const { apiClient } = await import('@/lib/client'); vi.spyOn(apiClient, 'request');",
      "vi.spyOn(await vi.importActual('@/lib/client'), 'apiClient');",
    ].map((code) => ({
      code,
      errors: [{ messageId: 'internalSpy', data: { specifier: '@/lib/client' } }],
    })),
    {
      code: "import * as panel from '@/components/charts/metric-panel'; vi.spyOn(panel, 'Panel');",
      errors: [{ messageId: 'internalSpy' }],
    },
    {
      code: "import { helper } from '../helper'; vi.spyOn(helper, 'run');",
      errors: [{ messageId: 'internalSpy', data: { specifier: '../helper' } }],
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
