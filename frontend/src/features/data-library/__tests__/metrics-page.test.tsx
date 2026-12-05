import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { MetricsPage } from '../components/metrics-page';

const mocks = vi.hoisted(() => ({ deleteMetric: vi.fn() }));

const metric = {
  code: 'ph',
  display_name: 'pH',
  is_active: true,
  is_reviewed: true,
  measurement_category: 'process_variable',
  description: null,
  is_timeseries: true,
  validation_min: null,
  validation_max: null,
  alternative_names: [],
  sub_metrics: [],
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
};

vi.mock('../hooks/use-metrics', () => ({
  METRIC_LIBRARY_PAGE_SIZE: 50,
  useMetrics: () => ({
    sortedGroups: [{ category: 'process_variable', label: 'Process variables', metrics: [metric] }],
    total: 1,
    offset: 0,
    setOffset: vi.fn(),
    isLoading: false,
    isError: false,
    error: null,
    setSearchQuery: vi.fn(),
    refetch: vi.fn(),
    includeInactive: false,
    setIncludeInactive: vi.fn(),
    includeUnreviewed: false,
    setIncludeUnreviewed: vi.fn(),
  }),
}));
vi.mock('../hooks/use-metrics-admin', () => ({
  useMetricsAdmin: () => ({ isAdmin: true, isLoading: false }),
}));
vi.mock('../hooks/use-metric-detail', () => ({
  useMetricDetail: () => ({ data: metric, isLoading: false, error: null }),
}));
vi.mock('../hooks/use-metric-mutations', () => ({
  useMetricMutations: () => ({
    delete: { mutate: mocks.deleteMetric },
    review: { mutate: vi.fn(), isPending: false },
  }),
}));
vi.mock('../components/metric-form', () => ({ MetricForm: () => null }));

beforeEach(() => {
  mocks.deleteMetric.mockReset();
});

async function openDeleteDialog() {
  await renderAt('/data-library/metrics', <MetricsPage />);
  await userEvent.click(screen.getByRole('button', { name: /pH/ }));
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
  return screen.getByRole('alertdialog', { name: 'Delete ph?' });
}

describe('metric delete', () => {
  it('deletes the metric only after the dialog is confirmed', async () => {
    const dialog = await openDeleteDialog();
    expect(mocks.deleteMetric).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    expect(mocks.deleteMetric).toHaveBeenCalledWith('ph', expect.anything());
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('keeps the metric when the dialog is cancelled', async () => {
    const dialog = await openDeleteDialog();

    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));

    expect(mocks.deleteMetric).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });
});
