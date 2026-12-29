import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  type Reply,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { responseDefinition } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { FAST_POLL_MS } from '@/hooks/use-active-poll-interval';
import type { PreparedCell, PreparedStudy } from '@/lib/api/endpoints/study-results';
import { RunStatus } from '@/lib/run-status';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
import type { Freshness, Outcome } from '@/lib/validation/prepared-study.schema';
import { MatrixPageControls, MatrixTable, TotalsSummary } from '../components/results-matrix';
import { StudyResults } from '../components/study-results';
import {
  emptyMatrixSelection,
  frozenMatrixSelection,
  matrixParams,
  summaryParams,
  updateMatrixSelection,
} from '../hooks/use-study-results';
import {
  cell,
  experiment,
  historyEntry,
  ids,
  preparedResponse,
  recomputeReceipt,
  run,
  study,
  withBalance,
} from './study-results-fixtures';

const MATRIX = '/api/experiments/{experiment_id}/matrix';
const EXPORT = '/api/experiments/{experiment_id}/export';
const REFRESH = '/api/experiments/{experiment_id}/responses/refresh';
const RECOMPUTE = '/api/experiments/{experiment_id}/responses/recompute';
const ETAG = `"experiment:${ids.experiment}:7"`;

type CellOverrides = Parameters<typeof cell>[0];
type LatestJob = NonNullable<PreparedCell['latest_job']>;

const definition = responseDefinition();
const refreshReceipt = {
  ...recomputeReceipt(),
  operation: 'experiment.responses.refresh' as const,
};
const oneCell = (overrides: CellOverrides) => study({ rows: [run({ cells: [cell(overrides)] })] });
const latestJob = (state: LatestJob['state'], failure_code: LatestJob['failure_code'] = null) => ({
  id: ids.job,
  spec_version_id: ids.specVersion,
  state,
  failure_code,
  control_revision: '9007199254740993',
  created_at: '2026-09-05T00:00:00Z',
});

let api: ApiFetchStub;
const serveMatrix = (reply: Reply<PreparedStudy>) => api.on('get', MATRIX, reply);
const lastQuery = () => api.lastRequest('get', MATRIX).query;
const lastParams = () => Object.fromEntries(lastQuery());
const refreshes = () => api.requestsTo('post', REFRESH);
/** The results remount once capabilities load, so tests count the reads one event caused. */
const matrixReads = () => api.requestsTo('get', MATRIX).length;
const readsAfterRefresh = () => {
  const sent = api.requests.slice(api.requests.indexOf(refreshes()[0]));
  return sent.filter(({ path }) => path.endsWith('/matrix')).length;
};

function serveCapabilities(withheld?: SessionOperation) {
  const { capabilities } = sessionCapabilities({ workspaceId: 'w' });
  const { responses } = capabilities;
  const operations = responses.operations.filter((operation) => operation !== withheld);
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({
      workspaceId: 'w',
      capabilities: { responses: { ...responses, operations } },
    })
  );
}

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities();
  serveMatrix(study());
  api.on('get', '/api/units', []);
  api.on('post', REFRESH, refreshReceipt);
  api.on('get', '/api/experiments/{experiment_id}/responses', () =>
    jsonResponse(
      {
        responses: [
          definition,
          {
            ...definition,
            id: ids.secondResponse,
            label: 'Final biomass',
            position: 2,
            is_primary: false,
          },
        ],
        total: 2,
        limit: 20,
        offset: 0,
      },
      { headers: { ETag: ETAG } }
    )
  );
  api.on('get', '/api/experiments/{experiment_id}/response-jobs', {
    jobs: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
  api.on('get', '/api/experiments/{experiment_id}/reference-runs', () =>
    jsonResponse(
      {
        references: [
          {
            id: ids.referenceEntry,
            run_id: ids.reference,
            run_name: 'Historic run',
            run_status: RunStatus.COMPLETED,
            label: 'Prior best',
            position: 1,
            added_at: '2026-09-05T00:00:00Z',
            added_change_id: ids.referenceEntry,
            removed_at: null,
            removed_change_id: null,
            historical: true,
          },
        ],
        total: 1,
        limit: 20,
        offset: 0,
      },
      { headers: { ETag: ETAG } }
    )
  );
});

function render(props: Partial<Parameters<typeof StudyResults>[0]> = {}) {
  return renderWithProviders(<StudyResults experiment={experiment} active {...props} />, {
    auth: { role: 'scientist' },
  });
}

async function renderSettled(props?: Parameters<typeof render>[0]) {
  const view = await render(props);
  await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
  return view;
}

async function renderReady() {
  const view = await renderSettled();
  const row = await screen.findByRole('row', { name: /Run A/ });
  return { ...view, row, user: userEvent.setup() };
}

