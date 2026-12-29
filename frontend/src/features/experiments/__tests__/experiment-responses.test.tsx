import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import {
  responseSaveReceipt as receipt,
  selectedMetricFixture,
  yieldResponseDefinition,
} from '@/__tests__/fixtures/response';
import { renderWithProviders } from '@/__tests__/test-utils';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import {
  experimentResponsesAPI,
  type ScalarResponseDefinition as ResponseDefinition,
} from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { APIError, NetworkError } from '@/lib/api/errors';
import { ExperimentResponses } from '../components/experiment-responses';
import { ids, spec as peakSpec } from './study-results-fixtures';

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

const { experiment: id, metric, unit } = ids;
const definition: ResponseDefinition = {
  id: ids.response,
  label: 'Peak titer',
  position: 1,
  objective: 'target',
  target_value: '2.50',
  range_low: null,
  range_high: null,
  is_primary: true,
  analysis_scale: 'raw',
  quantity: null,
  retired_at: null,
  active_spec: {
    id: ids.specVersion,
    version: 2,
    spec: peakSpec,
    spec_digest: 'a'.repeat(64),
    method: 'max:v1',
    metric_id: metric,
    output_unit_id: unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
};
const experiment = experimentFixture({ id, planned_unit_count: 1 });
const page = (revision = '1') => ({
  data: { responses: [definition], total: 1, limit: 20, offset: 0 },
  etag: `"experiment:${id}:${revision}"`,
});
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
        quantity_kind: null,
        species: null,
        assay_type: null,
        method: null,
        wavelength: null,
        basis: null,
        reported_as: null,
        analysis_role: null,
        updated_at: '2026-09-05T00:00:00Z',
      },
    ],
    total: 1,
  });
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    catalogue_epoch: '1',
    metrics: [
      selectedMetricFixture({
        id: metric,
        default_unit_id: unit,
        updated_at: experiment.updated_at,
      }),
    ],
  });
  save.mockResolvedValue(receipt);
});

function render(study = experiment) {
  return renderWithProviders(<ExperimentResponses experiment={study} active />);
}

async function editPeakTiter(study = experiment) {
  const user = userEvent.setup();
  await render(study);
  await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
  return user;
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
  await render();
  expect(await screen.findByText('Unknown objective')).toBeVisible();
  expect(screen.getByText(/unknown window/)).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Edit response Peak titer' })).toBeDisabled();
});

