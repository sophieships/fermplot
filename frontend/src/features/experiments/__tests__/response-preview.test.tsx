import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import {
  type ResponseInputRun,
  responseInputAPI,
} from '@/lib/api/endpoints/response-input-discovery';
import { type ResponsePreview, responsePreviewAPI } from '@/lib/api/endpoints/response-preview';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import type { Outcome, ReasonCode } from '@/lib/validation/prepared-study.schema';
import { PREVIEW_TOTAL_SECONDS } from '@/lib/validation/response-preview.schema';
import { ResponseEditor } from '../components/response-editor';
import type { ResponseDraft } from '../lib/response-drafts';
import type { MetricChoice, SpecDraft } from '../lib/response-spec-drafts';

vi.mock(
  '@/lib/api/endpoints/response-preview',
  () =>
    ({
      responsePreviewAPI: { preview: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-preview')>
);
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
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

const EXPERIMENT_ID = 'ffffffff-1111-4222-8333-444444444444';
const RUN_ID = 'aaaaaaaa-1111-4222-8333-444444444444';
const METRIC_ID = 'bbbbbbbb-1111-4222-8333-444444444444';
const UNIT_ID = 'cccccccc-1111-4222-8333-444444444444';
const ACQUISITION_ID = 'dddddddd-1111-4222-8333-444444444444';
const SOURCE_ID = 'eeeeeeee-1111-4222-8333-444444444444';
const FILE_ID = 'abababab-1111-4222-8333-444444444444';
const PLAN_ID = 'cdcdcdcd-1111-4222-8333-444444444444';
const DIGEST = 'a'.repeat(64);
const CHECKSUM = '0123456789abcdef'.padEnd(64, '0');

const study = { experiment_id: EXPERIMENT_ID, record_revision: '3', context_revision: '4' };
const run: ResponseInputRun = {
  id: RUN_ID,
  name: 'Fermenter A',
  data_revision: '5',
  status: RunStatus.COMPLETED,
  membership: 'home',
  reference_id: null,
  reference_label: null,
};
const unit: DesignCatalogUnit = {
  id: UNIT_ID,
  name: 'grams per litre',
  symbol: 'g/L',
  unit_type: 'concentration',
  base_unit_id: null,
};
const metric: MetricChoice = {
  id: METRIC_ID,
  code: 'titer',
  display_name: 'Titer',
  default_unit_id: UNIT_ID,
  is_active: true,
};

const spec: SpecDraft = {
  rateFit: 'linear',
  inputBasisChoice: '',
  method: 'max:v1',
  sourceKind: 'measurements',
  metricId: METRIC_ID,
  assayMethod: '',
  acquisitionPolicy: 'unique',
  acquisitionBindings: [],
  windowKind: 'all',
  startHours: '',
  endHours: '',
  phasePolicy: 'unique_type',
  phaseType: '',
  phaseBindings: [],
  event: { policy: 'unique_event_kind:v1', kind: '', bindings: [] },
  startEvent: { policy: 'unique_event_kind:v1', kind: '', bindings: [] },
  endEvent: { policy: 'unique_event_kind:v1', kind: '', bindings: [] },
  includeSuspect: false,
  eventSelection: 'nearest',
  toleranceHours: '',
  toleranceRule: undefined,
  titerBasis: '',
  densityKgPerL: '',
  outputChoice: UNIT_ID,
};
const expectedSpec = {
  schema_version: 1,
  input: {
    metric_id: METRIC_ID,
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
  output: { unit_id: UNIT_ID, dimensionless: false },
};

function draft(key: string, label: string): ResponseDraft {
  return {
    key,
    label,
    position: '1',
    objective: 'descriptive',
    targetValue: '',
    rangeLow: '',
    rangeHigh: '',
    isPrimary: true,
    analysisScale: 'raw',
    spec: { ...spec },
    balance: null,
    retire: false,
  };
}

function previewOf(
  outcome: Outcome,
  value: number | null,
  reason: ReasonCode | null
): ResponsePreview {
  return {
    schema_version: 1,
    kind: 'response_preview',
    committed: false,
    study,
    spec_digest: DIGEST,
    plan_registration_id: PLAN_ID,
    input_digest: 'b'.repeat(64),
    context_digest: 'c'.repeat(64),
    snapshot: {
      schema_version: 1,
      workspace_id: PLAN_ID,
      run_id: RUN_ID,
      run_revision: '5',
      run_origin_ts_utc: '2026-09-01T00:00:00Z',
      run_origin_kind: 'declared',
      catalogue_fingerprint: DIGEST,
      catalogue_epoch: 9,
      plan: {
        schema_version: 2,
        plan_digest: DIGEST,
        catalogue_digest: DIGEST,
        reviewer: 'Reviewer',
        reviewed_at: '2026-09-01T00:00:00Z',
        consumed_approval: {
          metric_id: METRIC_ID,
          canonical_unit_id: UNIT_ID,
          absent_unit: 'withhold',
          source_unit_ids: [UNIT_ID],
          rationale: 'Approved for the pilot.',
          conversions: [],
        },
      },
      spec: expectedSpec as ResponsePreview['snapshot']['spec'],
      metric: { id: METRIC_ID, code: 'titer' },
      units: [
        {
          id: UNIT_ID,
          symbol: 'g/L',
          base_unit_id: null,
          factor_numerator: 1,
          factor_denominator: 1,
          offset_numerator: 0,
          offset_denominator: 1,
        },
      ],
      acquisition: {
        id: ACQUISITION_ID,
        run_id: RUN_ID,
        source_kind: 'timeseries',
        identity_status: 'recorded',
        native_origin: { schema_version: 1, kind: 'absolute_utc' },
        instrument_label: 'Probe',
        channel_label: 'A',
        technical_replicate_label: null,
      },
      acquisition_reason: null,
      eligible_acquisition_count: 1,
      output_unit_reason: null,
      window: {
        kind: 'phase',
        instance_id: ACQUISITION_ID,
        start_hours: 2,
        end_hours: 48,
        event_hours: null,
        reason: null,
        evidence: {},
      },
      selected_count: 41,
      resolver_exclusions: {},
      result: {
        run_id: RUN_ID,
        method: 'max:v1',
        outcome,
        accounting: {
          quality_excluded: 3,
          missing_value: 1,
          untimed: 0,
          outside_window: 7,
          non_finite: 0,
          included: 41,
        },
        value,
        reason,
        origin_ids: [],
        tie_count: null,
        time_hours: 12,
        event_time_hours: null,
        distance_hours: null,
        evaluator_version: 1,
        implementation_digest: DIGEST,
      },
      runtime_python: '3.13.1',
      runtime_implementation: 'CPython',
      resolver_implementation_digest: DIGEST,
    },
    sources: [
      {
        data_source_id: SOURCE_ID,
        uploaded_file_id: FILE_ID,
        role: 'original_upload',
        sha256: CHECKSUM,
        byte_length: 20480,
      },
    ],
  };
}

const onDenied = vi.fn();
const onReload = vi.fn();

function Harness({
  drafts: initial,
  units = [unit],
}: {
  drafts: ResponseDraft[];
  units?: DesignCatalogUnit[];
}) {
  const [drafts, setDrafts] = useState(initial);
  return (
    <ResponseEditor
      experimentId={EXPERIMENT_ID}
      drafts={drafts}
      metrics={[metric]}
      units={units}
      disabled={false}
      onChange={setDrafts}
      onDenied={onDenied}
      onReload={onReload}
    />
  );
}

async function openWithRun(drafts = [draft('one', 'Peak titer')], units = [unit]) {
  const user = userEvent.setup();
  await renderWithProviders(<Harness drafts={drafts} units={units} />);
  const select = await screen.findByLabelText('Run');
  await waitFor(() =>
    expect(screen.getAllByRole('option', { name: /Fermenter A/ })).toHaveLength(drafts.length)
  );
  await user.selectOptions(select, RUN_ID);
  return user;
}

function refuse(status: number, detail: Record<string, unknown>) {
  vi.mocked(responsePreviewAPI.preview).mockRejectedValue(
    new APIError(status, 'Refused', { detail })
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(responseInputAPI.runs).mockResolvedValue({
    study,
    runs: [run],
    total: 1,
    limit: 50,
    offset: 0,
    selection_mode: 'page',
  });
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [
      {
        id: METRIC_ID,
        code: 'titer',
        display_name: 'Titer',
        measurement_category: null,
        default_unit_id: UNIT_ID,
        method: null,
        basis: null,
        wavelength: null,
        assay_type: null,
        is_timeseries: true,
        is_active: true,
        is_reviewed: true,
        updated_at: '2026-09-01T00:00:00Z',
      },
    ],
    catalogue_epoch: '9',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('Response preview request', () => {
  it('sends the draft specification and the one chosen run', async () => {
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(previewOf('value', 1.234, null));
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    await screen.findByRole('region', { name: 'Preview result' });
    expect(responsePreviewAPI.preview).toHaveBeenCalledWith(
      EXPERIMENT_ID,
      { run_id: RUN_ID, spec: expectedSpec },
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );
  });

  it('refuses to send a draft the closed grammar rejects', async () => {
    const incomplete = draft('one', 'Peak titer');
    incomplete.spec.outputChoice = '';
    const user = await openWithRun([incomplete]);
    expect(screen.getByRole('button', { name: 'Preview on this run' })).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('Choose an output unit.');
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    expect(responsePreviewAPI.preview).not.toHaveBeenCalled();
  });
});

describe('Response preview in flight', () => {
  it('counts elapsed time to the deadline, holds the editor to one preview and cancels the request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let signal: AbortSignal | undefined;
    vi.mocked(responsePreviewAPI.preview).mockImplementation(
      (_id, _body, config) =>
        new Promise((_resolve, reject) => {
          signal = config?.signal ?? undefined;
          signal?.addEventListener('abort', () =>
            reject(new DOMException('Request aborted', 'AbortError'))
          );
        })
    );
    await renderWithProviders(
      <Harness drafts={[draft('one', 'Peak titer'), draft('two', 'Final pH')]} />
    );
    await waitFor(() =>
      expect(screen.getAllByRole('option', { name: /Fermenter A/ })).toHaveLength(2)
    );
    for (const select of screen.getAllByLabelText('Run')) await user.selectOptions(select, RUN_ID);
    expect(screen.getAllByRole('button', { name: 'Preview on this run' })[1]).toBeEnabled();
    await user.click(screen.getAllByRole('button', { name: 'Preview on this run' })[0]);

    const seconds = () =>
      Number(/([\d.]+) s/.exec(screen.getByText(/Preparing preview/).textContent ?? '')?.[1]);
    expect(seconds()).toBeLessThan(1);
    expect(screen.getAllByRole('button', { name: 'Preview on this run' })[1]).toBeDisabled();
    expect(screen.getByText('Another response is being previewed.')).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_000);
    });
    expect(seconds()).toBeGreaterThanOrEqual(3);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(seconds()).toBe(PREVIEW_TOTAL_SECONDS);

    await user.click(screen.getByRole('button', { name: 'Cancel preview' }));
    expect(signal?.aborted).toBe(true);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The preview was canceled. Nothing was computed.'
    );
    expect(screen.queryByText(/Preparing preview/)).toBeNull();
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Preview on this run' })[1]).toBeEnabled()
    );
  });
});