it('offers draft review when the Results tab becomes active', async () => {
  const user = userEvent.setup();
  const view = await render({ active: false });
  const trigger = { name: 'Open analysis draft' };
  expect(screen.queryByRole('button', trigger)).not.toBeInTheDocument();

  view.rerender(<StudyResults experiment={experiment} active />);
  await user.click(await screen.findByRole('button', trigger));
  expect(screen.getByLabelText(/Analysis draft/)).toBeEnabled();
});

describe('Prepared results matrix', () => {
  it('reads the server default selection and renders the retained value with its output unit', async () => {
    serveMatrix(oneCell({ non_default_choices: ['response_window'] }));
    const { row } = await renderReady();
    expect(row).toHaveTextContent('13.5 frozen g/L');
    expect(row).toHaveTextContent('Non-default choices');
    expect(row).not.toHaveTextContent('Current');
    expect(row).toHaveTextContent('Treatment · Block A');
    expect(lastParams()).toEqual({ limit: '50', offset: '0', condition_kind: 'planned' });
    expect(screen.queryByText(/planned units with no execution/)).not.toBeInTheDocument();
    expect(screen.queryByText(/experiment runs?, .* references? ·/)).not.toBeInTheDocument();
  });

  it('omits the subtitle for a treatment without a block', async () => {
    const row = run();
    serveMatrix(study({ rows: [{ ...row, unit: { ...row.unit!, block_label: null } }] }));
    await render();
    const heading = await screen.findByRole('rowheader', { name: /^Run A/ });
    expect(heading).not.toHaveTextContent('Treatment');
    expect(heading).not.toHaveTextContent('No block declared');
  });

  it('shows declared replicate kinds without a group and keeps references distinct', async () => {
    const cases = [
      { id: ids.run, name: 'Independent run', kind: 'independent', membership: 'home' },
      { id: ids.secondRun, name: 'Grouped run', kind: 'grouped', membership: 'home' },
      { id: ids.job, name: 'Unspecified run', kind: 'unspecified', membership: 'home' },
      { id: ids.reference, name: 'Reference run', kind: 'independent', membership: 'reference' },
    ] as const;
    const rows = cases.map((entry) =>
      run({
        id: entry.id,
        name: entry.name,
        membership: entry.membership,
        reference_label: entry.membership === 'reference' ? 'Prior best' : null,
        unit: {
          ...run().unit!,
          block_label: null,
          replicate_group: null,
          replicate_kind: entry.kind,
        },
      })
    );
    await renderWithProviders(
      <MatrixTable study={study({ rows })} selection={emptyMatrixSelection(50)} />
    );
    expect(screen.getByRole('rowheader', { name: /Independent run/ })).toHaveTextContent(
      'independent replicate'
    );
    expect(screen.getByRole('rowheader', { name: /Grouped run/ })).toHaveTextContent(
      'grouped replicate'
    );
    expect(screen.getByRole('rowheader', { name: 'Unspecified run' })).not.toHaveTextContent(
      'replicate'
    );
    const reference = screen.getByRole('rowheader', { name: /Reference run/ });
    expect(reference).toHaveTextContent('Reference · Prior best');
    expect(reference).not.toHaveTextContent('replicate');
  });

  it('reflects displayed response columns and keeps at least one selected', async () => {
    const { user } = await renderReady();
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() =>
      expect(lastQuery().getAll('response_ids')).toEqual([ids.response, ids.secondResponse])
    );
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() => expect(lastQuery().getAll('response_ids')).toEqual([ids.response]));
    expect(
      within(screen.getByRole('group', { name: 'Response columns' })).getByRole('checkbox', {
        name: 'Peak titer',
      })
    ).toBeDisabled();
  });

  it('opts into a labeled reference run only when it is explicitly chosen', async () => {
    const { user } = await renderReady();
    expect(lastQuery().has('reference_run_ids')).toBe(false);
    await user.click(screen.getByRole('checkbox', { name: /Prior best/ }));
    await waitFor(() => expect(lastQuery().getAll('reference_run_ids')).toEqual([ids.reference]));
  });

  it('asks the server to sort by one column and toggles the direction', async () => {
    const { user } = await renderReady();
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer ascending/ }));
    await waitFor(() =>
      expect(lastParams()).toMatchObject({
        sort: JSON.stringify({ kind: 'response', response_id: ids.response, direction: 'asc' }),
      })
    );
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer descending/ }));
    await waitFor(() =>
      expect(JSON.parse(lastParams().sort)).toEqual({
        kind: 'response',
        response_id: ids.response,
        direction: 'desc',
      })
    );
  });

  it('pages with the server limit and offset', async () => {
    serveMatrix(study({ totals: { ...study().totals, runs: 120, home_runs: 120 } }));
    const { user } = await renderReady();
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(lastParams()).toEqual({ limit: '50', offset: '50', condition_kind: 'planned' })
    );
    await user.selectOptions(screen.getByLabelText('Runs per page'), '200');
    await waitFor(() =>
      expect(lastParams()).toEqual({ limit: '200', offset: '0', condition_kind: 'planned' })
    );
  });

  it.each([
    ['value', 'current', '13.5 frozen g/L', 'Current'],
    ['missing', 'current', 'No value', 'Current'],
    ['incompatible', 'current', 'Incompatible', 'Current'],
    ['ambiguous', 'current', 'Ambiguous', 'Current'],
    ['value', 'stale', '13.5 frozen g/L', 'Stale'],
  ] as Array<[Outcome, Freshness, string, string]>)(
    'renders a %s outcome that is %s',
    async (outcome, freshness, text, badge) => {
      const scalar = cell().scalar!;
      serveMatrix(
        oneCell({
          freshness,
          freshness_reasons: freshness === 'stale' ? ['run_changed'] : [],
          scalar: {
            ...scalar,
            outcome,
            value: outcome === 'value' ? 13.5 : null,
            reason: outcome === 'value' ? null : 'no_eligible_observations',
          },
        })
      );
      const { row } = await renderReady();
      expect(row).toHaveTextContent(text);
      if (freshness !== 'current')
        expect(within(row).getByTitle(new RegExp(`^${badge}`))).toBeInTheDocument();
      else expect(within(row).queryByText('Current')).not.toBeInTheDocument();
      if (freshness === 'stale') expect(row).toHaveTextContent('Stale: the run data changed');
    }
  );

  it('shows an unavailable payload as unavailable and never as missing science', async () => {
    serveMatrix(
      oneCell({
        freshness: 'unavailable',
        unavailable_reason: 'retained_payload_unavailable',
        scalar: null,
        evidence: null,
      })
    );
    const { row } = await renderReady();
    expect(row).toHaveTextContent('Unavailable');
    expect(row).toHaveTextContent('the retained result can no longer be read');
  });

  it('keeps a stale number and a running job visible together', async () => {
    serveMatrix(
      oneCell({
        freshness: 'stale',
        freshness_reasons: ['spec_changed'],
        latest_job: latestJob('running'),
      })
    );
    const { row } = await renderReady();
    expect(row).toHaveTextContent('13.5 frozen g/L');
    expect(row).toHaveTextContent('Stale: the definition changed');
    expect(within(row).getByTitle('Latest job running')).toBeInTheDocument();
  });

  it('shows neutral text for unfamiliar membership, role, freshness and outcome', async () => {
    const result = study();
    const [row] = result.rows;
    Reflect.set(result.totals.groups[0], 'membership', 'associated');
    Reflect.set(result.totals.groups[0], 'sample_role', '__proto__');
    Reflect.set(row, 'membership', 'associated');
    Reflect.set(row.unit!, 'sample_role', 'constructor');
    Reflect.set(row.cells[0], 'freshness', '__proto__');
    Reflect.set(row.cells[0], 'freshness_reasons', ['constructor']);
    Reflect.set(row.cells[0].scalar!, 'outcome', 'constructor');
    Reflect.set(row.cells[0].scalar!, 'reason', '__proto__');
    row.cells[0].latest_job = latestJob('queued');
    Reflect.set(row.cells[0].latest_job, 'state', 'constructor');
    Reflect.set(row.cells[0].latest_job, 'failure_code', 'constructor');
    serveMatrix(result);
    await renderWithProviders(
      <>
        <TotalsSummary study={result} />
        <StudyResults experiment={experiment} active />
      </>
    );

    const totals = await screen.findByRole('region', { name: 'Cohort totals' });
    expect(within(totals).getByRole('listitem')).toHaveTextContent(
      'Unknown membership · Unknown role · Block A: 2'
    );
    const rendered = await screen.findByRole('row', { name: /Run A/ });
    expect(within(rendered).getByRole('rowheader')).toHaveTextContent('Unknown membership');
    expect(within(rendered).getByText('Unknown role')).toBeInTheDocument();
    expect(within(rendered).getByTitle('Unknown freshness: an input changed')).toHaveTextContent(
      'Unknown freshness'
    );
    expect(rendered).toHaveTextContent('Unknown outcome');
    expect(rendered).toHaveTextContent('Reason unknown');
    expect(within(rendered).getByTitle('Latest job constructor: constructor')).toHaveTextContent(
      'Constructor'
    );
  });

  it('renders freshness and job chips as shared badges with their tooltips', async () => {
    serveMatrix(
      oneCell({
        freshness: 'stale',
        freshness_reasons: ['spec_changed'],
        latest_job: latestJob('failed', 'storage_refused'),
      })
    );
    const { row } = await renderReady();
    const freshnessChip = within(row).getByTitle('Stale: the definition changed');
    expect(freshnessChip).toHaveAttribute('data-slot', 'badge');
    expect(freshnessChip).toHaveTextContent(/^Stale$/);
    const jobChip = within(row).getByTitle(
      'Latest job failed: This workspace has no storage allowance left for results. Ask your administrator to raise it.'
    );
    expect(jobChip).toHaveAttribute('data-slot', 'badge');
    expect(jobChip).toHaveTextContent(/^Failed$/);
  });

  it('refuses an over-capacity cohort explicitly and offers no value sort', async () => {
    serveMatrix(study({ cohort_complete: false, over_capacity: true }));
    await renderReady();
    expect(screen.getByText(/too many runs to sort by value/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sort by Peak titer/ })).toBeNull();
  });

  it('queues an explicit run and version selection at the current study revision', async () => {
    api.on('post', RECOMPUTE, recomputeReceipt());
    const { user } = await renderReady();
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 run' }));
    await screen.findByText(/Queued batch/);
    const [request, ...repeats] = api.requestsTo('post', RECOMPUTE);
    expect(repeats).toEqual([]);
    expect(request.pathParams.experiment_id).toBe(ids.experiment);
    expect(request.body).toEqual({
      run_ids: [ids.run],
      spec_version_ids: [preparedResponse.spec_version_id],
    });
    expect(request.headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(request.headers.get('If-Match')).toBe(ETAG);
  });

  it('preserves the selection and offers a reload when the study revision moved', async () => {
    api.on('post', RECOMPUTE, refusal(412, 'Precondition Failed'));
    const { user } = await renderReady();
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 run' }));
    await screen.findByText(/This experiment changed/);
    expect(screen.getByRole('checkbox', { name: 'Select run Run A' })).toBeChecked();
    const before = matrixReads();
    await user.click(screen.getByRole('button', { name: 'Reload results' }));
    await waitFor(() => expect(matrixReads()).toBe(before + 1));
  });

  it('names each refused run and version from the server diagnostics', async () => {
    api.on(
      'post',
      RECOMPUTE,
      refusal(409, {
        code: 'selection_ineligible',
        errors: [{ pointer: '/run_ids/0', code: 'run_archived' }],
        error_total: 1,
      })
    );
    const { user } = await renderReady();
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 run' }));
    expect(await screen.findByText(/Nothing was queued/)).toBeInTheDocument();
    expect(screen.getByText('/run_ids/0: Archived runs cannot be recomputed.')).toBeInTheDocument();
  });

  it('shows Jobs without recompute permission', async () => {
    serveCapabilities('responses.recompute');
    await renderReady();
    expect(screen.queryByRole('checkbox', { name: 'Select run Run A' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Recompute/ })).toBeNull();
    expect(screen.getByRole('tab', { name: 'Jobs' })).toBeVisible();
  });

  it('follows a queued cell to its finished value without a page reload', async () => {
    const queued = oneCell({
      freshness: 'uncomputed',
      scalar: null,
      latest_job: latestJob('queued'),
    });
    const finished = oneCell({
      latest_job: latestJob('succeeded'),
    });
    serveMatrix(queued);
    vi.useFakeTimers();
    try {
      await render();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      const queuedRow = screen.getByRole('row', { name: /Run A/ });
      expect(queuedRow).toHaveTextContent('Queued');
      expect(queuedRow).not.toHaveTextContent('13.5 frozen g/L');
      serveMatrix(finished);
      const before = matrixReads();

      // One interval reaches the finished jobs; the next renders them and asks for nothing
      // more, because no cell still names a job that can change.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
      });
      const finishedRow = screen.getByRole('row', { name: /Run A/ });
      expect(finishedRow).not.toHaveTextContent('Succeeded');
      expect(finishedRow).toHaveTextContent('13.5 frozen g/L');
      expect(matrixReads()).toBe(before + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('unmounts the private cohort when the study is no longer visible', async () => {
    serveMatrix(refusal(404, 'Not Found'));
    await render();
    await waitFor(() =>
      expect(screen.getByText(/This experiment design is unavailable/)).toBeInTheDocument()
    );
    expect(screen.queryByRole('region', { name: 'Response results' })).toBeNull();
  });
});

describe('Matrix export', () => {
  // happy-dom follows the download link, which leaves the page without an origin to fetch from.
  const downloaded: string[] = [];
  beforeEach(() => {
    downloaded.length = 0;
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement
    ) {
      downloaded.push(this.download);
    });
    return () => click.mockRestore();
  });

  const exportedFile = () =>
    new Response('run,value\n', {
      headers: {
        'Content-Type': 'text/csv',
        'Content-Disposition': 'attachment; filename="experiment-matrix.csv"',
      },
    });

  it('exports the selection currently shown, in the chosen format', async () => {
    api.on('get', EXPORT, exportedFile);
    const { user } = await renderReady();
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() =>
      expect(lastQuery().getAll('response_ids')).toEqual([ids.response, ids.secondResponse])
    );
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer ascending/ }));
    await waitFor(() => expect(JSON.parse(lastParams().sort).response_id).toBe(ids.response));
    await user.selectOptions(screen.getByLabelText('Export format'), 'json');
    await user.click(screen.getByRole('button', { name: 'Export current matrix' }));
    await screen.findByText(/Downloaded the exact selection/);
    expect(downloaded).toEqual(['experiment-matrix.csv']);
    const exports = api.requestsTo('get', EXPORT);
    expect(exports).toHaveLength(1);
    expect(Object.fromEntries(exports[0].query)).toEqual({
      representation: 'matrix',
      response_ids: ids.response,
      limit: '50',
      offset: '0',
      condition_kind: 'planned',
      sort: JSON.stringify({ kind: 'response', response_id: ids.response, direction: 'asc' }),
      format: 'json',
    });
  });

  it('issues one export request however many clicks land before it resolves', async () => {
    const download = deferredReply<Response>();
    api.on('get', EXPORT, download.promise);
    await renderReady();
    const button = screen.getByRole('button', { name: 'Export current matrix' });
    await act(async () => {
      fireEvent.click(button);
      fireEvent.click(button);
    });
    await waitFor(() => expect(api.requestsTo('get', EXPORT)).toHaveLength(1));
    await act(async () => download.resolve(exportedFile()));
    await screen.findByText(/Downloaded the exact selection/);
    expect(downloaded).toEqual(['experiment-matrix.csv']);
    expect(api.requestsTo('get', EXPORT)).toHaveLength(1);
  });

  it('shows the server refusal and offers no client-side substitute', async () => {
    api.on('get', EXPORT, refusal(422, { code: 'invalid_representation' }));
    const { user } = await renderReady();
    await user.click(screen.getByRole('button', { name: 'Export current matrix' }));
    expect(
      await screen.findByText('The server refused this export: 422 invalid_representation')
    ).toBeInTheDocument();
    expect(downloaded).toEqual([]);
  });
});

