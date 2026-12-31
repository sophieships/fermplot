import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { RunDataSource, RunDataSourceListResponse } from '@/lib/api/endpoints/data-sources';
import { DataSourcesPanel } from '../components/data-sources-panel';

const SOURCES = '/api/runs/{run_id}/data-sources';
const ALIGNMENT = '/api/data-sources/{data_source_id}/clock-alignment';
const runId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const elapsedId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const stampedId = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const CLAIM = /elapsed time 0 h is the run's zero/i;

function source(
  id: string,
  filename: string,
  overrides: Partial<RunDataSource> = {}
): RunDataSource {
  return {
    id,
    source_type: 'csv_upload',
    source_kind: 'timeseries',
    source_name: null,
    filename,
    created_at: '2026-11-01T08:00:00Z',
    origin_provenance: 'relative_frame',
    clock_alignment: null,
    source_profile: null,
    channel_rules_revision_id: null,
    rules_stale: false,
    ...overrides,
  };
}

const ALIGNED: NonNullable<RunDataSource['clock_alignment']> = {
  kind: 'run_zero',
  actor_name: 'Dana Tech',
  declared_at: '2026-11-02T09:30:00Z',
};

function listing(...sources: RunDataSource[]): RunDataSourceListResponse {
  return { run_id: runId, data_sources: sources, total: sources.length, limit: 100, offset: 0 };
}

async function renderPanel(
  sources: RunDataSource[] | Response,
  { role = 'technician' }: { role?: TestUser['role'] } = {}
) {
  const api = stubApiFetch();
  api.on('get', SOURCES, Array.isArray(sources) ? listing(...sources) : sources);
  const onRunDataChanged = vi.fn();
  await renderApp(<DataSourcesPanel runId={runId} onRunDataChanged={onRunDataChanged} />, {
    auth: { role },
  });
  return { api, onRunDataChanged };
}

