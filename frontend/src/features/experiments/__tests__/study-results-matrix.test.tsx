import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { APIError } from '@/lib/api/errors';
import type { Freshness, Outcome } from '@/lib/validation/prepared-study.schema';
import { FAST_POLL_MS } from '../hooks/use-response-jobs';
import { StudyResults } from '../components/study-results';
import {
  cell,
  experiment,
  ids,
  preparedResponse,
  recomputeReceipt,
  run,
  study,
} from './study-results-fixtures';

const access = vi.hoisted(() => ({ recompute: true, jobs: true }));
vi.mock('@/lib/api/endpoints/study-results', () => ({
  studyResultsAPI: { matrix: vi.fn(), summary: vi.fn(), exportMatrix: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/experiment-responses', () => ({
  experimentResponsesAPI: {
    list: vi.fn(),
    jobs: vi.fn(),
    job: vi.fn(),
    cancelJob: vi.fn(),
    recompute: vi.fn(),
  },
}));
vi.mock('@/lib/api/endpoints/experiment-actions', () => ({
  experimentActionsAPI: { references: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/experiment-design', () => ({
  experimentDesignAPI: { factors: vi.fn() },
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (operation: string) =>
      operation === 'responses.recompute'
        ? access.recompute
        : operation === 'response_jobs.read'
          ? access.jobs
          : true,
    retains: (operation: string) =>
      operation === 'responses.recompute'
        ? access.recompute
        : operation === 'response_jobs.read'
          ? access.jobs
          : true,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const definition = {
  id: ids.response,
  label: 'Peak titer',
  position: 1,
  objective: 'maximize' as const,
  target_value: null,
  range_low: null,
  range_high: null,
  is_primary: true,
  retired_at: null,
  active_spec: {
    id: ids.specVersion,
    version: 1,
    spec: study().specs[0].spec,
    spec_digest: 'a'.repeat(64),
    method: 'max:v1' as const,
    metric_id: ids.metric,
    output_unit_id: ids.unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
};

const matrix = vi.mocked(studyResultsAPI.matrix);
const lastParams = () => matrix.mock.calls.at(-1)![1];

beforeEach(() => {
  vi.clearAllMocks();
  access.recompute = true;
  access.jobs = true;
  matrix.mockResolvedValue(study());
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: {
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
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentResponsesAPI.jobs).mockResolvedValue({
    jobs: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: {
      references: [
        {
          id: ids.referenceEntry,
          run_id: ids.reference,
          run_name: 'Historic run',
          run_status: 'completed',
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
    etag: `"experiment:${ids.experiment}:7"`,
  });
});

function render() {
  return renderWithProviders(<StudyResults experiment={experiment} active />);
}

describe('Prepared results matrix', () => {
  it('reads the server default selection and renders the retained value with its output unit', async () => {
    render();
    const row = await screen.findByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent('13.5 frozen g/L');
    expect(row).toHaveTextContent('Current');
    expect(row).toHaveTextContent('Treatment · Block A');
    expect(lastParams()).toEqual({ limit: 50, offset: 0 });
    expect(screen.getByText(/1 planned units with no execution/)).toBeInTheDocument();
    expect(screen.getByText(/2 study runs, 1 references, 3 in scope/)).toBeInTheDocument();
  });

  it('sends only the chosen response columns and never an empty list', async () => {
    const user = userEvent.setup();
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() => expect(lastParams().response_ids).toEqual([ids.secondResponse]));
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() => expect(lastParams()).toEqual({ limit: 50, offset: 0 }));
  });

  it('opts into a labeled reference run only when it is explicitly chosen', async () => {
    const user = userEvent.setup();
    render();
    await screen.findByRole('row', { name: /Run A/ });
    expect(lastParams().reference_run_ids).toBeUndefined();
    await user.click(screen.getByRole('checkbox', { name: /Prior best/ }));
    await waitFor(() => expect(lastParams().reference_run_ids).toEqual([ids.reference]));
  });

  it('asks the server to sort by one column and toggles the direction', async () => {
    const user = userEvent.setup();
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer ascending/ }));
    await waitFor(() =>
      expect(lastParams()).toMatchObject({ sort_response_id: ids.response, direction: 'asc' })
    );
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer descending/ }));
    await waitFor(() => expect(lastParams().direction).toBe('desc'));
  });

  it('pages with the server limit and offset', async () => {
    const user = userEvent.setup();
    matrix.mockResolvedValue(study({ totals: { ...study().totals, runs: 120, home_runs: 120 } }));
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastParams()).toEqual({ limit: 50, offset: 50 }));
    await user.selectOptions(screen.getByLabelText('Runs per page'), '200');
    await waitFor(() => expect(lastParams()).toEqual({ limit: 200, offset: 0 }));
  });

  it.each([
    ['value', 'current', '13.5 frozen g/L', 'Current'],
    ['missing', 'current', 'No value', 'Current'],
    ['incompatible', 'current', 'Incompatible', 'Current'],
    ['ambiguous', 'current', 'Ambiguous', 'Current'],
    ['value', 'stale', '13.5 frozen g/L', 'Stale'],
  ] as Array<
    [Outcome, Freshness, string, string]
  >)('renders a %s outcome that is %s', async (outcome, freshness, text, badge) => {
    const scalar = cell().scalar!;
    matrix.mockResolvedValue(
      study({
        rows: [
          run({
            cells: [
              cell({
                freshness,
                freshness_reasons: freshness === 'stale' ? ['run_changed'] : [],
                scalar: {
                  ...scalar,
                  outcome,
                  value: outcome === 'value' ? 13.5 : null,
                  reason: outcome === 'value' ? null : 'no_eligible_observations',
                },
              }),
            ],
          }),
        ],
      })
    );
    render();
    const row = await screen.findByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent(text);
    expect(within(row).getByTitle(new RegExp(`^${badge}`))).toBeInTheDocument();
    if (freshness === 'stale') expect(row).toHaveTextContent('Stale: the run data changed');
  });

  it('shows an unavailable payload as unavailable and never as missing science', async () => {
    matrix.mockResolvedValue(
      study({
        rows: [
          run({
            cells: [
              cell({
                freshness: 'unavailable',
                unavailable_reason: 'retained_payload_unavailable',
                scalar: null,
                evidence: null,
              }),
            ],
          }),
        ],
      })
    );
    render();
    const row = await screen.findByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent('Unavailable');
    expect(row).toHaveTextContent('the retained result can no longer be read');
  });

  it('keeps a stale number and a running job visible together', async () => {
    matrix.mockResolvedValue(
      study({
        rows: [
          run({
            cells: [
              cell({
                freshness: 'stale',
                freshness_reasons: ['spec_changed'],
                latest_job: {
                  id: ids.job,
                  spec_version_id: ids.specVersion,
                  state: 'running',
                  failure_code: null,
                  control_revision: '9007199254740993',
                  created_at: '2026-09-05T00:00:00Z',
                },
              }),
            ],
          }),
        ],
      })
    );
    render();
    const row = await screen.findByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent('13.5 frozen g/L');
    expect(row).toHaveTextContent('Stale: the definition changed');
    expect(within(row).getByTitle('Latest job running')).toBeInTheDocument();
  });

  it('refuses an over-capacity cohort explicitly and offers no value sort', async () => {
    matrix.mockResolvedValue(study({ cohort_complete: false, over_capacity: true }));
    render();
    await screen.findByRole('row', { name: /Run A/ });
    expect(screen.getByText(/exceeds the prepared cohort capacity/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sort by Peak titer/ })).toBeNull();
  });

  it('queues an explicit run and version selection at the current study revision', async () => {
    const user = userEvent.setup();
    vi.mocked(experimentResponsesAPI.recompute).mockResolvedValue(recomputeReceipt());
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 runs' }));
    await screen.findByText(/Queued batch/);
    const [experimentId, body, key, etag] = vi.mocked(experimentResponsesAPI.recompute).mock
      .calls[0];
    expect(experimentId).toBe(ids.experiment);
    expect(body).toEqual({
      run_ids: [ids.run],
      spec_version_ids: [preparedResponse.spec_version_id],
    });
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"experiment:${ids.experiment}:7"`);
  });

  it('preserves the selection and offers a reload when the study revision moved', async () => {
    const user = userEvent.setup();
    vi.mocked(experimentResponsesAPI.recompute).mockRejectedValue(
      new APIError(412, 'Precondition Failed')
    );
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 runs' }));
    await screen.findByText(/This study changed/);
    expect(screen.getByRole('checkbox', { name: 'Select run Run A' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Reload results' }));
    await waitFor(() => expect(matrix.mock.calls.length).toBeGreaterThan(1));
  });

  it('names each refused run and version from the server diagnostics', async () => {
    const user = userEvent.setup();
    vi.mocked(experimentResponsesAPI.recompute).mockRejectedValue(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'selection_ineligible',
          errors: [{ pointer: '/run_ids/0', code: 'run_archived' }],
          error_total: 1,
        },
      })
    );
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 runs' }));
    expect(await screen.findByText(/Nothing was queued/)).toBeInTheDocument();
    expect(screen.getByText('/run_ids/0: Archived runs cannot be recomputed.')).toBeInTheDocument();
  });

  it('hides recompute and jobs when the session does not advertise them', async () => {
    access.recompute = false;
    access.jobs = false;
    render();
    await screen.findByRole('row', { name: /Run A/ });
    expect(screen.queryByRole('checkbox', { name: 'Select run Run A' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Recompute/ })).toBeNull();
    expect(screen.queryByRole('tab', { name: 'Jobs' })).toBeNull();
  });

  it('follows a queued cell to its finished value without a page reload', async () => {
    const queued = study({
      rows: [
        run({
          cells: [
            cell({
              freshness: 'uncomputed',
              scalar: null,
              latest_job: {
                id: ids.job,
                spec_version_id: ids.specVersion,
                state: 'queued',
                failure_code: null,
                control_revision: '2',
                created_at: '2026-09-05T00:00:00Z',
              },
            }),
          ],
        }),
      ],
    });
    const finished = study({
      rows: [
        run({
          cells: [
            cell({
              latest_job: {
                id: ids.job,
                spec_version_id: ids.specVersion,
                state: 'succeeded',
                failure_code: null,
                control_revision: '2',
                created_at: '2026-09-05T00:00:00Z',
              },
            }),
          ],
        }),
      ],
    });
    matrix.mockResolvedValueOnce(queued).mockResolvedValue(finished);
    vi.useFakeTimers();
    try {
      render();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      const queuedRow = screen.getByRole('row', { name: /Run A/ });
      expect(queuedRow).toHaveTextContent('Queued');
      expect(queuedRow).not.toHaveTextContent('13.5 frozen g/L');

      // One interval reaches the finished jobs; the next renders them and asks for nothing
      // more, because no cell still names a job that can change.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
      });
      const finishedRow = screen.getByRole('row', { name: /Run A/ });
      expect(finishedRow).toHaveTextContent('Succeeded');
      expect(finishedRow).toHaveTextContent('13.5 frozen g/L');
      expect(matrix).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('unmounts the private cohort when the study is no longer visible', async () => {
    matrix.mockRejectedValue(new APIError(404, 'Not Found'));
    render();
    expect(await screen.findByText(/This study design is unavailable/)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Response results' })).toBeNull();
  });
});

describe('Matrix export', () => {
  it('exports the selection currently shown, in the chosen format', async () => {
    const user = userEvent.setup();
    vi.mocked(studyResultsAPI.exportMatrix).mockResolvedValue({
      blob: new Blob(['run,value\n'], { type: 'text/csv' }),
      filename: 'experiment-matrix.csv',
    });
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('checkbox', { name: 'Final biomass' }));
    await waitFor(() => expect(lastParams().response_ids).toEqual([ids.secondResponse]));
    await user.click(screen.getByRole('button', { name: /Sort by Peak titer ascending/ }));
    await waitFor(() => expect(lastParams().sort_response_id).toBe(ids.response));
    await user.selectOptions(screen.getByLabelText('Export format'), 'json');
    await user.click(screen.getByRole('button', { name: 'Export current matrix' }));
    await screen.findByText(/Downloaded the exact selection/);
    expect(studyResultsAPI.exportMatrix).toHaveBeenCalledTimes(1);
    expect(vi.mocked(studyResultsAPI.exportMatrix).mock.calls[0][1]).toEqual({
      response_ids: [ids.secondResponse],
      limit: 50,
      offset: 0,
      sort_response_id: ids.response,
      direction: 'asc',
      format: 'json',
    });
  });

  it('issues one export request however many clicks land before it resolves', async () => {
    let release: (file: { blob: Blob; filename: string }) => void = () => {};
    vi.mocked(studyResultsAPI.exportMatrix).mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      })
    );
    render();
    await screen.findByRole('row', { name: /Run A/ });
    const button = screen.getByRole('button', { name: 'Export current matrix' });
    await act(async () => {
      fireEvent.click(button);
      fireEvent.click(button);
    });
    expect(studyResultsAPI.exportMatrix).toHaveBeenCalledTimes(1);
    await act(async () => {
      release({ blob: new Blob(['run,value\n'], { type: 'text/csv' }), filename: 'matrix.csv' });
    });
    await screen.findByText(/Downloaded the exact selection/);
  });

  it('shows the server refusal and offers no client-side substitute', async () => {
    const user = userEvent.setup();
    vi.mocked(studyResultsAPI.exportMatrix).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', { detail: { code: 'invalid_representation' } })
    );
    render();
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('button', { name: 'Export current matrix' }));
    expect(
      await screen.findByText('The server refused this export: 422 invalid_representation')
    ).toBeInTheDocument();
    expect(screen.queryByText(/Downloaded/)).toBeNull();
  });
});
