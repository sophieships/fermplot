import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  PLATE,
  seriesListing,
  splitReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { unit as unitFixture } from '../../__tests__/destination-fixtures';
import { LayoutReviewSplit } from '../layout-review-split';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  series: vi.fn(),
  split: vi.fn(),
  readSplit: vi.fn(),
}));
const runs = vi.hoisted(() => ({ list: vi.fn<typeof runsAPI.list>() }));
const experiments = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn() }));
const design = vi.hoisted(() => ({ units: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () => ({ runsAPI: runs }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: experiments }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({ experimentDesignAPI: design }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiment-design')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const STAGED = '11111111-1111-4111-8111-111111111111';
const RUN = '44444444-4444-4444-8444-444444444444';
const STUDY = '55555555-5555-4555-8555-555555555555';
const UNIT = '66666666-6666-4666-8666-666666666666';
const PROFILE: LayoutFields = {
  grammar_version: 1,
  columns: [
    { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
    { role: 'value', time_column: 0 },
    { role: 'series_key' },
  ],
  series: null,
  target: 'timeseries',
};

function openSplit(labels: string[]) {
  api.series.mockResolvedValue(seriesListing(labels));
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReviewSplit
        stagedId={STAGED}
        stem="plate"
        profile={PROFILE}
        timezone="UTC"
        onBack={vi.fn()}
      />
    </QueryClientProvider>
  );
}

const destination = (label: string) =>
  screen.getByRole('combobox', { name: `Destination of ${label}` });

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ duplicate: null, ingested_source: null });
  api.split.mockResolvedValue(splitReceipt);
});

it('sends 96 wells to new runs in one request', async () => {
  api.readSplit.mockReturnValue(new Promise(() => {}));
  openSplit(PLATE);

  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 96 runs' }));

  await waitFor(() => expect(api.readSplit).toHaveBeenCalled());
  expect(api.split).toHaveBeenCalledTimes(1);
  const [id, body, key] = api.split.mock.calls[0];
  expect([id, key]).toEqual([STAGED, expect.any(String)]);
  expect(body).toMatchObject({ layout_profile: PROFILE, timezone: 'UTC', experiment_etags: {} });
  expect(body.rows).toHaveLength(96);
  expect(body.rows[13]).toEqual({ series: 'B02', new_run_name: 'plate B02' });
});

it('refuses two rows naming the same new run before anything is sent', async () => {
  openSplit(['R1', 'R2', 'R3']);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'new' },
  });
  fireEvent.change(destination('R2'), { target: { value: 'new' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'New run name of R2' }), {
    target: { value: 'plate R1' },
  });

  expect(destination('R1')).toHaveAccessibleDescription('Another row names this new run.');
  expect(destination('R2')).toHaveAccessibleDescription('Another row names this new run.');
  expect(destination('R3')).toHaveAccessibleDescription('');
  const submit = screen.getByRole('button', { name: 'Split into 2 runs' });
  expect(submit).toBeDisabled();
  expect(submit).toHaveAccessibleDescription('Fix the marked rows.');
  expect(api.split).not.toHaveBeenCalled();
});

it('shows why the series failed to load and reads them again on retry', async () => {
  api.series.mockRejectedValueOnce(new Error('Series unavailable'));
  openSplit(['R1']);

  expect(await screen.findByText('Series unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of R1' })).toBeVisible();
});

it('shows why the run list failed and loads it again on retry', async () => {
  const failure = new Error('Run list unavailable');
  runs.list
    .mockRejectedValueOnce(failure)
    .mockRejectedValueOnce(failure)
    .mockResolvedValue({
      runs: [runListItemFixture({ id: RUN, name: 'Batch 7' })],
      total: 1,
      limit: 20,
      offset: 0,
    });
  openSplit(['R1']);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'run' },
  });
  const dialog = within(await screen.findByRole('dialog', { name: 'Run for R1' }));

  expect(await dialog.findByText('Run list unavailable')).toBeVisible();
  fireEvent.click(dialog.getByRole('button', { name: 'Retry' }));
  expect(await dialog.findByRole('radio', { name: 'Batch 7' })).toBeVisible();
});

