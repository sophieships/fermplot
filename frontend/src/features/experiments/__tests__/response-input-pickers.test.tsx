import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import {
  type ResponseInputRun,
  responseInputAPI,
} from '@/lib/api/endpoints/response-input-discovery';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import { ResponseBindingsEditor } from '../components/response-bindings-editor';
import { ResponseSpecFields } from '../components/response-spec-fields';
import { type SpecDraft, specDraft } from '../lib/response-drafts';
import { selectedMetricFixture } from './response-fixtures';

vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: {
        runs: vi.fn(),
        acquisitions: vi.fn(),
        events: vi.fn(),
        phases: vi.fn(),
        metrics: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
const auth = vi.hoisted(() => ({ scopeKey: 'person:workspace' }));
vi.mock('@/providers/auth-provider', () => ({ useCurrentUser: () => auth }));
const study = {
  experiment_id: 'ffffffff-1111-4222-8333-444444444444',
  record_revision: '3',
  context_revision: '4',
};
const run: ResponseInputRun = {
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  name: 'Fermenter A',
  data_revision: '5',
  status: RunStatus.COMPLETED,
  membership: 'home',
  reference_id: null,
  reference_label: null,
};
const acquisition = {
  id: 'bbbbbbbb-1111-4222-8333-444444444444',
  run_id: run.id,
  source_kind: 'timeseries' as const,
  identity_status: 'recorded' as const,
  native_origin: { schema_version: 1 as const, kind: 'absolute_utc' as const },
  instrument_label: 'Probe',
  channel_label: 'A',
  technical_replicate_label: null,
};
const acquisitionPage = (current = run): ResponseAcquisitionPage => ({
  context: { study, run: current },
  acquisitions: [acquisition],
  total: 51,
  limit: 50,
  offset: 0,
  selection_mode: 'page',
});
const props = {
  experimentId: study.experiment_id,
  kind: 'acquisition' as const,
  sourceKind: 'measurements' as const,
  bindings: [],
  disabled: false,
  onChange: vi.fn(),
};
type ResponseAcquisitionPage = Awaited<ReturnType<typeof responseInputAPI.acquisitions>>;

const selectedMetric = selectedMetricFixture({ id: acquisition.id, is_active: false });

beforeEach(() => {
  vi.clearAllMocks();
  for (const method of Object.values(responseInputAPI)) vi.mocked(method).mockReset();
  vi.mocked(metricsAPI.list).mockReset();
  auth.scopeKey = 'person:workspace';
  vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => ({
    study,
    runs: [run],
    total: 51,
    limit: params.ids?.length ?? 50,
    offset: params.offset ?? 0,
    selection_mode: params.ids ? 'explicit' : 'page',
  }));
  vi.mocked(responseInputAPI.acquisitions).mockResolvedValue(acquisitionPage());
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [selectedMetric],
    catalogue_epoch: '9',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 51 });
});