describe('DataSourcesPanel', () => {
  it('shows where a corrected clock begins and the recorded and corrected dates', async () => {
    await renderPanel([
      source(stampedId, 'restart.csv', {
        clock_review: {
          column: 0,
          row: 5,
          sha256: 'a'.repeat(64),
          recorded_at: '2000-01-01T00:00:10Z',
          start_at: '2026-01-01T00:02:00Z',
          shift_seconds: 820540910,
        },
      }),
    ]);
    expect(
      await screen.findByText(
        'Clock corrected from row 5. 1 Jan 2000, 00:00:10 UTC → 1 Jan 2026, 00:02:00 UTC (820540910 s).'
      )
    ).toBeVisible();
  });

  it('shows the original cell and time in the source omission report', async () => {
    await renderPanel([
      source(elapsedId, 'vessel.xlsx', {
        omissions: [
          {
            sheet: 'Vessel 1',
            count: 1,
            code: 'value_not_numeric',
            reason: 'is not a number',
            items: [{ cell: 'B3', row: 3, channel: 'pH', text: 'probe off', time_text: '2' }],
          },
        ],
      }),
    ]);
    await userEvent.setup().click(await screen.findByText(/1 · Vessel 1 · is not a number/));
    expect(screen.getByText('B3 · pH · “probe off” · Time 2')).toBeVisible();
  });

  it('reports a failed sources read and reads again on retry', async () => {
    const { api } = await renderPanel(refusal(500, 'Sources are offline.'));

    expect(await screen.findByRole('alert')).toHaveTextContent('Sources are offline.');
    api.on('get', SOURCES, listing(source(elapsedId, 'elapsed.csv')));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('elapsed.csv')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows an unaligned elapsed-time source as unchecked and no control for a timestamped one', async () => {
    await renderPanel([
      source(elapsedId, 'elapsed.csv'),
      source(stampedId, 'stamped.csv', { origin_provenance: null }),
    ]);

    expect(await screen.findByText('stamped.csv')).toBeInTheDocument();
    const controls = screen.getAllByRole('checkbox', { name: CLAIM });
    expect(controls).toHaveLength(1);
    expect(controls[0]).not.toBeChecked();
    expect(controls[0]).toBeEnabled();
    expect(screen.queryByText(/declared by/i)).not.toBeInTheDocument();
  });

  it('shows who declared an aligned source and when', async () => {
    await renderPanel([source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED })]);

    expect(await screen.findByRole('checkbox', { name: CLAIM })).toBeChecked();
    expect(screen.getByText(/declared by dana tech, 2 nov 2026/i)).toBeInTheDocument();
  });

  it('names the profile revision a source was read under', async () => {
    const profileId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
    await renderPanel([
      source(stampedId, 'stamped.csv', {
        origin_provenance: null,
        source_profile: {
          id: profileId,
          name: 'Bioreactor export',
          revision: { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', revision_number: 2 },
        },
      }),
      source(elapsedId, 'elapsed.csv'),
    ]);

    const profile = await screen.findByRole('link', { name: 'Bioreactor export, revision 2' });
    expect(profile).toHaveAttribute('href', `/data-library/source-profiles/${profileId}`);
    const [, stamped, elapsed] = screen.getAllByRole('row');
    expect(stamped).toHaveTextContent('Bioreactor export, revision 2');
    expect(elapsed).not.toHaveTextContent(/revision/);
  });

  it('declares the alignment with an idempotency key and reports the new revision', async () => {
    const { api, onRunDataChanged } = await renderPanel([source(elapsedId, 'elapsed.csv')]);
    api.on('put', ALIGNMENT, () => {
      api.on(
        'get',
        SOURCES,
        listing(source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED }))
      );
      return commandReceipt('data_source.clock_alignment.declare', 'data_source', elapsedId, '4');
    });

    await userEvent.click(await screen.findByRole('checkbox', { name: CLAIM }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('4'));
    const { pathParams, headers } = api.lastRequest('put', ALIGNMENT);
    expect(pathParams).toEqual({ data_source_id: elapsedId });
    expect(headers.get('Idempotency-Key')).toBeTruthy();
    expect(api.requestsTo('delete', ALIGNMENT)).toHaveLength(0);
    expect(await screen.findByText(/declared by dana tech/i)).toBeInTheDocument();
  });

  it.each(['technician', 'viewer'] as const)(
    'shows the stale source badge for a %s',
    async (role) => {
      const profileId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
      const pin = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
      const profile = {
        id: profileId,
        name: 'Bioreactor export',
        revision: { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', revision_number: 1 },
      };
      await renderPanel(
        [
          source(stampedId, 'stamped.csv', {
            source_profile: profile,
            channel_rules_revision_id: pin,
            rules_stale: true,
          }),
          source(elapsedId, 'elapsed.csv', {
            source_profile: profile,
            channel_rules_revision_id: profile.revision.id,
          }),
        ],
        { role }
      );

      expect(await screen.findByText('Rules out of date')).toBeVisible();
      const [, stale, fresh] = screen.getAllByRole('row');
      const link = within(stale).queryByRole('link', { name: 'Rules out of date' });
      if (role === 'technician') {
        expect(link).toHaveAttribute(
          'href',
          `/data-library/source-profiles/${profileId}/repair?revision=${pin}`
        );
      } else {
        expect(link).not.toBeInTheDocument();
      }
      expect(fresh).not.toHaveTextContent('Rules out of date');
    }
  );

  it('withdraws a declared alignment', async () => {
    const { api, onRunDataChanged } = await renderPanel([
      source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED }),
    ]);
    api.on('delete', ALIGNMENT, () => {
      api.on('get', SOURCES, listing(source(elapsedId, 'elapsed.csv')));
      return commandReceipt('data_source.clock_alignment.withdraw', 'data_source', elapsedId, '4');
    });

    await userEvent.click(await screen.findByRole('checkbox', { name: CLAIM }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('4'));
    const { pathParams, headers } = api.lastRequest('delete', ALIGNMENT);
    expect(pathParams).toEqual({ data_source_id: elapsedId });
    expect(headers.get('Idempotency-Key')).toBeTruthy();
    expect(api.requestsTo('put', ALIGNMENT)).toHaveLength(0);
    await waitFor(() => expect(screen.getByRole('checkbox', { name: CLAIM })).not.toBeChecked());
  });

  it('shows a viewer the state with the control disabled and why', async () => {
    const { api } = await renderPanel(
      [source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED })],
      { role: 'viewer' }
    );

    const control = await screen.findByRole('checkbox', { name: CLAIM });
    expect(control).toBeChecked();
    expect(control).toBeDisabled();
    expect(screen.getByText(/needs the technician role/i)).toBeInTheDocument();
    await userEvent.click(control);
    expect(api.requestsTo('delete', ALIGNMENT)).toHaveLength(0);
  });
});

it('shows an unrecognized clock alignment without a change control', async () => {
  const alignment = { ...ALIGNED };
  Reflect.set(alignment, 'kind', 'offset');
  await renderPanel([source(elapsedId, 'elapsed.csv', { clock_alignment: alignment })]);

  expect(await screen.findByText('Unknown clock alignment')).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: CLAIM })).toBeNull();
});

