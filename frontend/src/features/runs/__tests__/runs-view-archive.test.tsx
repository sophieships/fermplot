import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { toast } from '@/__tests__/toast-mock';
import { preloadRunsTable } from '@/features/runs/__tests__/runs-table-preload';
import { FACETS, listPage, RUN, RUNS, renderRuns, runNamed, serveRuns } from './runs-view-fixtures';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

preloadRunsTable();

afterEach(() => vi.unstubAllGlobals());

const archived = commandReceipt('run.archive', 'run', '22222222-2222-4222-8222-222222222222');

async function openArchiveDialog(reasonLabel = 'Cleanup', note = 'Superseded') {
  await userEvent.click(screen.getByTestId('archive-runs-button'));
  const dialog = await screen.findByRole('alertdialog');
  await userEvent.click(within(dialog).getByRole('radio', { name: reasonLabel }));
  await userEvent.type(
    within(dialog).getByLabelText(reasonLabel === 'Other' ? 'Note (required)' : 'Note (optional)'),
    note
  );
  return dialog;
}

async function selectAllAndOpenDialog(names: string[]) {
  const api = serveRuns(...names.map((name) => runNamed(name)));
  api.on('delete', RUN, archived);
  await renderRuns();
  await screen.findByRole('checkbox', { name: `Select ${names.at(-1)}` });
  await userEvent.click(screen.getByRole('checkbox', { name: 'Select all runs on this page' }));
  return { api, dialog: await openArchiveDialog() };
}

const confirm = () => userEvent.click(screen.getByRole('button', { name: /^Archive runs?$/ }));

/** The archive commands sent, as run, reason note and key. */
const archives = (api: ApiFetchStub) =>
  api.requestsTo('delete', RUN).map(({ pathParams, query, headers }) => ({
    run: pathParams.run_id,
    query: Object.fromEntries(query),
    key: headers.get('Idempotency-Key'),
  }));

const cleanup = (note: string) => ({
  change_reason: 'cleanup',
  change_reason_note: note,
  reason: note,
});