describe('Response binding discovery', () => {
  it('labels an unrecognized run membership without treating it as a reference', async () => {
    vi.mocked(responseInputAPI.runs).mockResolvedValue({
      study,
      runs: [{ ...run, membership: 'external' as ResponseInputRun['membership'] }],
      total: 1,
      limit: 50,
      offset: 0,
      selection_mode: 'page',
    });
    renderWithProviders(<ResponseBindingsEditor {...props} />);
    expect(
      await screen.findByRole('option', { name: 'Fermenter A · Unknown membership' })
    ).toBeVisible();
  });

  it('requires reference opt-in, labels membership, and clears choices on pagination and source changes', async () => {
    const user = userEvent.setup();
    const reference: ResponseInputRun = {
      ...run,
      membership: 'reference',
      reference_id: acquisition.id,
      reference_label: 'Baseline',
      status: RunStatus.ARCHIVED,
    };
    vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => ({
      study,
      runs: params.include_references ? [reference] : [],
      total: 51,
      limit: 50,
      offset: params.offset ?? 0,
      selection_mode: 'page',
    }));
    vi.mocked(responseInputAPI.acquisitions).mockResolvedValue(acquisitionPage(reference));
    const view = renderWithProviders(<ResponseBindingsEditor {...props} />);
    await waitFor(() =>
      expect(responseInputAPI.runs).toHaveBeenCalledWith(
        study.experiment_id,
        expect.objectContaining({ include_references: false }),
        expect.anything()
      )
    );
    await user.click(screen.getByLabelText('Include current reference runs'));
    await user.selectOptions(await screen.findByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Probe · A' });
    expect(screen.getByRole('option', { name: /Fermenter A/ })).toHaveTextContent(
      'Reference: Baseline · Archived'
    );
    expect(responseInputAPI.acquisitions).toHaveBeenLastCalledWith(
      study.experiment_id,
      run.id,
      expect.objectContaining({ as_reference: true, source_kind: 'timeseries', limit: 50 }),
      expect.anything()
    );
    await user.selectOptions(screen.getByLabelText('Acquisition in that run'), acquisition.id);
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Next acquisitions' }));
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
    await waitFor(() =>
      expect(responseInputAPI.acquisitions).toHaveBeenLastCalledWith(
        study.experiment_id,
        run.id,
        expect.objectContaining({ offset: 50 }),
        expect.anything()
      )
    );
    await user.selectOptions(screen.getByLabelText('Acquisition in that run'), acquisition.id);
    await user.click(screen.getByRole('button', { name: 'Next runs' }));
    expect(screen.getByLabelText('Run')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
    view.rerender(<ResponseBindingsEditor {...props} sourceKind="assay_results" />);
    expect(screen.getByLabelText('Include current reference runs')).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
  });

  it('resolves saved IDs outside browse pages and retains a hidden reference until explicit removal', async () => {
    const user = userEvent.setup();
    vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => {
      if (params.ids) throw new APIError(404, 'Not Found', { detail: { code: 'not_found' } });
      return { study, runs: [], total: 0, limit: 50, offset: 0, selection_mode: 'page' };
    });
    renderWithProviders(
      <ResponseBindingsEditor
        {...props}
        bindings={[{ run_id: run.id, instance_id: acquisition.id }]}
      />
    );
    await screen.findByText(/Run unavailable/);
    expect(responseInputAPI.runs).toHaveBeenCalledWith(
      study.experiment_id,
      { ids: [run.id], include_references: true, include_archived: true },
      expect.anything()
    );
    expect(responseInputAPI.acquisitions).not.toHaveBeenCalled();
    expect(props.onChange).not.toHaveBeenCalled();
    expect(screen.getByText(/saved binding is retained/)).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: `Remove acquisition binding for ${run.id}` })
    );
    expect(props.onChange).toHaveBeenCalledWith([]);
  });

  it('does not admit late choices after scope change or a denied replacement page', async () => {
    const user = userEvent.setup();
    let settle!: (page: ResponseAcquisitionPage) => void;
    vi.mocked(responseInputAPI.acquisitions).mockImplementation(
      () =>
        new Promise((resolve) => {
          settle = resolve;
        })
    );
    const view = renderWithProviders(<ResponseBindingsEditor {...props} />);
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await waitFor(() => expect(responseInputAPI.acquisitions).toHaveBeenCalled());
    auth.scopeKey = 'person:other-workspace';
    vi.mocked(responseInputAPI.runs).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'not_found' } })
    );
    view.rerender(<ResponseBindingsEditor {...props} />);
    await act(async () => settle(acquisitionPage()));
    await screen.findByRole('button', { name: 'Retry runs' });
    expect(screen.queryByRole('option', { name: /Probe/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
  });

  it('resolves selected event metadata with reference authority and preserves untimed labels', async () => {
    const reference: ResponseInputRun = {
      ...run,
      membership: 'reference',
      reference_label: 'Control',
      reference_id: acquisition.id,
    };
    vi.mocked(responseInputAPI.runs).mockResolvedValue({
      study,
      runs: [reference],
      total: 500,
      limit: 1,
      offset: 0,
      selection_mode: 'explicit',
    });
    vi.mocked(responseInputAPI.events).mockResolvedValue({
      context: { study, run: reference },
      events: [
        { id: acquisition.id, event_type: 'Feed', event_ts_utc: null, time_source: 'unknown' },
      ],
      total: 500,
      limit: 1,
      offset: 0,
      selection_mode: 'explicit',
    });
    renderWithProviders(
      <ResponseBindingsEditor
        {...props}
        kind="event"
        bindings={[{ run_id: run.id, instance_id: acquisition.id }]}
      />
    );
    await screen.findByText(/Feed · Untimed/);
    expect(responseInputAPI.events).toHaveBeenCalledWith(
      study.experiment_id,
      run.id,
      { ids: [acquisition.id], as_reference: true },
      expect.anything()
    );
  });
});