describe('Response preview result', () => {
  it('marks the value as unsaved and shows the accounting, window, acquisition and sources', async () => {
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(previewOf('value', 1.234, null));
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    const panel = await screen.findByRole('region', { name: 'Preview result' });
    expect(panel).toHaveTextContent('Preview, not saved');
    expect(panel).toHaveTextContent('1.234 g/L');
    expect(panel).toHaveTextContent('Included41');
    expect(panel).toHaveTextContent('Excluded — outside the window7');
    expect(panel).toHaveTextContent('Observations selected41');
    expect(panel).toHaveTextContent('Phase, 2 h to 48 h');
    expect(panel).toHaveTextContent('Acquisition usedProbe · A');
    expect(panel).toHaveTextContent('Original upload · 20,480 bytes');
  });

  it('shows neutral labels for a new resolved window and evidence role', async () => {
    const preview = previewOf('value', 1.234, null);
    preview.snapshot.window.kind = 'cycle' as ResponsePreview['snapshot']['window']['kind'];
    preview.sources[0].role = 'external_source' as ResponsePreview['sources'][number]['role'];
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(preview);
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    const panel = await screen.findByRole('region', { name: 'Preview result' });
    expect(panel).toHaveTextContent('Unknown window');
    expect(panel).toHaveTextContent('Unknown source role · 20,480 bytes');
    expect(panel).toHaveTextContent('1.234 g/L');
  });

  it('names a resolver exclusion reason in words', async () => {
    const preview = previewOf('value', 1.234, null);
    preview.snapshot.resolver_exclusions = { acquisition_not_selected: 2 };
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(preview);
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    const panel = await screen.findByRole('region', { name: 'Preview result' });
    expect(panel).toHaveTextContent('Acquisition not selected2');
  });

  it('names the time interval a windowed evaluation used, not every observation', async () => {
    const preview = previewOf('value', 1.234, null);
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue({
      ...preview,
      snapshot: {
        ...preview.snapshot,
        window: {
          kind: 'interval',
          instance_id: null,
          start_hours: 8,
          end_hours: 48,
          event_hours: null,
          reason: null,
          evidence: {},
        },
      },
    });
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    const panel = await screen.findByRole('region', { name: 'Preview result' });
    expect(panel).toHaveTextContent('Time interval, 8 h to 48 h');
    expect(panel).not.toHaveTextContent('Every observation in the run');
  });

  it.each([
    ['missing', 'No value', 'no observation passed the selection', 'no_eligible_observations'],
    [
      'ambiguous',
      'Ambiguous',
      'more than one acquisition matched this definition',
      'acquisition_ambiguous',
    ],
    [
      'incompatible',
      'Incompatible',
      'the observations cannot convert to the requested output unit',
      'output_unit_incompatible',
    ],
  ] as Array<[Outcome, string, string, ReasonCode]>)(
    'reports a %s outcome with its recorded reason and no value',
    async (outcome, label, detail, reason) => {
      vi.mocked(responsePreviewAPI.preview).mockResolvedValue(previewOf(outcome, null, reason));
      const user = await openWithRun();
      await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
      const panel = await screen.findByRole('region', { name: 'Preview result' });
      expect(panel).toHaveTextContent(label);
      expect(panel).toHaveTextContent(detail);
      expect(panel).not.toHaveTextContent('g/L');
    }
  );
});

