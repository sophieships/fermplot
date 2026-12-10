import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderPage } from '@/features/runs/__tests__/run-detail-page';
import type { curationAPI } from '@/lib/api/endpoints/curation';
import type { runsAPI } from '@/lib/api/endpoints/runs';

type FlaggedPoint = Awaited<ReturnType<typeof curationAPI.listFlaggedPoints>>['points'][number];

const state = vi.hoisted(() => ({
  getData: vi.fn<typeof runsAPI.getData>(() => new Promise(() => {})),
  listFlaggedPoints: vi.fn<typeof curationAPI.listFlaggedPoints>(),
}));

vi.mock('@/lib/api/endpoints/runs', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/lib/api/endpoints/runs')>();
  return {
    ...original,
    runsAPI: {
      ...original.runsAPI,
      getConditional: vi.fn(async () => ({
        notModified: false,
        data: runDetailFixture(),
        etag: null,
      })),
      getEvents: vi.fn().mockResolvedValue({ run_id: 'run-1', events: [], total: 0 }),
      getData: state.getData,
    },
  };
});

vi.mock('@/lib/api/endpoints/curation', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/lib/api/endpoints/curation')>();
  return {
    ...original,
    curationAPI: {
      ...original.curationAPI,
      listFlaggedPoints: state.listFlaggedPoints,
      listRunActions: vi.fn().mockResolvedValue({ total: 0, actions: [] }),
    },
  };
});

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

it('lists automatic and manual flags and opens the selected reading in Data', async () => {
  const automatic: FlaggedPoint = {
    metric_code: 'ph',
    metric_name: 'pH',
    unit: null,
    data_source_id: '37681c73-419c-4814-aabb-4f3fa7d74cf3',
    column_name: 'Acidity',
    row_index: 1,
    time_hours: 17.5,
    value: 15,
    quality: 'suspect',
    validation_flags: [
      { rule: 'above_range', severity: 'warn', message: 'Above range', params: {} },
    ],
    curation: null,
  };
  const manual: FlaggedPoint = {
    ...automatic,
    row_index: 2,
    time_hours: 18.5,
    value: 12,
    quality: 'bad',
    validation_flags: [],
    curation: {
      id: '496ed861-84e1-49d8-9baf-2966559c6500',
      action_type: 'mark_invalid',
      reason: 'Probe disconnected',
    },
  };
  state.listFlaggedPoints
    .mockResolvedValueOnce({ total: 2, limit: 50, offset: 0, points: [automatic, manual] })
    .mockResolvedValueOnce({ total: 1, limit: 50, offset: 0, points: [manual] });

  await renderPage('/runs/run-1?tab=quality');

  const table = await screen.findByRole('table', { name: 'Flagged points' });
  const ruleRow = within(table).getByRole('row', { name: /Above range/ });
  expect(within(ruleRow).getByRole('cell', { name: '17.5 h' })).toBeInTheDocument();
  expect(within(ruleRow).getByRole('cell', { name: '15' })).toBeInTheDocument();
  expect(within(ruleRow).getByText('Suspect')).toBeInTheDocument();
  expect(within(ruleRow).getByRole('link', { name: 'pH' })).toHaveAttribute(
    'href',
    expect.stringContaining('/runs/run-1?tab=data&metrics=ph&point=17.5')
  );
  expect(await screen.findByText('No curation actions recorded for this run.')).toBeInTheDocument();

  const actionRow = within(table).getByRole('row', { name: /Probe disconnected/ });
  await userEvent.click(within(actionRow).getByRole('link', { name: 'pH' }));

  expect(screen.getByRole('tab', { name: 'Data' })).toHaveAttribute('aria-selected', 'true');
  const selected = await screen.findByRole('table', { name: 'Flagged point' });
  expect(within(selected).getByRole('cell', { name: '18.5 h' })).toBeInTheDocument();
  expect(within(selected).getByRole('cell', { name: /Probe disconnected/ })).toBeInTheDocument();
  expect(state.listFlaggedPoints).toHaveBeenLastCalledWith(
    'run-1',
    expect.objectContaining({
      data_source_id: '37681c73-419c-4814-aabb-4f3fa7d74cf3',
      column_name: 'Acidity',
      row_index: 2,
    }),
    expect.anything()
  );
  await waitFor(() =>
    expect(state.getData).toHaveBeenCalledWith(
      'run-1',
      expect.objectContaining({
        metrics: ['ph'],
        start_hours: 18,
        end_hours: 19,
        quality: 'good,suspect,bad',
      }),
      expect.anything()
    )
  );
});