describe('Event and phase choices', () => {
  const eventId = (n: number) => `cccccccc-1111-4222-8333-44444444444${n}`;
  const pageOf = {
    context: { study, run },
    total: 53,
    limit: 50,
    offset: 50,
    selection_mode: 'page' as const,
  };

  it('numbers events that would read the same by their position across pages', async () => {
    const user = userEvent.setup();
    vi.mocked(responseInputAPI.events).mockResolvedValue({
      ...pageOf,
      events: [
        { id: eventId(1), event_type: 'Feed', event_ts_utc: null, time_source: 'unknown' },
        { id: eventId(2), event_type: 'Feed', event_ts_utc: null, time_source: 'unknown' },
        { id: eventId(3), event_type: 'Harvest', event_ts_utc: null, time_source: 'unknown' },
      ],
    });
    renderWithProviders(<ResponseBindingsEditor {...props} kind="event" />);
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Harvest · Untimed' });
    expect(
      screen.getAllByRole('option', { name: /^Feed/ }).map((option) => option.textContent)
    ).toEqual(['Feed · Untimed · Event 51', 'Feed · Untimed · Event 52']);
  });

  it('names an event-bounded phase without the event id', async () => {
    const user = userEvent.setup();
    const phase = {
      phase_type: 'Fed-batch',
      start_event_id: eventId(1),
      end_event_id: null,
      start_ts_utc: null,
      end_ts_utc: null,
      start_time_hours: null,
      end_time_hours: 48,
    };
    vi.mocked(responseInputAPI.phases).mockResolvedValue({
      ...pageOf,
      phases: [
        { ...phase, id: eventId(4) },
        { ...phase, id: eventId(5) },
        { ...phase, id: eventId(6), end_time_hours: 72 },
      ],
    });
    renderWithProviders(<ResponseBindingsEditor {...props} kind="phase" />);
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Fed-batch · Event – 72 h (native)' });
    expect(
      screen.getAllByRole('option', { name: /48 h/ }).map((option) => option.textContent)
    ).toEqual([
      'Fed-batch · Event – 48 h (native) · Phase 51',
      'Fed-batch · Event – 48 h (native) · Phase 52',
    ]);
  });
});

describe('Response metric discovery', () => {
  it('keeps an inactive UUID label while browsing server pages and searching beyond the first page', async () => {
    const user = userEvent.setup();
    renderWithProviders(<RateFields />);
    await waitFor(() =>
      expect(screen.getByLabelText('Metric')).toHaveTextContent('Titer (titer) · Inactive')
    );
    expect(responseInputAPI.metrics).toHaveBeenCalledWith([selectedMetric.id], expect.anything());
    await user.click(screen.getByLabelText('Metric'));
    await user.click(await screen.findByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(metricsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 50, limit: 50 }),
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      )
    );
    await user.type(screen.getByLabelText('Search metrics'), 'ethanol');
    await waitFor(() =>
      expect(metricsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: 'ethanol', offset: 0, include_unreviewed: true }),
        expect.anything()
      )
    );
    await user.keyboard('{Escape}');
    expect(screen.getByLabelText('Metric')).toHaveTextContent('Titer (titer) · Inactive');
  });
});