it('reviews a removal and puts the same file back within reach', async () => {
  const file = source(elapsedId, 'daily.csv');
  const { api, onRunDataChanged } = await renderPanel([file], { role: 'scientist' });
  const change = '/api/data-sources/{data_source_id}/change';
  api.on('post', '/api/data-sources/{data_source_id}/change/preview', {
    review: 'checked',
    impact: {
      run_name: 'Batch 7',
      revision: '3',
      readings: 440,
      samples: 0,
      results: 0,
      empty_metrics: ['ph'],
      cleared_samples: 1,
      cleared_fields: ['volume_ml', 'sample_ts_utc'],
      mappings: 1,
      alignments: 0,
      gas_bindings: [],
      pins: 0,
      events: 0,
      corrections: 2,
      exclusions: 1,
      notes: 0,
      retained_results: 1,
      reports: ['Day 2 (edition 1)'],
      origin_before: null,
      origin_after: null,
    },
  });
  api.on('post', change, () => {
    api.on('get', SOURCES, listing({ ...file, removed: true }));
    return commandReceipt('data_source.change', 'data_source', elapsedId, '4');
  });
  await userEvent.click(await screen.findByRole('button', { name: 'Take out of run' }));
  const dialog = within(await screen.findByRole('dialog'));
  expect(await dialog.findByText(/440 readings/)).toBeVisible();
  expect(dialog.getByText(/1 · volume \(mL\), timestamp/)).toBeVisible();
  expect(dialog.getByText(/Metrics left empty — ph/)).toBeVisible();
  expect(dialog.getByText('Day 2 (edition 1)')).toBeVisible();
  const confirm = dialog.getByRole('button', { name: 'Take out of run' });
  expect(confirm).toBeDisabled();
  await userEvent.click(dialog.getByText('Correction'));
  await userEvent.click(confirm);
  expect(await screen.findByRole('button', { name: 'Put back in run' })).toBeVisible();
  expect(onRunDataChanged).toHaveBeenCalledWith('4');
});

it('checks changed and missing readings without publishing until the scientist decides', async () => {
  const { api } = await renderPanel([source(elapsedId, 'daily.csv')], { role: 'scientist' });
  api.on(
    'post',
    '/api/source-files',
    commandReceipt('source_files.stage', 'staged_source_file', stampedId)
  );
  const preview = '/api/data-sources/{data_source_id}/change/preview';
  api.on('post', preview, {
    review: 'checked',
    impact: {
      run_name: 'Batch 7',
      revision: '3',
      readings: 3,
      samples: 0,
      results: 0,
      empty_metrics: [],
      mappings: 1,
      alignments: 0,
      gas_bindings: [],
      pins: 0,
      events: 0,
      corrections: 1,
      exclusions: 0,
      notes: 0,
      retained_results: 0,
      reports: [],
      origin_before: null,
      origin_after: null,
    },
    comparison: {
      same: 1,
      added: 2,
      missing: 1,
      changed_count: 1,
      changed: [{ column: 'pH', time: '1 h', old: 6.9, new: 7 }],
      left_behind: ['edit_value · pH, row 2'],
    },
  });
  await userEvent.upload(
    await screen.findByLabelText('New export'),
    new File(['example'], 'second.csv')
  );
  const dialog = within(await screen.findByRole('dialog'));
  expect(await dialog.findByText(/1 unchanged · 2 new · 1 changed · 1 missing/)).toBeVisible();
  await userEvent.click(dialog.getByText('Changed readings'));
  expect(dialog.getByText(/pH at 1 h — 6.9 → 7/)).toBeVisible();
  expect(dialog.getByText(/Stay with the earlier file/)).toBeVisible();
  await userEvent.click(dialog.getByRole('button', { name: 'Keep both instead' }));
  await waitFor(() =>
    expect(api.lastRequest('post', preview).body).toMatchObject({
      action: 'keep_both',
      staged_file_id: stampedId,
    })
  );
  expect(api.requestsTo('post', '/api/data-sources/{data_source_id}/change')).toHaveLength(0);
});

it('shows replacement progress and offers a failed source its way back', async () => {
  await renderPanel(
    [
      source(elapsedId, 'pending.csv', { removed: true, replacing: true }),
      source(stampedId, 'before.csv', { removed: true, replacement_error: 'Missing time column.' }),
    ],
    { role: 'scientist' }
  );
  expect(await screen.findByText(/Importing the new version/)).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'The new version could not be imported. Missing time column.'
  );
  expect(await screen.findByRole('button', { name: 'Put the old version back' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Put back in run' })).toBeNull();
});
