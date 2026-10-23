import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent, { type UserEvent } from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { CurationPanel } from '../components/curation-panel';
import { MappingReviewPanel } from '../components/mapping-review-panel';
import { renderWithProviders as render } from './test-utils';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

vi.mock('@/lib/api/endpoints/curation', () => ({
  curationAPI: {
    listRunActions: vi.fn(),
    listRunCurationMetrics: vi.fn(),
    listMetricMeasurements: vi.fn(),
    markInvalid: vi.fn(),
    markSuspect: vi.fn(),
    restoreQuality: vi.fn(),
    addDeviationNote: vi.fn(),
    editValue: vi.fn(),
    reverseAction: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>);

vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: {
    listForRun: vi.fn(),
    confirm: vi.fn(),
    update: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>);

vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);

import { curationAPI } from '@/lib/api/endpoints/curation';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

function metric(code: string, displayName: string) {
  return {
    id: `id-${code}`,
    code,
    display_name: displayName,
    measurement_category: null,
    default_unit_id: null,
    is_timeseries: true,
    is_active: true,
    is_reviewed: true,
    updated_at: '2026-08-01T00:00:00Z',
  };
}

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const measurementId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const lateMeasurementId = 'cccccccc-cccc-cccc-cccc-ccccccccccc2';
const odTypeId = '99999999-9999-9999-9999-999999999991';

function normalized(
  id: string,
  curatedId: string | null,
  typeId: string,
  name: string,
  hours: number,
  value: number
) {
  return {
    id,
    measurement_id: curatedId,
    measurement_type_id: typeId,
    variable_display_name: name,
    unit: 'AU',
    time_hours: hours,
    value_numeric: value,
    curated_value_numeric: curatedId === null ? null : value,
    curated_quality: curatedId === null ? null : ('good' as const),
  };
}

const runMeasurements = [
  normalized(
    '77777777-7777-7777-7777-777777777771',
    measurementId,
    odTypeId,
    'OD 600 (AU)',
    1,
    0.5
  ),
  normalized(
    '77777777-7777-7777-7777-777777777772',
    lateMeasurementId,
    odTypeId,
    'OD 600 (AU)',
    5,
    2
  ),
  normalized('77777777-7777-7777-7777-777777777773', null, odTypeId, 'OD 600 (AU)', 3, 9),
  normalized(
    '77777777-7777-7777-7777-777777777774',
    'cccccccc-cccc-cccc-cccc-ccccccccccc3',
    '99999999-9999-9999-9999-999999999992',
    'pH',
    1,
    7
  ),
];

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

const mapping = {
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  data_source_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
  run_id: runId,
  original_column: 'OD 600 (AU)',
  current_metric: {
    id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
    code: 'od_600',
    display_name: 'OD 600',
    version: 1,
    is_reviewed: true,
  },
  unit: {
    id: '11111111-1111-1111-1111-111111111111',
    symbol: 'AU',
    name: 'absorbance unit',
    unit_type: 'signal',
  },
  unit_resolution: 'resolved',
  unit_symbol_raw: 'AU',
  resolution_method: 'auto_created',
  confidence: 0,
  candidates: [],
  is_confirmed: false,
  data_source: {
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    run_id: runId,
    source_type: 'csv_upload',
  },
  source_data_context: {
    raw_count: 2,
    unit_raw_values: ['AU'],
    sample_values: [],
  },
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
};

const curationAction = {
  id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  action_type: 'mark_suspect',
  status: 'applied',
  actor: 'curator',
  reason: 'Review point',
  note: null,
  affected_count: 1,
  affected_measurement_ids: [measurementId],
  selection_query: null,
  before_state: { measurements: [] },
  after_state: { measurements: [] },
  audit_target_metadata: { run_ids: [runId] },
  reversed_action_id: null,
  reversed_by_action_id: null,
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
  run_data_revisions: [{ run_id: runId, data_revision: '7' }],
};

async function choose(user: UserEvent, label: string, option: string) {
  await user.click(screen.getByRole('combobox', { name: label }));
  await user.click(await screen.findByRole('option', { name: option }));
}

async function selectEarlyOd(user: UserEvent) {
  await choose(user, 'Metric', 'OD 600 (AU)');
  await user.type(screen.getByLabelText('To (h)'), '2');
  expect(screen.getByText('1 measurement selected')).toBeInTheDocument();
}

const earlyOdQuery = { measurement_type_id: odTypeId, start_hours: null, end_hours: 2 };

describe('CurationPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: runId,
      total: 0,
      limit: 50,
      offset: 0,
      actions: [],
    } as never);
    vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({
      metrics: [
        { id: odTypeId, label: 'OD 600 (AU)', count: 2 },
        { id: '99999999-9999-9999-9999-999999999992', label: 'pH', count: 1 },
      ],
    });
    vi.mocked(curationAPI.listMetricMeasurements).mockImplementation(
      async (_runId, { measurementTypeId, startHours, endHours }) =>
        ({
          measurements: runMeasurements.filter(
            (row) =>
              row.measurement_type_id === measurementTypeId &&
              (startHours === null || row.time_hours >= startHours) &&
              (endHours === null || row.time_hours <= endHours)
          ),
        }) as never
    );
    vi.mocked(curationAPI.markInvalid).mockResolvedValue({
      ...curationAction,
      action_type: 'mark_invalid',
    } as never);
    vi.mocked(curationAPI.markSuspect).mockResolvedValue(curationAction as never);
    vi.mocked(curationAPI.restoreQuality).mockResolvedValue({
      ...curationAction,
      action_type: 'restore_quality',
    } as never);
    vi.mocked(curationAPI.addDeviationNote).mockResolvedValue({
      ...curationAction,
      action_type: 'add_deviation_note',
      note: 'Fed-batch deviation observed',
    } as never);
    vi.mocked(curationAPI.editValue).mockResolvedValue({
      ...curationAction,
      action_type: 'edit_value',
    } as never);
    vi.mocked(curationAPI.reverseAction).mockResolvedValue({
      ...curationAction,
      action_type: 'reverse_action',
      status: 'reversed',
    } as never);
  });

  it('applies a quality action to the chosen metric and time range and refreshes run data', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await selectEarlyOd(user);
    await user.type(screen.getByLabelText('Reason'), 'Review point');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.markSuspect).toHaveBeenCalledWith({
      measurement_ids: [measurementId],
      reason: 'Review point',
      selection_query: earlyOdQuery,
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it.each([
    ['Mark invalid', curationAPI.markInvalid],
    ['Restore quality', curationAPI.restoreQuality],
  ])('routes %s quality actions to the matching endpoint', async (actionLabel, apiMethod) => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Action', actionLabel);
    await choose(user, 'Metric', 'OD 600 (AU)');
    await user.type(screen.getByLabelText('Reason'), 'Review point');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(apiMethod).toHaveBeenCalledWith({
      measurement_ids: [measurementId, lateMeasurementId],
      reason: 'Review point',
      selection_query: { measurement_type_id: odTypeId, start_hours: null, end_hours: null },
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('routes deviation notes with note text and optional reason', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Action', 'Deviation note');
    await selectEarlyOd(user);
    await user.type(screen.getByLabelText('Note'), 'Fed-batch deviation observed');
    await user.type(screen.getByLabelText('Reason'), 'Deviation review');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.addDeviationNote).toHaveBeenCalledWith({
      measurement_ids: [measurementId],
      note: 'Fed-batch deviation observed',
      reason: 'Deviation review',
      selection_query: earlyOdQuery,
    });
    await waitFor(() => expect(screen.getByText('Curation action applied.')).toBeInTheDocument());
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('keeps value edits of a picked measurement behind an explicit confirmation dialog', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Metric', 'OD 600 (AU)');
    await user.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm value edit' });
    expect(dialog).toBeInTheDocument();

    await choose(user, 'Measurement', '5.0 h · 2 AU · good');
    await user.type(within(dialog).getByLabelText('Numeric value'), '42.5');
    await user.type(within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).toHaveBeenCalledWith(lateMeasurementId, {
      reason: 'Calibration correction',
      value_numeric: 42.5,
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('rejects empty numeric value edits before calling the API', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await selectEarlyOd(user);
    await user.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm value edit' });

    await choose(user, 'Measurement', '1.0 h · 0.5 AU · good');
    await user.type(within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).not.toHaveBeenCalled();
    expect(
      screen.getByText('Measurement, numeric value, and reason are required.')
    ).toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });
});

describe('MappingReviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [mapping],
      total: 1,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(metricMappingsAPI.confirm).mockResolvedValue({
      ...mapping,
      is_confirmed: true,
    } as never);
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metric('od_600', 'OD 600'), metric('glucose', 'Glucose')],
      total: 2,
    } as never);
  });

  it('loads mappings and confirms an unconfirmed mapping', async () => {
    const user = userEvent.setup();
    render(<MappingReviewPanel runId={runId} />);

    await waitFor(() => expect(screen.getByText('OD 600 (AU)')).toBeInTheDocument());
    expect(screen.getByText('Auto created')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(metricMappingsAPI.confirm).toHaveBeenCalledWith(mapping.id);
    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Reprocess the source to update existing data and plots.');
    expect(metricMappingsAPI.listForRun).toHaveBeenCalledTimes(1);
  });

  it('assigns a metric to an unresolved column, which used to be a dead end', async () => {
    const user = userEvent.setup();
    const unresolved = { ...mapping, current_metric: null, unit: null };
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [unresolved],
      total: 1,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(metricMappingsAPI.update).mockResolvedValue({
      ...unresolved,
      current_metric: mapping.current_metric,
      resolution_method: 'manual',
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    await waitFor(() => expect(screen.getByText('Needs mapping')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Metric for OD 600 (AU)' }));
    await user.click(await screen.findByRole('option', { name: /^Glucose/ }));

    expect(metricMappingsAPI.update).toHaveBeenCalledWith(unresolved.id, {
      measurement_type_code: 'glucose',
    });
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Confirm it, then reprocess the source');
  });

  it('says the catalogue is empty when the server has no metric to offer', async () => {
    const user = userEvent.setup();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 } as never);

    render(<MappingReviewPanel runId={runId} />);

    await user.click(await screen.findByRole('button', { name: 'Metric for OD 600 (AU)' }));
    expect(await screen.findByText('No metrics in the catalogue.')).toBeInTheDocument();
  });

  it('pages a run with 101 mappings and confirms the one on page 2', async () => {
    const user = userEvent.setup();
    const rows = Array.from({ length: 101 }, (_, index) => ({
      ...mapping,
      id: `bbbbbbbb-bbbb-bbbb-bbbb-${String(index + 1).padStart(12, '0')}`,
      original_column: `Column ${index + 1}`,
    }));
    vi.mocked(metricMappingsAPI.listForRun).mockImplementation(async (_runId, params) => {
      const offset = params?.offset ?? 0;
      const limit = params?.limit ?? 100;
      return {
        mappings: rows.slice(offset, offset + limit),
        total: rows.length,
        limit,
        offset,
        has_more: offset + limit < rows.length,
      } as never;
    });
    vi.mocked(metricMappingsAPI.confirm).mockResolvedValue({
      ...rows[100],
      is_confirmed: true,
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Next/ }));
    expect(await screen.findByText('Column 101')).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(metricMappingsAPI.confirm).toHaveBeenCalledWith(rows[100].id);
    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
  });

  it('keeps the page last asked for when an earlier page answers late', async () => {
    const user = userEvent.setup();
    const rows = Array.from({ length: 101 }, (_, index) => ({
      ...mapping,
      id: `bbbbbbbb-bbbb-bbbb-bbbb-${String(index + 1).padStart(12, '0')}`,
      original_column: `Column ${index + 1}`,
    }));
    const page = (offset: number) =>
      ({
        mappings: rows.slice(offset, offset + 100),
        total: 101,
        limit: 100,
        offset,
        has_more: offset === 0,
      }) as never;
    let answerPageTwo: (value: never) => void = () => undefined;
    vi.mocked(metricMappingsAPI.listForRun).mockImplementation((_runId, params) =>
      params?.offset === 100
        ? new Promise((resolve) => {
            answerPageTwo = resolve;
          })
        : Promise.resolve(page(0))
    );

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Next/ }));
    await user.click(screen.getByRole('button', { name: /Previous/ }));
    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await act(async () => answerPageTwo(page(100)));

    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(screen.getByText('Column 1')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
  });

  it('shows persisted unit resolution and original symbols without guessing dimensionlessness', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [
        {
          ...mapping,
          id: 'unitless',
          original_column: 'pH',
          unit: null,
          unit_resolution: 'absent',
          unit_symbol_raw: null,
          source_data_context: { ...mapping.source_data_context, unit_raw_values: [] },
        },
        {
          ...mapping,
          id: 'celsius',
          original_column: 'Temp',
          unit: { ...mapping.unit, symbol: 'C' },
          unit_symbol_raw: 'C',
        },
        {
          ...mapping,
          id: 'unknown',
          original_column: 'Glucose (mystery)',
          unit: null,
          unit_resolution: 'explicit_unresolved',
          unit_symbol_raw: 'mystery',
        },
        {
          ...mapping,
          id: 'default',
          original_column: 'OD 600',
          unit_resolution: 'absent_default',
          unit_symbol_raw: null,
        },
      ],
      total: 2,
      limit: 200,
      offset: 0,
      has_more: false,
    } as never);

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText('No unit assigned')).toBeInTheDocument();
    expect(screen.getByText('Resolved')).toBeInTheDocument();
    expect(screen.getByText('Unknown unit')).toBeInTheDocument();
    expect(screen.getByText('Metric default')).toBeInTheDocument();
    expect(screen.getByText('File: mystery')).toBeInTheDocument();
    expect(screen.getByText('File: C')).toBeInTheDocument();
    expect(screen.getByText('°C')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Dimensionless/)).not.toBeInTheDocument();
  });
});
