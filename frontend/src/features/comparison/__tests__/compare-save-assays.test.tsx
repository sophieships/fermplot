import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createReceipt, kindsRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import {
  comparison,
  mockCompareRuns,
  RUN_A,
  RUN_B,
  renderView,
  series,
  session,
  setupCompareView,
} from './compare-view-fixtures';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { kinds: vi.fn(), create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/features/boards/components/add-to-board', () => ({ AddToBoard: () => null }));
vi.mock(
  '@/lib/api/endpoints/runs',
  async () => (await import('./compare-view-fixtures')).mockCompareRuns
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  async () => (await import('./compare-view-fixtures')).mockCompareMetrics
);
vi.mock(
  '@/providers/auth-provider',
  async () => (await import('./compare-view-fixtures')).mockCompareAuth
);
vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

const assay = assaySeries();
const methanol = {
  ...assay,
  descriptor: { ...assay.descriptor, metric_id: '22222222-2222-4222-8222-222222222222' },
};
const methanolMetric = {
  variable_name: 'methanol_conc',
  variable_display_name: 'Methanol',
  units: ['g/L'],
  measurement_category: 'offline_assay' as const,
  run_ids: [RUN_A],
};

describe('saving comparisons with assay series', () => {
  setupCompareView();

  it('disables saving an assay-only comparison and explains why', async () => {
    session.role = 'technician';
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics: [methanolMetric],
      assay_series: [methanol],
    });
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=methanol_conc`);

    const reason = await screen.findByText('Saved selections hold sensor channels only.');
    expect(reason).toBeVisible();
    const trigger = screen.getByRole('button', { name: 'Save as artifact' });
    expect(trigger).toBeDisabled();
    expect(trigger).toHaveAccessibleDescription('Saved selections hold sensor channels only.');
  });

  it('saves the plotted channel and names the omitted assay', async () => {
    const user = userEvent.setup();
    session.role = 'technician';
    const channel = comparison([series(RUN_A)]);
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...channel,
      metrics: [...channel.metrics, methanolMetric],
      assay_series: [methanol],
    });
    vi.mocked(artifactsAPI.kinds).mockResolvedValue(kindsRead());
    vi.mocked(artifactsAPI.create).mockResolvedValue(createReceipt('artifact'));

    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=product_concentration,methanol_conc`
    );
    const trigger = screen.getByRole('button', { name: 'Save as artifact' });
    await waitFor(() => expect(trigger).toBeEnabled());
    await user.click(trigger);
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    expect(
      dialog.getByText('The saved selection leaves out the Methanol assay series on run_a.')
    ).toBeVisible();
    const save = dialog.getByRole('button', { name: /^Save$/ });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    expect(artifactsAPI.create).toHaveBeenCalledWith(
      expect.objectContaining({
        query: expect.objectContaining({
          metric_ids: ['123e4567-e89b-42d3-a456-426614174003'],
          acquisition_ids: ['123e4567-e89b-42d3-a456-426614174001'],
        }),
      }),
      'async',
      expect.any(String)
    );
  });
});
