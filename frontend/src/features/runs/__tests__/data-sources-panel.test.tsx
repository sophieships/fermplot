import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { stubApiFetch } from '@/__tests__/fetch-stub';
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

  it.each(['technician'] as const)('shows the stale source badge for a %s', async (role) => {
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
  });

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