describe('refreshing the visible selection', () => {
  const staleStudy = (digest = 'd') =>
    oneCell({
      freshness: 'stale',
      refresh: { dependency_digest: digest.repeat(64), status: 'needed', job_id: null },
    });

  it('submits a separate refresh once per selected dependency identity', async () => {
    const mixed = withBalance(staleStudy(), true);
    serveMatrix(mixed);
    const rendered = await render();
    await waitFor(() => expect(refreshes()).toHaveLength(1));
    const [{ body, headers }] = refreshes();
    expect(body).toEqual({
      run_ids: [ids.run],
      spec_version_ids: [ids.specVersion, mixed.responses[1].spec_version_id],
    });
    expect(headers.get('Idempotency-Key')).toBeTruthy();
    expect(headers.get('If-Match')).toBe(ETAG);
    await waitFor(() => expect(readsAfterRefresh()).toBe(1));
    expect(refreshes()).toHaveLength(1);
    serveMatrix(withBalance(staleStudy('e'), true));
    rendered.rerender(
      <StudyResults experiment={{ ...experiment, context_revision: '4' }} active />
    );
    await waitFor(() => expect(refreshes()).toHaveLength(2));
    expect(api.requestsTo('post', RECOMPUTE)).toEqual([]);
  });

  it('does not traverse a sorted cohort when success moves new runs into the visible page', async () => {
    const next = cell({
      refresh: { dependency_digest: 'e'.repeat(64), status: 'needed', job_id: null },
    });
    const moved = study({ rows: [run({ id: ids.secondRun, name: 'Run B', cells: [next] })] });
    serveMatrix(() => (refreshes().length ? moved : staleStudy()));
    await render();
    await screen.findByRole('row', { name: /Run B/ });
    await waitFor(() => expect(readsAfterRefresh()).toBe(1));
    expect(refreshes()).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Sort by Peak titer ascending' }));
    await waitFor(() => expect(refreshes()).toHaveLength(2));
    expect(refreshes()[1].body).toMatchObject({ run_ids: [ids.secondRun] });
  });

  it.each(['viewer', 'completed', 'inactive'] as const)(
    'does not refresh a %s view',
    async (state) => {
      serveMatrix(staleStudy());
      if (state === 'viewer') serveCapabilities('responses.recompute');
      await renderSettled({
        active: state !== 'inactive',
        experiment:
          state === 'completed'
            ? { ...experiment, status: 'completed', editable: false }
            : experiment,
      });
      if (state !== 'inactive') await screen.findByRole('row', { name: /Run A/ });
      expect(refreshes()).toEqual([]);
    }
  );

  it('keeps the previous value after a failed refresh and explicitly resubmits with current access', async () => {
    serveMatrix(
      oneCell({
        freshness: 'stale',
        refresh: {
          dependency_digest: 'd'.repeat(64),
          status: 'failed',
          job_id: ids.job,
        },
      })
    );
    await render();
    const button = await screen.findByRole('button', {
      name: 'Resubmit refresh with current access',
    });
    expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent('13.5 frozen g/L');
    expect(refreshes()).toEqual([]);
    await userEvent.click(button);
    await waitFor(() => expect(refreshes()).toHaveLength(1));
    expect(refreshes()[0].body).toMatchObject({ retry_failed: true });
    expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent('13.5 frozen g/L');
  });

  it('announces an updated execution while preserving a keyboard history affordance', async () => {
    const rendered = await render();
    await screen.findByRole('row', { name: /Run A/ });
    serveMatrix(oneCell({ analysis_run_id: ids.secondRun }));
    rendered.rerender(
      <StudyResults experiment={{ ...experiment, context_revision: '4' }} active />
    );
    await screen.findByText('Updated result · history retained');
    expect(
      screen.getByRole('button', { name: 'History and changes for Run A, Peak titer' })
    ).toBeEnabled();
  });
});

