import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { createTestQueryClient } from '@/__tests__/query-client';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import {
  experimentResponsesAPI,
  type ResponseDefinition,
  type ResponsePage,
} from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { APIError, NetworkError } from '@/lib/api/errors';
import type { ResponseBatch } from '@/lib/validation/experiment-responses.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { ExperimentResponses } from '../components/experiment-responses';
import { useStudyCommand } from '../hooks/use-study-command';

const access = vi.hoisted(() => ({ write: true }));
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { list: vi.fn(), save: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { catalogUnits: vi.fn(), units: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: { metrics: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), getEvents: vi.fn(), getData: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (operation: string) => operation !== 'responses.write' || access.write,
    retains: (operation: string) => operation !== 'responses.write' || access.write,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const id = 'ffffffff-1111-4222-8333-444444444444';
const metric = 'aaaaaaaa-1111-4222-8333-444444444444';
const unit = 'bbbbbbbb-1111-4222-8333-444444444444';
const definition: ResponseDefinition = {
  id: 'eeeeeeee-1111-4222-8333-444444444444',
  label: 'Peak titer',
  position: 1,
  objective: 'target',
  target_value: '2.50',
  range_low: null,
  range_high: null,
  is_primary: true,
  analysis_scale: 'raw',
  retired_at: null,
  active_spec: {
    id: 'dddddddd-1111-4222-8333-444444444444',
    version: 2,
    spec: {
      schema_version: 1,
      input: {
        metric_id: metric,
        source_kind: 'measurements',
        acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
        assay_method: null,
      },
      selection: {
        window: { kind: 'all' },
        quality: ['good'],
        missing_policy: 'no_result_with_reason',
      },
      calculation: { method: 'max:v1', parameters: {} },
      output: { unit_id: unit, dimensionless: false },
    },
    spec_digest: 'a'.repeat(64),
    method: 'max:v1',
    metric_id: metric,
    output_unit_id: unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
};
const experiment: ExperimentDetail = experimentFixture({
  id,
});
const page = (revision = '1') => ({
  data: { responses: [definition], total: 1, limit: 20, offset: 0 },
  etag: `"experiment:${id}:${revision}"`,
});
const receipt = {
  receipt_id: id,
  idempotency_key: 'ui-test',
  status_code: 200,
  operation: 'experiment.responses.write' as const,
  committed_at: experiment.created_at,
  result: { kind: 'experiment' as const, id, record_revision: '2', context_revision: '2' },
};
const save = vi.mocked(experimentResponsesAPI.save);

beforeEach(() => {
  vi.clearAllMocks();
  access.write = true;
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue(page());
  vi.mocked(experimentsAPI.get).mockResolvedValue(experiment);
  vi.mocked(experimentDesignAPI.catalogUnits).mockResolvedValue([
    {
      id: unit,
      name: 'gram per litre',
      symbol: 'g/L',
      unit_type: 'concentration',
      base_unit_id: null,
    },
  ]);
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [
      {
        id: metric,
        code: 'titer',
        display_name: 'Titer',
        is_timeseries: true,
        is_active: true,
        is_reviewed: false,
        default_unit_id: unit,
        measurement_category: null,
        updated_at: '2026-09-05T00:00:00Z',
      },
    ],
    total: 1,
  });
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    catalogue_epoch: '1',
    metrics: [
      {
        id: metric,
        code: 'titer',
        display_name: 'Titer',
        measurement_category: null,
        default_unit_id: unit,
        method: null,
        basis: null,
        wavelength: null,
        assay_type: null,
        is_timeseries: true,
        is_active: true,
        is_reviewed: false,
        updated_at: experiment.updated_at,
      },
    ],
  });
  save.mockResolvedValue(receipt);
});

function render() {
  return renderWithProviders(<ExperimentResponses experiment={experiment} active />);
}

