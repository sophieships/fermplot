import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders as render } from '@/__tests__/test-utils';
import { DataSourcesPanel } from '../components/data-sources-panel';

const auth = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: auth.role } },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/data-sources',
  () =>
    ({
      dataSourcesAPI: {
        listForRun: vi.fn(),
        declareClockAlignment: vi.fn(),
        withdrawClockAlignment: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/data-sources')>
);

import {
  type DataSourceReceipt,
  dataSourcesAPI,
  type RunDataSource,
  type RunDataSourceListResponse,
} from '@/lib/api/endpoints/data-sources';
import { APIError } from '@/lib/api/errors';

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

function receipt(operation: string): DataSourceReceipt {
  return {
    receipt_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    operation,
    idempotency_key: 'key',
    status_code: 200,
    committed_at: '2026-11-02T09:30:00Z',
    result: { kind: 'data_source', id: elapsedId, data_revision: '4' },
  };
}

async function renderPanel() {
  const onRunDataChanged = vi.fn();
  await render(<DataSourcesPanel runId={runId} onRunDataChanged={onRunDataChanged} />);
  return onRunDataChanged;
}

describe('DataSourcesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.role = 'technician';
  });

  it('reports a failed sources read and reads again on retry', async () => {
    vi.mocked(dataSourcesAPI.listForRun)
      .mockRejectedValueOnce(new APIError(500, 'Server Error', { detail: 'Sources are offline.' }))
      .mockResolvedValue(listing(source(elapsedId, 'elapsed.csv')));

    await renderPanel();

    expect(await screen.findByRole('alert')).toHaveTextContent('Sources are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('elapsed.csv')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows an unaligned elapsed-time source as unchecked and no control for a timestamped one', async () => {
    vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
      listing(
        source(elapsedId, 'elapsed.csv'),
        source(stampedId, 'stamped.csv', { origin_provenance: null })
      )
    );

    await renderPanel();

    expect(await screen.findByText('stamped.csv')).toBeInTheDocument();
    const controls = screen.getAllByRole('checkbox', { name: CLAIM });
    expect(controls).toHaveLength(1);
    expect(controls[0]).not.toBeChecked();
    expect(controls[0]).toBeEnabled();
    expect(screen.queryByText(/declared by/i)).not.toBeInTheDocument();
  });

  it('shows who declared an aligned source and when', async () => {
    vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
      listing(source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED }))
    );

    await renderPanel();

    expect(await screen.findByRole('checkbox', { name: CLAIM })).toBeChecked();
    expect(screen.getByText(/declared by dana tech, 2 nov 2026/i)).toBeInTheDocument();
  });

  it('names the profile revision a source was read under', async () => {
    const profileId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
    vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
      listing(
        source(stampedId, 'stamped.csv', {
          origin_provenance: null,
          source_profile: {
            id: profileId,
            name: 'Bioreactor export',
            revision: { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', revision_number: 2 },
          },
        }),
        source(elapsedId, 'elapsed.csv')
      )
    );

    await renderPanel();

    const profile = await screen.findByRole('link', { name: 'Bioreactor export, revision 2' });
    expect(profile).toHaveAttribute('href', `/data-library/source-profiles/${profileId}`);
    const [, stamped, elapsed] = screen.getAllByRole('row');
    expect(stamped).toHaveTextContent('Bioreactor export, revision 2');
    expect(elapsed).not.toHaveTextContent(/revision/);
  });

  it('declares the alignment with an idempotency key and reports the new revision', async () => {
    vi.mocked(dataSourcesAPI.listForRun)
      .mockResolvedValueOnce(listing(source(elapsedId, 'elapsed.csv')))
      .mockResolvedValue(listing(source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED })));
    vi.mocked(dataSourcesAPI.declareClockAlignment).mockResolvedValue(
      receipt('data_source.clock_alignment.declare')
    );
    const onRunDataChanged = await renderPanel();

    await userEvent.click(await screen.findByRole('checkbox', { name: CLAIM }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('4'));
    expect(dataSourcesAPI.declareClockAlignment).toHaveBeenCalledWith(
      elapsedId,
      expect.stringMatching(/.+/)
    );
    expect(dataSourcesAPI.withdrawClockAlignment).not.toHaveBeenCalled();
    expect(await screen.findByText(/declared by dana tech/i)).toBeInTheDocument();
  });

  it.each(['technician', 'viewer'])('shows the stale source badge for a %s', async (role) => {
    auth.role = role;
    const profileId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
    const pin = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
    const profile = {
      id: profileId,
      name: 'Bioreactor export',
      revision: { id: 'ffffffff-ffff-4fff-8fff-ffffffffffff', revision_number: 1 },
    };
    vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
      listing(
        source(stampedId, 'stamped.csv', {
          source_profile: profile,
          channel_rules_revision_id: pin,
          rules_stale: true,
        }),
        source(elapsedId, 'elapsed.csv', {
          source_profile: profile,
          channel_rules_revision_id: profile.revision.id,
        })
      )
    );

    await renderPanel();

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
    vi.mocked(dataSourcesAPI.listForRun)
      .mockResolvedValueOnce(
        listing(source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED }))
      )
      .mockResolvedValue(listing(source(elapsedId, 'elapsed.csv')));
    vi.mocked(dataSourcesAPI.withdrawClockAlignment).mockResolvedValue(
      receipt('data_source.clock_alignment.withdraw')
    );
    const onRunDataChanged = await renderPanel();

    await userEvent.click(await screen.findByRole('checkbox', { name: CLAIM }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('4'));
    expect(dataSourcesAPI.withdrawClockAlignment).toHaveBeenCalledWith(
      elapsedId,
      expect.stringMatching(/.+/)
    );
    expect(dataSourcesAPI.declareClockAlignment).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole('checkbox', { name: CLAIM })).not.toBeChecked());
  });

  it('shows a viewer the state with the control disabled and why', async () => {
    auth.role = 'viewer';
    vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
      listing(source(elapsedId, 'elapsed.csv', { clock_alignment: ALIGNED }))
    );

    await renderPanel();

    const control = await screen.findByRole('checkbox', { name: CLAIM });
    expect(control).toBeChecked();
    expect(control).toBeDisabled();
    expect(screen.getByText(/needs the technician role/i)).toBeInTheDocument();
    await userEvent.click(control);
    expect(dataSourcesAPI.withdrawClockAlignment).not.toHaveBeenCalled();
  });
});

it('shows an unrecognized clock alignment without a change control', async () => {
  const alignment = { ...ALIGNED };
  Reflect.set(alignment, 'kind', 'offset');
  vi.mocked(dataSourcesAPI.listForRun).mockResolvedValue(
    listing(source(elapsedId, 'elapsed.csv', { clock_alignment: alignment }))
  );

  await renderPanel();

  expect(await screen.findByText('Unknown clock alignment')).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: CLAIM })).toBeNull();
});
