import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { metricMapping as mapping, renderWithProviders as render } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { APIError } from '@/lib/api/errors';
import { MappingReviewPanel } from '../components/mapping-review-panel';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'technician' } },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/metric-mappings',
  () =>
    ({
      metricMappingsAPI: {
        listForRun: vi.fn(),
        confirm: vi.fn(),
        update: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>
);

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn(), get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({ unitsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/units')
    >
);

vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { reprocess: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { unitsAPI } from '@/lib/api/endpoints/units';

const runId = mapping.run_id;

describe('MappingReviewPanel load errors', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [mapping],
      total: 1,
      limit: 200,
      offset: 0,
      has_more: false,
    });
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metricFixture('od_600', 'OD 600'), metricFixture('glucose', 'Glucose')],
      total: 2,
    });
    vi.mocked(metricsAPI.get).mockImplementation(async (code) => metricFixture(code, code));
    vi.mocked(unitsAPI.list).mockResolvedValue([]);
  });

  it('reports a failed mappings read and reads again on retry', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockRejectedValueOnce(
      new APIError(500, 'Server Error', { detail: 'Mappings are offline.' })
    );
    await render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Mappings are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('OD 600 (AU)')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
