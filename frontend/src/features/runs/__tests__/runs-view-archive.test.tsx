import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders } from '@/__tests__/test-utils';
import { toast } from '@/__tests__/toast-mock';
import { preloadRunsTable } from '@/features/runs/__tests__/runs-table-preload';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import RunsView from '../runs-view';

const authMocks = vi.hoisted(() => ({ role: 'admin' }));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        list: vi.fn(),
        facets: vi.fn(),
        archive: vi.fn(),
        summary: vi.fn(),
      },
      metricColumnParam: (code: string, aggregation: string) => `metric:${code}:${aggregation}`,
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn(async () => ({ metrics: [], total: 0, limit: 200, offset: 0 })) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: { list: vi.fn(async () => []) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: authMocks.role }, workspaces: [] },
  }),
}));

const archiveReceipt = {
  receipt_id: '11111111-1111-4111-8111-111111111111',
  operation: 'run.archive' as const,
  idempotency_key: 'ui-test',
  status_code: 200,
  committed_at: '2026-08-17T00:00:00Z',
  result: { kind: 'run' as const, id: '22222222-2222-4222-8222-222222222222', data_revision: '0' },
};
const EMPTY_SUMMARY_RESPONSE = { sparkline_metric: null, columns: [], runs: [] };
const EMPTY_FACETS_RESPONSE = { facets: emptyRunFacets, total: 0 };

preloadRunsTable();

function renderRuns() {
  return renderWithProviders(<RunsView />, { url: '/runs' });
}