const basisId = '11111111-1111-4222-8333-444444444444';
const outputId = '22222222-1111-4222-8333-444444444444';
const inverseId = '33333333-1111-4222-8333-444444444444';
const rateChoices = [
  {
    approval: {
      fit: 'linear' as const,
      input_basis: { unit_id: basisId, dimensionless: false },
      output_unit_id: outputId,
      rationale: 'Reviewed rate.',
    },
    relation: { output_unit_id: outputId, numerator_unit_id: basisId },
  },
  {
    approval: {
      fit: 'log_linear' as const,
      input_basis: { unit_id: basisId, dimensionless: false },
      output_unit_id: inverseId,
      rationale: 'Reviewed ratio scale.',
    },
    relation: { output_unit_id: inverseId, numerator_unit_id: null },
  },
];
function RateFields({ initial = specDraft() }: { initial?: SpecDraft }) {
  const [value, setValue] = useState({ ...initial, metricId: selectedMetric.id });
  return (
    <ResponseSpecFields
      experimentId={study.experiment_id}
      id="rate"
      draft={value}
      metrics={[{ ...selectedMetric, rate_choices: rateChoices }]}
      units={[
        {
          id: basisId,
          name: 'grams per litre',
          symbol: 'g/L',
          unit_type: 'concentration',
          base_unit_id: null,
        },
        {
          id: outputId,
          name: 'grams per litre per hour',
          symbol: 'g/L/h',
          unit_type: 'rate',
          base_unit_id: null,
        },
        {
          id: inverseId,
          name: 'inverse hours',
          symbol: 'h⁻¹',
          unit_type: 'rate',
          base_unit_id: null,
        },
      ]}
      disabled={false}
      onChange={setValue}
    />
  );
}

describe('Reviewed rate authoring', () => {
  it('uses only selected-metric approvals and resets invalid method, basis and output transitions', async () => {
    vi.mocked(responseInputAPI.metrics).mockResolvedValue({
      metrics: [{ ...selectedMetric, rate_choices: rateChoices }],
      catalogue_epoch: '10',
    });
    const user = userEvent.setup();
    renderWithProviders(<RateFields />);
    await screen.findByRole('option', { name: 'Rate' });
    await user.selectOptions(screen.getByLabelText('Calculation'), 'rate:v1');
    await user.selectOptions(screen.getByLabelText('Input basis'), basisId);
    expect(screen.getByLabelText('Output unit')).not.toHaveTextContent('Dimensionless');
    expect(screen.getByLabelText('Output unit')).not.toHaveTextContent('h⁻¹');
    await user.selectOptions(screen.getByLabelText('Output unit'), outputId);
    await user.selectOptions(screen.getByLabelText('Rate fit'), 'log_linear');
    expect(screen.getByLabelText('Input basis')).toHaveValue('');
    expect(screen.getByLabelText('Output unit')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Input basis'), basisId);
    await user.selectOptions(screen.getByLabelText('Output unit'), inverseId);
    await user.selectOptions(screen.getByLabelText('Calculation'), 'event_value:v1');
    expect(screen.getByLabelText('Window')).toHaveValue('event');
    expect(screen.getByLabelText('Output unit')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Calculation'), 'rate:v1');
    expect(screen.getByLabelText('Window')).toHaveValue('all');
    expect(screen.getByLabelText('Input basis')).toHaveValue('');
  });

  it('offers only catalog units as the output of a non-rate method', async () => {
    renderWithProviders(<RateFields />);
    await waitFor(() => expect(screen.getByLabelText('Metric')).toHaveTextContent(/Titer/));
    const output = screen.getByLabelText('Output unit');
    expect(within(output).queryByRole('option', { name: 'Dimensionless' })).toBeNull();
    expect(within(output).getByRole('option', { name: 'g/L — grams per litre' })).toBeVisible();
  });

  it('does not authorize rate from fallback metadata and preserves unavailable saved choices', async () => {
    const view = renderWithProviders(<RateFields />);
    await waitFor(() => expect(screen.getByLabelText('Metric')).toHaveTextContent(/Titer/));
    expect(screen.queryByRole('option', { name: 'Rate' })).not.toBeInTheDocument();
    view.unmount();
    renderWithProviders(
      <RateFields
        initial={{
          ...specDraft(),
          method: 'rate:v1',
          rateFit: 'log_linear',
          inputBasisChoice: basisId,
          outputChoice: inverseId,
        }}
      />
    );
    expect(await screen.findByText(/No current reviewed rate choices/)).toBeVisible();
    expect(screen.getByLabelText('Input basis')).toHaveValue(basisId);
    expect(screen.getByLabelText('Input basis')).toBeDisabled();
    expect(screen.getByLabelText('Output unit')).toHaveValue(inverseId);
  });
});