describe('Responses section', () => {
  it('lists each definition with its objective, calculation and immutable spec version', async () => {
    await render();
    const row = await screen.findByRole('row', { name: /Peak titer/ });
    expect(row).toHaveTextContent('Target value 2.50');
    expect(row).toHaveTextContent('Maximum of Titer, every observation, in g/L');
    expect(row).toHaveTextContent('Version 2');
    expect(row).toHaveTextContent('Primary');
    expect(screen.queryByText('1 / 12 active')).not.toBeInTheDocument();
  });

  it('lists a balance and still opens the scalar editor', async () => {
    const snapshot = page();
    vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
      ...snapshot,
      data: {
        ...snapshot.data,
        responses: [
          definition,
          { ...yieldResponseDefinition(metric, unit), position: 2, is_primary: false },
        ],
        total: 2,
      },
    });
    await render();
    const row = await screen.findByRole('row', { name: /Yield/ });
    expect(row).toHaveTextContent('in g/g');
    expect(row).toHaveTextContent('Active');
    await userEvent.click(within(row).getByText('Definition details'));
    expect(within(row).getByText('Formed concentration · Titer')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Edit response Yield' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Edit all active' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Add response' }));
    const [existing, added] = screen.getAllByLabelText('Label');
    expect(existing).toHaveValue('Peak titer');
    expect(existing).toBeEnabled();
    expect(added).toHaveValue('');
  });

  it('sends only a changed label when the original has padded spec and decimal strings', async () => {
    const original = definition.active_spec.spec;
    const spec: typeof original = {
      ...original,
      input: { ...original.input, source_kind: 'assay_results', assay_method: '  HPLC  ' },
    };
    const snapshot = page();
    vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
      ...snapshot,
      data: {
        ...snapshot.data,
        responses: [
          {
            ...definition,
            target_value: ' 2.50 ',
            active_spec: {
              ...definition.active_spec,
              spec,
            },
          },
        ],
      },
    });
    const user = await editPeakTiter();
    await user.clear(screen.getByLabelText('Label'));
    await user.type(screen.getByLabelText('Label'), 'Peak titer revised');
    expect(screen.queryByText(/prediction checks/)).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(save.mock.calls[0][1]).toEqual({
      responses: [{ id: 'eeeeeeee-1111-4222-8333-444444444444', label: 'Peak titer revised' }],
      change_reason: 'correction',
    });
  });

  it('names unknown phase and event selectors and definition detail values', async () => {
    type Spec = ResponseDefinition['active_spec']['spec'];
    const original = definition.active_spec.spec;
    const rows: ResponseDefinition[] = [
      {
        ...definition,
        label: 'Unknown method response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            input: {
              ...original.input,
              source_kind: 'constructor' as Spec['input']['source_kind'],
              assay_method: 'Future instrument',
            },
            calculation: {
              ...original.calculation,
              method: 'constructor',
            } as unknown as Spec['calculation'],
            selection: {
              ...original.selection,
              window: {
                kind: 'phase',
                phase: {
                  policy: 'by_cycle',
                },
              } as unknown as Spec['selection']['window'],
            },
          },
        },
      },
      {
        ...definition,
        id: 'eeeeeeee-1111-4222-8333-444444444445',
        label: 'Event response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            calculation: {
              method: 'event_value:v1',
              parameters: { selection: 'constructor', tolerance_hours: 1 },
            } as unknown as Spec['calculation'],
            selection: {
              ...original.selection,
              window: {
                kind: 'event',
                event: {
                  policy: 'by_cycle',
                },
              } as unknown as Spec['selection']['window'],
            },
          },
        },
      },
      {
        ...definition,
        id: 'eeeeeeee-1111-4222-8333-444444444446',
        label: 'Rate response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            calculation: {
              method: 'rate:v1',
              parameters: {
                fit: 'robust',
                input_basis: { unit_id: unit, dimensionless: false },
              },
            } as unknown as Spec['calculation'],
          },
        },
      },
    ];
    const snapshot = page();
    vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
      ...snapshot,
      data: { ...snapshot.data, responses: rows, total: 3 },
    });
    const user = userEvent.setup();
    await render();
    const phase = within(await screen.findByRole('row', { name: /Unknown method response/ }));
    const event = within(screen.getByRole('row', { name: /Event response/ }));
    const rate = within(screen.getByRole('row', { name: /Rate response/ }));
    expect(phase.getByText(/unknown phase selector/)).toBeVisible();
    expect(event.getByText(/unknown event selector/)).toBeVisible();
    await user.click(phase.getByText('Definition details'));
    expect(await phase.findByText('Unknown method')).toBeVisible();
    expect(phase.getByText('Unknown source')).toBeVisible();
    expect(phase.queryByText('Assay method')).toBeNull();
    await user.click(event.getByText('Definition details'));
    expect(await event.findByText('Unknown event selection')).toBeVisible();
    await user.click(rate.getByText('Definition details'));
    expect(await rate.findByText('Unknown fit')).toBeVisible();
    await user.click(rate.getByRole('button', { name: 'Edit response Rate response' }));
    expect(screen.getByLabelText('Rate fit')).toHaveValue('robust');
  });

  it('saves a context-only edit without resending the spec', async () => {
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'descriptive');
    expect(screen.queryByText(/prediction checks/)).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(save).toHaveBeenCalledTimes(1);
    const [, body, key, etag] = save.mock.calls[0];
    expect(body).toEqual({
      responses: [{ id: definition.id, objective: 'descriptive', target_value: null }],
      change_reason: 'protocol_update',
    });
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"experiment:${id}:1"`);
  });

  it.each([
    { revision: '1', warn: false },
    { revision: '2', warn: true },
  ])('checks a zero unit count against response revision $revision', async ({ revision, warn }) => {
    vi.mocked(experimentResponsesAPI.list).mockResolvedValue(page(revision));
    const user = await editPeakTiter(experimentFixture({ id, planned_unit_count: 0 }));
    await user.click(screen.getByLabelText('Retire this response'));
    expect(Boolean(screen.queryByText(/prediction checks/))).toBe(warn);
  });

  it('warns before retirement and clears the warning on undo', async () => {
    const user = await editPeakTiter();
    const retire = screen.getByLabelText('Retire this response');
    await user.click(retire);
    expect(
      screen.getByText(/closes any prediction checks awaiting a run for Peak titer/)
    ).toBeVisible();
    await user.click(retire);
    expect(screen.queryByText(/prediction checks/)).toBeNull();
  });

  it('sends the full effective spec when the calculation changes', async () => {
    const user = await editPeakTiter();
    await user.click(screen.getByLabelText('Include suspect observations'));
    expect(screen.getByText(/prediction checks/)).toHaveTextContent(
      /comparisons become unavailable/
    );
    await user.click(screen.getByRole('radio', { name: 'Data curation' }));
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
      change_reason: 'data_curation',
    });
  });

  it('retains a conflicted draft until the latest revision is reviewed, then sends a fresh key', async () => {
    save.mockRejectedValueOnce(new APIError(412, 'Precondition failed'));
    const user = await editPeakTiter();
    await user.clear(screen.getByLabelText('Label'));
    await user.type(screen.getByLabelText('Label'), 'Peak titer (72 h)');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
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
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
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
    await render();
    await user.click(await screen.findByRole('button', { name: 'Add response' }));
    const [existing, added] = screen.getAllByLabelText('Analysis scale');
    expect(existing).toBeDisabled();
    expect(existing).toHaveValue('raw');
    expect(added).toHaveValue('raw');
    expect(added).toHaveDisplayValue('Raw scale · arithmetic mean');
    expect(added).toHaveAccessibleDescription(/equal variance on this scale/);
    await user.selectOptions(added, 'log');
    expect(added).toHaveDisplayValue('Log scale · geometric mean');
    await user.type(screen.getAllByLabelText('Label')[1], 'Peak acetate');
    await user.click(screen.getAllByLabelText('Metric')[1]);
    await user.click(await screen.findByRole('option', { name: /Titer/ }));
    await user.selectOptions(screen.getAllByLabelText('Output unit')[1], unit);
    expect(screen.queryByText(/prediction checks/)).toBeNull();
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
    await render();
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
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(screen.queryByLabelText('Objective')).toBeNull());
    expect(screen.queryByRole('button', { name: 'Recover saved response batch' })).toBeNull();
  });

  it('requires a change reason (and note for Other) when editing or retiring an existing response', async () => {
    const user = await editPeakTiter();
    await user.click(screen.getByLabelText('Retire this response'));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Select a change reason.')).toBeVisible();
    expect(save).not.toHaveBeenCalled();

    await user.click(screen.getByRole('radio', { name: 'Other' }));
    const note = screen.getByLabelText('Note (required)');
    expect(note).toBeRequired();
    await user.type(note, '   ');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Enter a note when selecting Other.')).toBeVisible();
    expect(save).not.toHaveBeenCalled();

    await user.clear(note);
    await user.type(note, 'Replaced by HPLC assay');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(save.mock.calls[0][1]).toEqual({
      responses: [{ id: definition.id, retire: true }],
      change_reason: 'other',
      change_reason_note: 'Replaced by HPLC assay',
    });
  });
});