describe('RunsViewContent bulk archive', () => {
  it('names the selected runs, then archives each and refetches the list and its facets', async () => {
    const { api, dialog } = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    expect(within(dialog).getByText('Archive 2 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run One')).toBeInTheDocument();
    expect(within(dialog).getByText('Run Two')).toBeInTheDocument();
    expect(archives(api)).toHaveLength(0);
    const listReads = api.requestsTo('get', RUNS).length;
    const facetReads = api.requestsTo('get', FACETS).length;

    await confirm();

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Archived 2 runs.'));
    const key = expect.stringMatching(/^ui-/);
    expect(archives(api)).toEqual([
      { run: 'run-one', query: cleanup('Superseded'), key },
      { run: 'run-two', query: cleanup('Superseded'), key },
    ]);
    await waitFor(() => expect(api.requestsTo('get', RUNS).length).toBeGreaterThan(listReads));
    expect(api.requestsTo('get', FACETS).length).toBeGreaterThan(facetReads);
  });

  it('counts the overflow instead of listing every selected run', async () => {
    const { dialog } = await selectAllAndOpenDialog(
      Array.from({ length: 12 }, (_, index) => `Run ${index}`)
    );

    expect(within(dialog).getByText('Archive 12 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run 9')).toBeInTheDocument();
    expect(within(dialog).queryByText('Run 10')).not.toBeInTheDocument();
    expect(within(dialog).getByText('and 2 more')).toBeInTheDocument();
  });

  it('summarises a partial failure and keeps the failed run selected', async () => {
    const { api } = await selectAllAndOpenDialog(['Run One', 'Run Two', 'Run Three']);
    api.on('delete', RUN, inTurn(archived, refusal(422, 'boom'), archived));
    const listReads = api.requestsTo('get', RUNS).length;

    await confirm();

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Archived 2 of 3 runs. boom (Run Two)')
    );
    expect(toast.success).not.toHaveBeenCalled();
    await waitFor(() => expect(api.requestsTo('get', RUNS).length).toBeGreaterThan(listReads));
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('1 of 12 selected');
  });

  const lost = () => {
    throw new TypeError('Connection lost');
  };

  it.each([
    ['reuses each lost response key for the same reason', 'Superseded', lost, true],
    ['uses a new key for a changed reason', 'Probe drift', lost, false],
    [
      'uses a new key after a confirmed refusal',
      'Superseded',
      refusal(403, { code: 'workspace_permission_denied' }),
      false,
    ],
    ['reuses each key after a 429', 'Superseded', refusal(429, 'Too Many Requests'), true],
    [
      'reuses each key after command_busy',
      'Superseded',
      refusal(409, { code: 'command_busy' }),
      true,
    ],
  ])('%s', async (_name, note, failure, reuses) => {
    const { api } = await selectAllAndOpenDialog(['Run One', 'Run Two', 'Run Three']);
    api.on('delete', RUN, inTurn(archived, failure, failure, archived));
    const left = failure === lost ? [] : [runNamed('Run Two'), runNamed('Run Three')];
    api.on('get', RUNS, listPage(left));

    await confirm();

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Archived 1 of 3 runs.'))
    );
    if (failure === lost)
      await waitFor(() =>
        expect(screen.queryByRole('link', { name: 'Run Two' })).not.toBeInTheDocument()
      );
    expect(await openArchiveDialog('Cleanup', note)).toHaveAccessibleName('Archive 2 runs?');
    await confirm();

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Archived 2 runs.'));
    const [, second, third, ...retries] = archives(api);
    expect(retries.map(({ run, query }) => [run, query])).toEqual([
      ['run-two', cleanup(note)],
      ['run-three', cleanup(note)],
    ]);
    expect(second.key).not.toBe(third.key);
    expect(retries.map(({ key }, index) => key === [second, third][index].key)).toEqual([
      reuses,
      reuses,
    ]);
  });

  it('uses a fresh key after an archive with a different reason succeeds and the run is restored', async () => {
    const { api } = await selectAllAndOpenDialog(['Run One']);
    api.on('delete', RUN, inTurn(lost, archived));
    api.on('get', RUNS, listPage([]));

    await confirm();
    await waitFor(() =>
      expect(screen.queryByRole('checkbox', { name: 'Select Run One' })).not.toBeInTheDocument()
    );

    await openArchiveDialog('Other', 'Probe drift');
    api.on('get', RUNS, listPage([runNamed('Run One')]));
    await confirm();
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Archived 1 run.'));

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await openArchiveDialog();
    await confirm();

    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(2));
    const sent = archives(api);
    expect(sent.map(({ run, query }) => [run, query.reason])).toEqual([
      ['run-one', 'Superseded'],
      ['run-one', 'Probe drift'],
      ['run-one', 'Superseded'],
    ]);
    expect(sent[2].key).not.toBe(sent[0].key);
  });

  it('names every distinct failure cause instead of blaming the first', async () => {
    const { api } = await selectAllAndOpenDialog(['Run One', 'Run Two']);
    api.on(
      'delete',
      RUN,
      inTurn(refusal(403, { code: 'x' }), refusal(404, 'The run no longer exists.'))
    );

    await confirm();

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Archived 0 of 2 runs. Archiving a run needs the admin role in this workspace. (Run One) The run no longer exists. (Run Two)'
      )
    );
  });

  it('offers a viewer no archive control at all', async () => {
    serveRuns(runNamed('Run One'));
    await renderRuns('', { role: 'viewer' });
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));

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
    serveRuns(runNamed('Run One'));
    await renderRuns();
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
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
    serveRuns(runNamed('Run One'));
    await renderRuns();
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await userEvent.click(screen.getByTestId('archive-runs-button'));

    expect(await screen.findByRole('button', { name: 'Archive run' })).toBeDisabled();

    await userEvent.click(screen.getByRole('radio', { name: 'Other' }));
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeDisabled();

    await userEvent.click(screen.getByLabelText('Note (required)'));
    await userEvent.paste('Superseded');
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeEnabled();
  });
});
