import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { DesignUnitsPanel } from '../components/design-units-panel';
import { uploadDestinationLink } from '../lib/experiment-utils';

vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: vi.fn(), save: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

const experimentId = 'ffffffff-1111-4222-8333-444444444444';
function unit(id: string, overrides: Partial<PlannedUnit> = {}): PlannedUnit {
  return {
    id,
    current_run_id: null,
    label: null,
    position: 1,
    sample_role: 'treatment',
    design_role: 'unspecified',
    replicate_kind: 'unspecified',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    retired_at: null,
    ...overrides,
  };
}
const empty = unit('eeeeeeee-1111-4222-8333-444444444444');
const bound = unit('dddddddd-1111-4222-8333-444444444444', {
  position: 2,
  current_run_id: 'bbbbbbbb-1111-4222-8333-444444444444',
});

beforeEach(() => {
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units: [empty, bound], total: 2, limit: 20, offset: 0 },
    etag: `"experiment:${experimentId}:1"`,
  });
});

it('offers an upload entry only for an empty active unit when the caller permits it', async () => {
  await renderWithProviders(
    <DesignUnitsPanel
      experimentId={experimentId}
      active
      readOnlyReason="Only workspace scientists and administrators can edit the experiment design."
      uploadLink={(row) => uploadDestinationLink(experimentId, row.id)}
    />
  );

  const link = await screen.findByRole('link', { name: 'Upload a file into Unit at position 1' });
  expect(link).toHaveAttribute('href', `/upload?experiment_id=${experimentId}&unit_id=${empty.id}`);
  expect(screen.queryByRole('link', { name: /Upload a file into Unit at position 2/ })).toBeNull();
  expect(screen.getByRole('link', { name: 'View execution' })).toBeInTheDocument();
});

it('shows no upload entry when the caller withholds it', async () => {
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );

  await screen.findByText('Unit at position 1');
  expect(screen.queryByRole('link', { name: /Upload a file/ })).toBeNull();
});

it('offers a page edit only while the page has an active unit', async () => {
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: {
      units: [unit(empty.id, { retired_at: '2026-08-01T09:00:00Z' })],
      total: 1,
      limit: 20,
      offset: 0,
    },
    etag: `"experiment:${experimentId}:1"`,
  });
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );

  await screen.findByRole('button', { name: 'Add planned unit' });
  expect(screen.queryByRole('button', { name: 'Edit page' })).toBeNull();
});

it('saves a whole-plot label through the planned unit editor', async () => {
  vi.mocked(experimentDesignAPI.save).mockResolvedValue({
    receipt_id: empty.id,
    idempotency_key: 'ui-test',
    status_code: 200,
    operation: 'experiment.design_units.edit',
    committed_at: '2026-12-09T00:00:00Z',
    result: { kind: 'experiment', id: experimentId, record_revision: '2', context_revision: '2' },
  });
  const user = userEvent.setup();
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  await user.click(await screen.findByRole('button', { name: 'Edit Unit at position 1' }));
  await user.type(screen.getByLabelText('Whole-plot label'), 'Media batch 3');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() =>
    expect(experimentDesignAPI.save).toHaveBeenCalledWith(
      experimentId,
      'design-units',
      { units: [{ id: empty.id, whole_plot_label: 'Media batch 3' }] },
      expect.any(String),
      `"experiment:${experimentId}:1"`,
      expect.anything()
    )
  );
});