it('opens immutable history, compares exact science separately from metadata, and restores keyboard focus', async () => {
  const entry = historyEntry();
  const newer = {
    ...entry,
    analysis_run_id: ids.secondRun,
    publication: { freshness_reasons: [] },
    science: {
      ...entry.science,
      scalar: { ...entry.science.scalar, value: 0 },
      output_unit: null,
      spec: { ...entry.science.spec, output: { unit_id: null, dimensionless: true } },
    },
  };
  api.on('get', '/api/experiments/{experiment_id}/responses/{response_id}/history', {
    experiment_id: ids.experiment,
    response_id: ids.response,
    run_id: ids.run,
    entries: [newer, entry],
    total: 2,
    limit: 20,
    offset: 0,
  });
  api.on('get', '/api/experiments/{experiment_id}/responses/{response_id}/diff', {
    experiment_id: ids.experiment,
    response_id: ids.response,
    run_id: ids.run,
    before: entry,
    after: newer,
    scientific_changed: true,
    scientific_changes: [
      { path: '/science/input_evidence/digest', before: 'f'.repeat(64), after: 'a'.repeat(64) },
      { path: '/science/scalar/value', before: 13.5, after: 0 },
      { path: '/science/output_unit', before: entry.science.output_unit, after: null },
      { path: '/science/resolver_exclusions/observation_withheld', before: 1, after: 2 },
      { path: '/science/window/evidence/phase/name', before: 'Growth', after: 'Production' },
      { path: '/science/scalar/origin_ids/0', before: 'origin-4', after: 'origin-5' },
    ],
    metadata_changes: [
      {
        path: '/dependencies/resolver_implementation_digest',
        before: 'd'.repeat(64),
        after: 'e'.repeat(64),
      },
    ],
  });
  const user = userEvent.setup();
  await render();
  const trigger = await screen.findByRole('button', {
    name: 'History and changes for Run A, Peak titer',
  });
  trigger.focus();
  await user.keyboard('{Enter}');
  await user.click(await screen.findByRole('menuitem', { name: 'History & changes' }));
  const dialog = await screen.findByRole('dialog');
  expect(
    await within(dialog).findByText('Scientific result or evidence changed')
  ).toBeInTheDocument();
  const change = (label: string) =>
    within(dialog).getByText(label, { selector: 'li > p' }).closest('li');
  expect(change('Value')).toHaveTextContent('Before13.5After0');
  expect(within(dialog).getAllByText(/0 · dimensionless/).length).toBeGreaterThan(0);
  expect(within(dialog).getByText('Retained input evidence changed')).toBeVisible();
  expect(change('Output unit')).toHaveTextContent(/After--$/);
  expect(change('Input exclusions › Observation withheld')).toHaveTextContent('Before1After2');
  expect(change('Observation origins › #1')).toHaveTextContent('Beforeorigin-4Afterorigin-5');
  await user.click(within(dialog).getByText('Execution metadata (1 changes)'));
  expect(within(dialog).getByText('Input resolver implementation')).toBeVisible();
  await user.keyboard('{Escape}');
  await waitFor(() => expect(trigger).toHaveFocus());
});

