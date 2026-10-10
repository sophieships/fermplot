import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { UnitlessReviewNotice } from '../unitless-review-notice';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';

const state = vi.hoisted(() => ({ role: 'admin' }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ principal: { active_workspace: { role: state.role } } }),
}));
vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: { previewUnitless: vi.fn(), confirmUnitless: vi.fn() },
}));
const excluded: RunEligibilityExclusion = {
  run_id: '00000000-0000-0000-0000-000000000001',
  measurement_type_id: '00000000-0000-0000-0000-000000000002',
  acquisition_id: null,
  variable_name: 'pH',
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
    expect(screen.getByText(/pH: 24 observations withheld/)).toBeInTheDocument();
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
    await userEvent.click(screen.getByRole('button', { name: 'Review pH units' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(metricMappingsAPI.confirmUnitless).not.toHaveBeenCalled();
  });

  it('shows withheld signals to a viewer without offering consent', () => {
    state.role = 'viewer';
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    expect(screen.getByText(/pH: 24 observations withheld/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('keeps the reason visible when evidence cannot be approved', async () => {
    vi.mocked(metricMappingsAPI.previewUnitless).mockRejectedValue(
      new Error('Catalogue review required')
    );
    render(
      <UnitlessReviewNotice runId={excluded.run_id} exclusions={[excluded]} onReviewed={vi.fn()} />
    );
    await userEvent.click(screen.getByRole('button', { name: 'Review pH units' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Catalogue review required');
    expect(metricMappingsAPI.confirmUnitless).not.toHaveBeenCalled();
  });
});