describe('Response preview refusals', () => {
  it.each([
    [504, 'preview_deadline_exceeded', 'did not finish inside its 10 seconds'],
    [503, 'preview_runtime_unavailable', 'The preview runtime did not answer.'],
    [503, 'preview_busy', 'The preview runtime is busy.'],
    [413, 'preview_input_limit', 'more eligible observations than a preview reads'],
    [413, 'preview_payload_too_large', 'larger than a preview returns'],
    [413, 'preview_request_too_large', 'larger than the 64 KiB a preview accepts'],
    [422, 'preview_validation_failed', 'The server refused this draft definition.'],
    [422, 'dimensionless_unsupported', 'No approved plan covers a dimensionless value.'],
    [500, 'preview_internal_error', 'The preview returned no result.'],
  ])('names the %s refusal %s in words', async (status, code, text) => {
    refuse(status, { code });
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(screen.queryByRole('region', { name: 'Preview result' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Reload responses' })).toBeNull();
  });

  it.each([
    ['preview_plan_changed', 'The approved plan changed while the preview ran.'],
    [
      'pilot_plan_stale',
      'Ask an operator to register and activate a plan for the current catalog.',
    ],
    ['preview_context_changed', 'The run or experiment changed while the preview ran.'],
    [
      'preview_catalogue_changed',
      'The metric catalog changed after the plan was approved. Review the catalog, then preview again.',
    ],
    ['metric_not_approved', 'This metric is not covered by the approved plan'],
    [
      'output_conversion_not_approved',
      'This output unit or rate input basis is not covered by the approved plan',
    ],
  ])('invites a reload after the %s conflict', async (code, text) => {
    refuse(409, { code });
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    await user.click(screen.getByRole('button', { name: 'Reload responses' }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['workspace', 2, 'This workspace has reached its limit of 2 interactive preparations'],
    ['principal', 6, 'You have reached your limit of 6 interactive preparations'],
  ])('shows the %s admission limit a 429 names', async (scope, limit, text) => {
    refuse(429, { code: 'preparation_concurrency_exceeded', scope, limit });
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
  });

  it.each([403, 404])('unmounts the draft through the denied path on %s', async (status) => {
    refuse(status, { code: 'preview_authority_revoked' });
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    await waitFor(() => expect(onDenied).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Preview result' })).toBeNull();
  });
});

describe('Response preview discarding', () => {
  it('drops the result once the draft specification changes', async () => {
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(previewOf('value', 1.234, null));
    const user = await openWithRun();
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    await screen.findByRole('region', { name: 'Preview result' });
    await user.click(screen.getByRole('checkbox', { name: 'Include suspect observations' }));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Preview result' })).toBeNull()
    );
  });
});

describe('Rate preview', () => {
  it('previews the approved tuple and renders actual units and included bounds separately from the window', async () => {
    const rateUnit = { ...unit, id: SOURCE_ID, symbol: 'g/L/h', name: 'grams per litre per hour' };
    const approval = {
      fit: 'linear' as const,
      input_basis: { unit_id: UNIT_ID, dimensionless: false },
      output_unit_id: rateUnit.id,
      rationale: 'Reviewed linear titer rate.',
    };
    const rate = {
      approval,
      relation: { output_unit_id: rateUnit.id, numerator_unit_id: UNIT_ID },
    };
    const metadata = await responseInputAPI.metrics([METRIC_ID]);
    vi.mocked(responseInputAPI.metrics).mockResolvedValue({
      ...metadata,
      metrics: metadata.metrics.map((row) => ({ ...row, rate_choices: [rate] })),
    });
    const response = previewOf('value', 2 / 7, null);
    response.snapshot.spec = {
      ...response.snapshot.spec,
      calculation: {
        method: 'rate:v1',
        parameters: { fit: 'linear', input_basis: approval.input_basis },
      },
      output: { unit_id: rateUnit.id, dimensionless: false },
      selection: {
        ...response.snapshot.spec.selection,
        window: { kind: 'interval', start_hours: -1, end_hours: 4 },
      },
    };
    response.snapshot.rate = rate;
    response.snapshot.plan.consumed_approval.rate_approvals = [approval];
    response.snapshot.result = {
      ...response.snapshot.result,
      method: 'rate:v1',
      accounting: { ...response.snapshot.result.accounting, included: 3, nonpositive: 0 },
      fit: {
        n: 3,
        r_squared: 4 / 7,
        r_squared_reason: null,
        actual_start_hours: 0,
        actual_end_hours: 3,
      },
    };
    response.snapshot.units.push({
      ...response.snapshot.units[0],
      id: rateUnit.id,
      symbol: rateUnit.symbol,
    });
    response.snapshot.window = {
      ...response.snapshot.window,
      kind: 'interval',
      start_hours: -1,
      end_hours: 4,
    };
    vi.mocked(responsePreviewAPI.preview).mockResolvedValue(response);
    const row = draft('rate', 'Titer rate');
    row.spec = {
      ...row.spec,
      method: 'rate:v1',
      inputBasisChoice: UNIT_ID,
      outputChoice: rateUnit.id,
      windowKind: 'interval',
      startHours: '-1',
      endHours: '4',
    };
    const user = await openWithRun([row], [unit, rateUnit]);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Preview on this run' })).toBeEnabled()
    );
    await user.click(screen.getByRole('button', { name: 'Preview on this run' }));
    await screen.findByRole('region', { name: 'Preview result' });
    expect(screen.getByText('0 h to 3 h (native time)')).toBeVisible();
    expect(screen.getByText('Time interval, -1 h to 4 h')).toBeVisible();
    expect(screen.getByText('0.5714285714285714')).toBeVisible();
    expect(responsePreviewAPI.preview).toHaveBeenCalledWith(
      EXPERIMENT_ID,
      { run_id: RUN_ID, spec: response.snapshot.spec },
      expect.anything()
    );
  });
});