describe('typed table controls', () => {
  const factorVersion = ids.specVersion;
  const column = {
    factor_id: ids.metric,
    factor_version_id: factorVersion,
    factor_name: 'Feed',
    kind: 'numeric' as const,
    unit_id: null,
    dimensionless: true,
  };

  it('keeps table controls out of Summary and preserves historical field absence', () => {
    const historical = study();
    const before = JSON.stringify(historical);
    const frozen = frozenMatrixSelection(historical);
    expect(frozen.sort).toBeNull();
    expect(JSON.stringify(historical)).toBe(before);
    const selected = {
      ...emptyMatrixSelection(50),
      responseIds: [ids.response],
      referenceRunIds: [ids.reference],
      factorVersionIds: [factorVersion],
      conditionKind: 'recorded' as const,
      sort: {
        kind: 'factor' as const,
        factor_version_id: factorVersion,
        direction: 'desc' as const,
      },
      groupBy: 'treatment' as const,
      valueFilter: {
        kind: 'response' as const,
        response_id: ids.response,
        operator: 'gte' as const,
        value: '1.50',
      },
      offset: 50,
    };
    expect(matrixParams(selected)).toMatchObject({
      factor_version_ids: JSON.stringify([factorVersion]),
      sort: JSON.stringify(selected.sort),
      value_filter: JSON.stringify(selected.valueFilter),
      group_by: 'treatment',
      condition_kind: 'recorded',
    });
    expect(summaryParams(selected, null)).toEqual({
      response_ids: [ids.response],
      reference_run_ids: [ids.reference],
      limit: 50,
      offset: 50,
    });
    expect(summaryParams(selected, { factorId: ids.metric, conditionKind: 'planned' })).toEqual({
      response_ids: [ids.response],
      reference_run_ids: [ids.reference],
      limit: 50,
      offset: 50,
      factor_id: ids.metric,
      condition_kind: 'planned',
    });
    expect(updateMatrixSelection(selected, { factorVersionIds: [] })).toMatchObject({
      sort: null,
      offset: 0,
      valueFilter: selected.valueFilter,
    });
    expect(updateMatrixSelection(selected, { responseIds: [] })).toMatchObject({
      valueFilter: null,
      offset: 0,
    });
    expect(
      updateMatrixSelection(
        {
          ...selected,
          valueFilter: {
            kind: 'factor',
            factor_version_id: factorVersion,
            operator: 'eq',
            value: '2',
          },
        },
        { conditionKind: 'planned' }
      )
    ).toMatchObject({ factorVersionIds: null, sort: null, valueFilter: null, offset: 0 });
  });

  it('hides and restores a factor, applies one server filter and clears factor dependencies on source change', async () => {
    serveMatrix(({ query }) => {
      const params = Object.fromEntries(query);
      return study({
        selection: {
          ...study().selection,
          condition_kind: params.condition_kind === 'recorded' ? 'recorded' : 'planned',
          factor_version_ids: params.factor_version_ids
            ? JSON.parse(params.factor_version_ids)
            : [factorVersion],
        },
        factor_columns:
          params.condition_kind === 'recorded' || params.factor_version_ids === '[]'
            ? []
            : [column],
        filtered_runs: params.value_filter ? 1 : 120,
        totals: { ...study().totals, runs: 120 },
      });
    });
    const user = userEvent.setup();
    await render();
    await screen.findByRole('checkbox', { name: 'Feed' });
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastParams().offset).toBe('50'));
    await user.click(screen.getByRole('button', { name: 'Sort by Feed ascending' }));
    await waitFor(() => expect(lastParams().offset).toBe('0'));
    await user.click(screen.getByRole('checkbox', { name: 'Feed' }));
    await waitFor(() => expect(lastParams().factor_version_ids).toBe('[]'));
    expect(lastParams().sort).toBeUndefined();
    await user.click(screen.getByRole('checkbox', { name: 'Feed' }));
    await screen.findByRole('button', { name: 'Sort by Feed ascending' });
    await user.selectOptions(screen.getByLabelText('Filter column'), `factor:${factorVersion}`);
    await user.type(screen.getByLabelText('Filter threshold'), '2.50');
    await user.click(screen.getByRole('button', { name: 'Apply filter' }));
    await waitFor(() =>
      expect(lastParams().value_filter).toBe(
        JSON.stringify({
          kind: 'factor',
          factor_version_id: factorVersion,
          operator: 'gte',
          value: '2.50',
        })
      )
    );
    await screen.findByText('Page 1 of 1 · 1 of 1 run shown · 120 runs in total');
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await user.click(screen.getByRole('checkbox', { name: 'Group by treatment' }));
    await waitFor(() => expect(lastParams().group_by).toBe('treatment'));
    await user.selectOptions(screen.getByLabelText('Factor source'), 'recorded');
    await screen.findByText('No recorded factor assignments.');
    expect(lastParams()).toMatchObject({
      condition_kind: 'recorded',
      offset: '0',
      group_by: 'treatment',
    });
    expect(lastParams().value_filter).toBeUndefined();
    expect(lastParams().factor_version_ids).toBeUndefined();
  });

  it('labels numeric factor headers with catalogue symbols or explicit unavailable units', async () => {
    const dimensional = { ...column, dimensionless: false, unit_id: ids.unit };
    const projection = study({ factor_columns: [dimensional] });
    const view = await renderWithProviders(
      <MatrixTable
        study={projection}
        selection={emptyMatrixSelection(50)}
        factorUnits={{ [ids.unit]: 'mM' }}
      />
    );
    expect(screen.getByRole('columnheader', { name: 'Feed (mM)' })).toBeInTheDocument();
    view.rerender(<MatrixTable study={projection} selection={emptyMatrixSelection(50)} />);
    expect(
      screen.getByRole('columnheader', { name: 'Feed (Unit label unavailable)' })
    ).toBeInTheDocument();
    view.rerender(
      <MatrixTable
        study={study({ factor_columns: [column] })}
        selection={emptyMatrixSelection(50)}
      />
    );
    expect(screen.getByRole('columnheader', { name: 'Feed' })).toHaveTextContent(/^Feed$/);
  });

  it('distinguishes same-name factor versions in headers and sort names while retaining their unit', async () => {
    const versions = [factorVersion, ids.factorVersion];
    const columns = versions.map((factor_version_id) => ({
      ...column,
      factor_version_id,
      dimensionless: false,
      unit_id: ids.unit,
    }));
    const onSort = vi.fn();
    await renderWithProviders(
      <MatrixTable
        study={study({ factor_columns: columns })}
        selection={emptyMatrixSelection(50)}
        factorUnits={{ [ids.unit]: 'mM' }}
        onSort={onSort}
      />
    );
    for (const [label, version] of [
      ['Feed 1', factorVersion],
      ['Feed 2', ids.factorVersion],
    ]) {
      const heading = screen.getByRole('columnheader', {
        name: `${label} (mM) Sort`,
      });
      expect(heading).toHaveTextContent(`${label} (mM)`);
      fireEvent.click(within(heading).getByRole('button', { name: `Sort by ${label} ascending` }));
      expect(onSort).toHaveBeenLastCalledWith({
        kind: 'factor',
        factor_version_id: version,
        direction: 'asc',
      });
    }
  });

  it('renders exact selected-source values, declared replicates and continued treatment context', async () => {
    const original = run();
    const conditions = [
      {
        id: ids.job,
        factor_id: ids.metric,
        factor_version_id: factorVersion,
        factor_name: 'Feed',
        kind: 'planned' as const,
        value_numeric: '12345678901234567890.25',
        value_categorical: null,
        unit_id: null,
        dimensionless: true,
        provenance: null,
        reason: null,
      },
    ];
    const projection = study({
      factor_columns: [column],
      filtered_runs: 51,
      totals: { ...study().totals, runs: 120 },
      rows: [
        {
          ...original,
          unit: {
            ...original.unit!,
            replicate_group: 'R1',
            replicate_kind: 'independent',
            conditions,
          },
        },
      ],
      treatment_groups: [
        {
          id: 'a'.repeat(64),
          run_ids: [ids.run],
          total_runs: 51,
          first_member_index: 50,
          visible_runs: 1,
          continued_before: true,
          continued_after: false,
        },
      ],
    });
    const selection = {
      ...emptyMatrixSelection(50),
      conditionKind: 'recorded' as const,
      offset: 50,
    };
    const rendered = await renderWithProviders(
      <>
        <MatrixTable study={projection} selection={selection} />
        <MatrixPageControls
          study={projection}
          selection={selection}
          disabled={false}
          onChange={vi.fn()}
        />
      </>
    );
    expect(screen.getByText(/continued from previous page/)).toHaveTextContent('51 runs');
    expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent(
      'R1 · independent replicate'
    );
    expect(screen.queryByText('12345678901234567890.25')).not.toBeInTheDocument();
    expect(
      screen.getByText('Page 2 of 2 · 1 of 51 runs shown · 120 runs in total')
    ).toBeInTheDocument();
    rendered.rerender(
      <MatrixTable study={projection} selection={{ ...selection, conditionKind: 'planned' }} />
    );
    expect(screen.getByText('12345678901234567890.25')).toBeInTheDocument();
  });
});
