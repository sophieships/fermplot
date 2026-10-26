import { QueryClientProvider } from '@tanstack/react-query';
import { render as renderDom, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { APIError } from '@/lib/api/errors';
import type { Metric } from '@/lib/validation/metrics.schema';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';
import { UnitlessReviewNotice } from '../unitless-review-notice';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const state = vi.hoisted(() => ({ role: 'admin' }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { active_workspace: { role: state.role } },
    scopeKey: 'workspace',
  }),
}));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: {
    listUnitlessReviewable: vi.fn(),
    previewUnitless: vi.fn(),
    confirmUnitless: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>);

function render(element: ReactElement) {
  return renderDom(
    <QueryClientProvider client={createTestQueryClient()}>{element}</QueryClientProvider>
  );
}
const excluded: RunEligibilityExclusion = {
  run_id: '00000000-0000-0000-0000-000000000001',
  measurement_type_id: '00000000-0000-0000-0000-000000000002',
  acquisition_id: null,
  variable_name: 'ph',
  unit: null,
  unit_id: null,
  ineligibility_reason: 'reported_unit_missing',
  count: 24,
};
const preview = {
  manifest_digest: 'a'.repeat(64),
  observation_count: 24,
  sources: ['unitless.csv: pH'],
};

describe('explicit unitless review', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.role = 'admin';
    vi.mocked(metricsAPI.get).mockResolvedValue({ code: 'ph', display_name: 'pH' } as Metric);
    vi.mocked(metricMappingsAPI.listUnitlessReviewable).mockResolvedValue({
      metric_ids: [excluded.measurement_type_id as string],
    });
    vi.mocked(metricMappingsAPI.previewUnitless).mockResolvedValue(preview);
    vi.mocked(metricMappingsAPI.confirmUnitless).mockResolvedValue({
      data_revision: '12',
      changed_observations: 24,
    });
  });

  it('names the missing signal and requires confirmation after preview', async () => {
    const onReviewed = vi.fn();
    render(
      <UnitlessReviewNotice
        runId={excluded.run_id}
        exclusions={[excluded]}
        onReviewed={onReviewed}
      />
    );
    expect(await screen.findByText(/pH: 24 observations withheld/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Review pH units' }));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Confirm pH is unitless');
    expect(metricMappingsAPI.confirmUnitless).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Confirm unitless' }));
    await waitFor(() => expect(onReviewed).toHaveBeenCalledWith('12'));
    expect(metricMappingsAPI.confirmUnitless).toHaveBeenCalledWith(
      excluded.run_id,
      excluded.measurement_type_id,
      preview.manifest_digest
    );
  });

  it('cancels without changing evidence', async () => {
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Review pH units' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(metricMappingsAPI.confirmUnitless).not.toHaveBeenCalled();
  });

  it('shows withheld signals to a viewer without offering consent', async () => {
    state.role = 'viewer';
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    expect(await screen.findByText(/pH: 24 observations withheld/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('keeps the reason visible when evidence cannot be approved', async () => {
    vi.mocked(metricMappingsAPI.previewUnitless).mockRejectedValue(
      new Error('Catalogue review required')
    );
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Review pH units' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Catalogue review required');
    expect(metricMappingsAPI.confirmUnitless).not.toHaveBeenCalled();
  });

  it('names a refused confirmation by its code and shows an uncoded reason as sent', async () => {
    vi.mocked(metricMappingsAPI.confirmUnitless).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: { code: 'unitless_review_changed', message: 'server wording' },
      })
    );
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Review pH units' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm unitless' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The data or catalogue changed. Review the current observations again.'
    );

    vi.mocked(metricMappingsAPI.confirmUnitless).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'unitless_review_refused',
          message: 'Drain active source ingestion before applying this batch',
        },
      })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Review pH units' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm unitless' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Drain active source ingestion before applying this batch'
    );
  });

  it('lists a reviewable signal once, outside the generic withheld summary', async () => {
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    expect(await screen.findByRole('button', { name: 'Review pH units' })).toBeInTheDocument();
    expect(screen.queryByText(/withheld before quality filtering/)).not.toBeInTheDocument();
  });

  it('offers no review for a metric the catalogue does not approve as unitless', async () => {
    vi.mocked(metricMappingsAPI.listUnitlessReviewable).mockResolvedValue({ metric_ids: [] });
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    await waitFor(() => expect(metricMappingsAPI.listUnitlessReviewable).toHaveBeenCalled());
    expect(
      await screen.findByText(/24 observations withheld before quality filtering/)
    ).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByText(/source reports no unit/)).not.toBeInTheDocument();
    expect(metricMappingsAPI.previewUnitless).not.toHaveBeenCalled();
  });
});