it('shows the rows the server refuses on those rows until they change', async () => {
  api.split.mockRejectedValue(
    new APIError(422, 'Unprocessable Content', {
      detail: {
        code: 'source_file_split_invalid',
        errors: [{ pointer: '/rows/1', code: 'run_name_taken', series: 'R2' }],
        error_total: 1,
      },
    })
  );
  openSplit(['R1', 'R2']);
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 2 runs' }));

  const refusal = 'The marked rows were refused. No run was created.';
  expect(await screen.findByText(refusal)).toBeVisible();
  expect(destination('R2')).toHaveAccessibleDescription('A run already has this name.');
  expect(destination('R1')).toHaveAccessibleDescription('');
  fireEvent.change(screen.getByRole('textbox', { name: 'New run name of R2' }), {
    target: { value: 'plate R2 again' },
  });
  expect(destination('R2')).toHaveAccessibleDescription('');
  expect(screen.getByRole('button', { name: 'Split into 2 runs' })).toBeEnabled();
});

it('reads series into a run and a planned unit, and leaves the empty row out', async () => {
  runs.list.mockResolvedValue({
    runs: [runListItemFixture({ id: RUN, name: 'Batch 7' })],
    total: 1,
    limit: 20,
    offset: 0,
  });
  const study = {
    id: STUDY,
    name: 'Feed screen',
    status: 'planned',
    editable: true,
    record_revision: '3',
    planned_unit_count: 1,
    bound_unit_count: 0,
  };
  const unit = {
    id: UNIT,
    label: 'Vessel B',
    position: 1,
    sample_role: 'treatment',
    design_role: 'factorial',
    replicate_kind: 'independent',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    current_run_id: null,
    retired_at: null,
  };
  experiments.list.mockResolvedValue({ experiments: [study], total: 1, limit: 20, offset: 0 });
  experiments.get.mockResolvedValue(study);
  design.units.mockResolvedValue({
    data: { units: [unit], total: 1, limit: 20, offset: 0 },
    etag: `"experiment:${STUDY}:3"`,
  });
  openSplit(['R1', 'R2', 'R3']);

  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'run' },
  });
  const runDialog = await screen.findByRole('dialog', { name: 'Run for R1' });
  fireEvent.click(await within(runDialog).findByRole('radio', { name: 'Batch 7' }));
  fireEvent.click(within(runDialog).getByRole('button', { name: 'Use this run' }));
  fireEvent.change(destination('R2'), { target: { value: 'unit' } });
  const unitDialog = await screen.findByRole('dialog', { name: 'Planned unit for R2' });
  fireEvent.click(await within(unitDialog).findByRole('radio', { name: /^Feed screen/ }));
  fireEvent.click(await within(unitDialog).findByRole('radio', { name: /^Vessel B/ }));
  const use = within(unitDialog).getByRole('button', { name: 'Use this unit' });
  await waitFor(() => expect(use).toBeEnabled());
  fireEvent.click(use);
  fireEvent.click(screen.getByRole('button', { name: 'Split into 2 runs' }));

  await waitFor(() => expect(api.split).toHaveBeenCalledTimes(1));
  expect(api.split.mock.calls[0][1]).toMatchObject({
    rows: [
      { series: 'R1', run_id: RUN },
      { series: 'R2', destination: { experiment_id: STUDY, unit_id: UNIT } },
    ],
    experiment_etags: { [STUDY]: `"experiment:${STUDY}:3"` },
  });
});

it.each(['__proto__', 'paused'])(
  'keeps Use this unit unavailable when refreshed study state is %s',
  async (status) => {
    const study = experimentFixture({ id: STUDY, name: 'Feed screen', record_revision: '3' });
    experiments.list.mockResolvedValue({ experiments: [study], total: 1, limit: 20, offset: 0 });
    experiments.get.mockResolvedValue({ ...study, status: status as ExperimentDetail['status'] });
    design.units.mockResolvedValue({
      data: { units: [unitFixture(UNIT, { label: 'Vessel B' })], total: 1, limit: 20, offset: 0 },
      etag: `"experiment:${STUDY}:3"`,
    });
    openSplit(['R1', 'R2']);

    fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
      target: { value: 'unit' },
    });
    const dialog = within(await screen.findByRole('dialog', { name: 'Planned unit for R1' }));
    fireEvent.click(await dialog.findByRole('radio', { name: /^Feed screen/ }));
    fireEvent.click(await dialog.findByRole('radio', { name: /^Vessel B/ }));
    expect(
      await dialog.findByText('Unknown experiment status. Uploads are unavailable.')
    ).toBeVisible();
    expect(dialog.getByText('Unknown', { exact: true })).toBeVisible();
    expect(dialog.getByRole('button', { name: 'Use this unit' })).toBeDisabled();
    expect(api.split).not.toHaveBeenCalled();
  }
);