describe('RunsViewContent bulk archive', () => {
  function listOf(names: string[]) {
    return {
      runs: names.map((name, index) =>
        runListItemFixture({
          id: `run-${index}`,
          name,
          status: RunStatus.COMPLETED,
          created_at: '2026-01-01T00:00:00Z',
        })
      ),
      total: names.length,
      limit: 50,
      offset: 0,
    };
  }

  async function openArchiveDialog(
    user: ReturnType<typeof userEvent.setup>,
    reasonLabel = 'Cleanup',
    note = 'Superseded'
  ) {
    await user.click(screen.getByTestId('archive-runs-button'));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('radio', { name: reasonLabel }));
    if (note) {
      await user.type(
        within(dialog).getByLabelText(
          reasonLabel === 'Other' ? 'Note (required)' : 'Note (optional)'
        ),
        note
      );
    }
    return dialog;
  }

  async function selectAllAndOpenDialog(names: string[]) {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(names));
    await renderRuns();
    await screen.findByRole('checkbox', { name: `Select ${names.at(-1)}` });
    await user.click(screen.getByRole('checkbox', { name: 'Select all runs on this page' }));
    await openArchiveDialog(user);
    return user;
  }

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.archive).mockReset().mockResolvedValue(archiveReceipt);
    authMocks.role = 'admin';
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('names the selected runs and archives nothing until confirmed', async () => {
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByText('Archive 2 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run One')).toBeInTheDocument();
    expect(within(dialog).getByText('Run Two')).toBeInTheDocument();
    expect(runsAPI.archive).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Archive runs' }));
    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
  });

  it('counts the overflow instead of listing every selected run', async () => {
    await selectAllAndOpenDialog(Array.from({ length: 12 }, (_, i) => `Run ${i}`));

    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByText('Archive 12 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run 9')).toBeInTheDocument();
    expect(within(dialog).queryByText('Run 10')).not.toBeInTheDocument();
    expect(within(dialog).getByText('and 2 more')).toBeInTheDocument();
  });

  it('archives each run and refetches the list and its facets', async () => {
    vi.mocked(runsAPI.archive).mockResolvedValue(archiveReceipt);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;
    const facetCallsBefore = vi.mocked(runsAPI.facets).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
    expect(runsAPI.archive).toHaveBeenNthCalledWith(
      1,
      'run-0',
      expect.stringMatching(/^ui-/),
      { change_reason: 'cleanup', change_reason_note: 'Superseded' },
      'Superseded'
    );
    expect(runsAPI.archive).toHaveBeenNthCalledWith(
      2,
      'run-1',
      expect.stringMatching(/^ui-/),
      { change_reason: 'cleanup', change_reason_note: 'Superseded' },
      'Superseded'
    );
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    expect(vi.mocked(runsAPI.facets).mock.calls.length).toBeGreaterThan(facetCallsBefore);
    expect(toast.success).toHaveBeenCalledWith('Archived 2 runs.');
  });

  it('summarises a partial failure rather than reporting nothing', async () => {
    vi.mocked(runsAPI.archive)
      .mockResolvedValueOnce(archiveReceipt)
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(archiveReceipt);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two', 'Run Three']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Archived 2 of 3 runs. boom (Run Two)')
    );
    expect(toast.success).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('1 of 12 selected');
  });

  const lost = new TypeError('Connection lost');
  const denied = new APIError(403, 'Forbidden', {
    detail: { code: 'workspace_permission_denied' },
  });

  it.each([
    ['reuses each lost response key for the same reason', 'Superseded', lost, true],
    ['uses a new key for a changed reason', 'Probe drift', lost, false],
    ['uses a new key after a confirmed refusal', 'Superseded', denied, false],
    ['reuses each key after a 429', 'Superseded', new APIError(429, 'Too Many Requests'), true],
    [
      'reuses each key after command_busy',
      'Superseded',
      new APIError(409, 'Conflict', { detail: { code: 'command_busy' } }),
      true,
    ],
  ] as const)('%s', async (_name, reason, failure, reuses) => {
    const archive = vi.mocked(runsAPI.archive);
    const names = ['Run One', 'Run Two', 'Run Three'];
    const user = await selectAllAndOpenDialog(names);
    archive
      .mockResolvedValueOnce(archiveReceipt)
      .mockRejectedValueOnce(failure)
      .mockRejectedValueOnce(failure);
    const list = listOf(names);
    const runs = failure === lost ? [] : list.runs.slice(1);
    vi.mocked(runsAPI.list).mockResolvedValue({ ...list, runs, total: runs.length });

    await user.click(screen.getByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Archived 1 of 3 runs.'))
    );
    if (failure === lost)
      await waitFor(() =>
        expect(screen.queryByRole('link', { name: 'Run Two' })).not.toBeInTheDocument()
      );
    const retry = await openArchiveDialog(user, 'Cleanup', reason);
    expect(retry).toHaveAccessibleName('Archive 2 runs?');
    await user.click(within(retry).getByRole('button', { name: 'Archive runs' }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Archived 2 runs.'));
    const retries = archive.mock.calls.slice(3);
    expect(retries.map(([id, , , reason]) => [id, reason])).toEqual([
      ['run-1', reason],
      ['run-2', reason],
    ]);
    expect(archive.mock.calls[1][1]).not.toBe(archive.mock.calls[2][1]);
    for (const [index, [, retryKey]] of retries.entries()) {
      const firstKey = archive.mock.calls[index + 1][1];
      if (reuses) expect(retryKey).toBe(firstKey);
      else expect(retryKey).not.toBe(firstKey);
    }
  });

  it('uses a fresh key after an archive with a different reason succeeds and the run is restored', async () => {
    const archive = vi.mocked(runsAPI.archive);
    const list = vi.mocked(runsAPI.list);
    const user = await selectAllAndOpenDialog(['Run One']);
    archive.mockRejectedValueOnce(lost);
    list.mockResolvedValue(listOf([]));

    await user.click(screen.getByRole('button', { name: 'Archive run' }));
    await waitFor(() =>
      expect(screen.queryByRole('checkbox', { name: 'Select Run One' })).not.toBeInTheDocument()
    );

    await openArchiveDialog(user, 'Other', 'Probe drift');
    list.mockResolvedValue(listOf(['Run One']));
    await user.click(screen.getByRole('button', { name: 'Archive run' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Archived 1 run.'));

    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await openArchiveDialog(user);
    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(2));
    expect(archive.mock.calls.map(([id, , , reason]) => [id, reason])).toEqual([
      ['run-0', 'Superseded'],
      ['run-0', 'Probe drift'],
      ['run-0', 'Superseded'],
    ]);
    expect(archive.mock.calls[2][1]).not.toBe(archive.mock.calls[0][1]);
  });

  it('names every distinct failure cause instead of blaming the first', async () => {
    vi.mocked(runsAPI.archive)
      .mockRejectedValueOnce(new APIError(403, 'Forbidden', { detail: { code: 'x' } }))
      .mockRejectedValueOnce(new APIError(500, 'Internal Server Error', 'Internal Server Error'));
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Archived 0 of 2 runs. Archiving a run needs the admin role in this workspace. (Run One) The server could not complete that. Try again shortly. (Run Two)'
      )
    );
  });

  it('offers a viewer no archive control at all', async () => {
    authMocks.role = 'viewer';
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    await renderRuns();
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));

    expect(screen.getByTestId('runs-selection-toolbar')).toBeInTheDocument();
    expect(screen.queryByTestId('archive-runs-button')).not.toBeInTheDocument();
  });

  it('docks the selection bar under the table where the column cannot hold it', async () => {
    type Entry = {
      target: Element;
      contentRect: { width: number };
      borderBoxSize: { inlineSize: number; blockSize: number }[];
    };
    const observed: { callback: (entries: Entry[]) => void; targets: Element[] }[] = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        private readonly record: { callback: (entries: Entry[]) => void; targets: Element[] };
        constructor(callback: (entries: Entry[]) => void) {
          this.record = { callback, targets: [] };
          observed.push(this.record);
        }
        observe(target: Element) {
          this.record.targets.push(target);
        }
        unobserve() {}
        disconnect() {}
      }
    );
    const layout = (column: number, bar: number) =>
      act(() => {
        for (const { callback, targets } of observed) {
          callback(
            targets.map((target) => {
              const width =
                target.getAttribute('data-testid') === 'runs-selection-toolbar' ? bar : column;
              return {
                target,
                contentRect: { width },
                borderBoxSize: [{ inlineSize: width, blockSize: 0 }],
              };
            })
          );
        }
      });
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    await renderRuns();
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    const placement = () =>
      screen.getByTestId('runs-selection-toolbar').getAttribute('data-placement');
    expect(placement()).toBe('floating');

    layout(1128, 638);
    expect(placement()).toBe('floating');

    layout(965, 638);
    expect(placement()).toBe('docked');

    layout(966, 638);
    expect(placement()).toBe('floating');

    layout(966, 670);
    expect(placement()).toBe('docked');
  });

  it('keeps the confirm disabled until a valid change reason is given', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    await renderRuns();
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await user.click(screen.getByTestId('archive-runs-button'));

    expect(await screen.findByRole('button', { name: 'Archive run' })).toBeDisabled();

    await user.click(screen.getByRole('radio', { name: 'Other' }));
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeDisabled();

    await user.click(screen.getByLabelText('Note (required)'));
    await user.paste('Superseded');
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeEnabled();
  });
});