it('shows an unknown definition window and objective without enabling edits', async () => {
  const current = page();
  const response: ResponseDefinition = {
    ...definition,
    objective: 'rank' as ResponseDefinition['objective'],
    active_spec: {
      ...definition.active_spec,
      spec: {
        ...definition.active_spec.spec,
        selection: {
          ...definition.active_spec.spec.selection,
          window: {
            kind: 'cycle',
          } as unknown as ResponseDefinition['active_spec']['spec']['selection']['window'],
        },
      },
    },
  };
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    ...current,
    data: { ...current.data, responses: [response] },
  });
  render();
  expect(await screen.findByText('Unknown objective')).toBeVisible();
  expect(screen.getByText(/unknown window/)).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Edit response Peak titer' })).toBeDisabled();
});

describe('Responses section', () => {
  it('lists each definition with its objective, calculation and immutable spec version', async () => {
    render();
    const row = await screen.findByRole('row', { name: /Peak titer/ });
    expect(row).toHaveTextContent('Target value 2.50');
    expect(row).toHaveTextContent('Maximum of Titer, every observation, in g/L');
    expect(row).toHaveTextContent('Version 2');
    expect(row).toHaveTextContent('Primary');
    expect(screen.queryByText('1 / 12 active')).not.toBeInTheDocument();
  });

  it('saves a context-only edit without resending the spec', async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
    await user.selectOptions(screen.getByLabelText('Objective'), 'descriptive');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(save).toHaveBeenCalledTimes(1);
    const [, body, key, etag] = save.mock.calls[0];
    expect(body).toEqual({
      responses: [{ id: definition.id, objective: 'descriptive', target_value: null }],
    });
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"experiment:${id}:1"`);
  });

  it('sends the full effective spec when the calculation changes', async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
    await user.click(screen.getByLabelText('Include suspect observations'));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    const [, body] = save.mock.calls[0];
    expect(body).toEqual({
      responses: [
        {
          id: definition.id,
          spec: {
            ...definition.active_spec.spec,
            selection: { ...definition.active_spec.spec.selection, quality: ['good', 'suspect'] },
          },
        },
      ],
    });
  });

  it('retains a conflicted draft until the latest revision is reviewed, then sends a fresh key', async () => {
    save.mockRejectedValueOnce(new APIError(412, 'Precondition failed'));
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
    await user.clear(screen.getByLabelText('Label'));
    await user.type(screen.getByLabelText('Label'), 'Peak titer (72 h)');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText(/This experiment changed/);
    expect(screen.getByLabelText('Label')).toHaveValue('Peak titer (72 h)');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    vi.mocked(experimentsAPI.get).mockResolvedValue({ ...experiment, record_revision: '2' });
    vi.mocked(experimentResponsesAPI.list).mockResolvedValue(page('2'));
    await user.click(screen.getByRole('button', { name: 'Load latest responses' }));
    await user.click(
      await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
    );
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    const [first, retry] = save.mock.calls;
    expect(retry[3]).toBe(`"experiment:${id}:2"`);
    expect(retry[2]).not.toBe(first[2]);
    expect(retry[1]).toEqual(first[1]);
  });

  it('replays an uncertain batch with the same body, key and revision', async () => {
    save.mockRejectedValueOnce(new NetworkError('Lost response'));
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
    await user.click(screen.getByRole('button', { name: 'Recover saved response batch' }));
    await user.click(screen.getByRole('button', { name: 'Retry saved batch' }));
    await screen.findByText('Response changes saved.');
    const [first, retry] = save.mock.calls;
    expect(retry.slice(0, 4)).toEqual(first.slice(0, 4));
  });

  it('declares the analysis scale of a new response and locks it on an existing one', async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Add response' }));
    const [existing, added] = screen.getAllByLabelText('Analysis scale');
    expect(existing).toBeDisabled();
    expect(existing).toHaveValue('raw');
    expect(added).toHaveValue('raw');
    await user.selectOptions(added, 'log');
    await user.type(screen.getAllByLabelText('Label')[1], 'Peak acetate');
    await user.click(screen.getAllByLabelText('Metric')[1]);
    await user.click(await screen.findByRole('option', { name: /Titer/ }));
    await user.selectOptions(screen.getAllByLabelText('Output unit')[1], unit);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    const [, body] = save.mock.calls[0];
    expect(body.responses).toEqual([
      expect.objectContaining({ label: 'Peak acetate', analysis_scale: 'log' }),
    ]);
  });

  it('lets a viewer inspect definitions without any authoring control', async () => {
    const user = userEvent.setup();
    access.write = false;
    render();
    await screen.findByRole('row', { name: /Peak titer/ });
    expect(
      screen.getByText('Planning changes are unavailable in this workspace.')
    ).toBeInTheDocument();
    await user.click(screen.getByText('Definition details'));
    await screen.findByText('Time-series measurements');
    expect(screen.getByText('good')).toBeInTheDocument();
    expect(screen.getByText(definition.active_spec.id)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Edit/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add response' })).toBeNull();
  });

  it('drops a private draft when the study is no longer visible', async () => {
    save.mockRejectedValueOnce(new APIError(404, 'Not found'));
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(screen.queryByLabelText('Objective')).toBeNull());
    expect(screen.queryByRole('button', { name: 'Recover saved response batch' })).toBeNull();
  });
});

function setupCommand() {
  const client = createTestQueryClient();
  return renderHook(
    () =>
      useStudyCommand<ResponsePage, ResponseBatch>({
        experimentId: id,
        write: (body, key, etag, signal) =>
          experimentResponsesAPI.save(id, body, key, etag, { signal }),
        readLatest: (signal) => experimentResponsesAPI.list(id, {}, { signal }),
        onDenied: vi.fn(),
      }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
}

it('sends one batch when the same render submits twice', async () => {
  let resolve!: (value: typeof receipt) => void;
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      })
  );
  const { result } = setupCommand();
  const submit = result.current.submit;
  const body: ResponseBatch = { responses: [{ id: definition.id, objective: 'minimize' }] };
  let submission!: Promise<unknown>;
  act(() => {
    submission = submit(body, `"experiment:${id}:1"`, ['Peak titer']);
    void submit(body, `"experiment:${id}:1"`, ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(1);
  await act(async () => {
    resolve(receipt);
    await submission;
  });
});

it('allows a corrected batch after refusing an oversized body locally', async () => {
  const { result } = setupCommand();
  await act(async () => {
    await result.current.submit(
      { responses: [{ id: definition.id, label: 'x'.repeat(4 * 1024 * 1024) }] },
      'revision',
      ['Peak titer']
    );
  });
  expect(save).not.toHaveBeenCalled();
  expect(result.current.error).toContain('4 MiB');
  await act(async () => {
    await result.current.submit(
      { responses: [{ id: definition.id, label: 'Titer' }] },
      'revision',
      ['Peak titer']
    );
  });
  expect(save).toHaveBeenCalledTimes(1);
  expect(result.current.saved).toBe(true);
});

it('keeps a recovered request active when the closed request settles late', async () => {
  let finishClosed!: (value: typeof receipt) => void;
  let finishRecovered!: (value: typeof receipt) => void;
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        finishClosed = done;
      })
  );
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        finishRecovered = done;
      })
  );
  const { result } = setupCommand();
  const body: ResponseBatch = { responses: [{ id: definition.id, objective: 'minimize' }] };
  let closed!: Promise<unknown>;
  let recovered!: Promise<unknown>;
  act(() => {
    closed = result.current.submit(body, 'revision', ['Peak titer']);
    result.current.close();
    recovered = result.current.submit(body, 'revision', ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(2);
  expect(save.mock.calls[1].slice(0, 4)).toEqual(save.mock.calls[0].slice(0, 4));
  await act(async () => {
    finishClosed(receipt);
    await closed;
  });
  expect(result.current.busy).toBe(true);
  await act(async () => {
    await result.current.submit(body, 'revision', ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(2);
  await act(async () => {
    finishRecovered(receipt);
    await recovered;
  });
  expect(result.current.saved).toBe(true);
});
