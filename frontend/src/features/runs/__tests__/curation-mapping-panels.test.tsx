import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { CurationPanel } from '../components/curation-panel';
import { MappingReviewPanel } from '../components/mapping-review-panel';

vi.mock('@/lib/api/endpoints/curation', () => ({
  curationAPI: {
    listRunActions: vi.fn(),
    markInvalid: vi.fn(),
    markSuspect: vi.fn(),
    restoreQuality: vi.fn(),
    addDeviationNote: vi.fn(),
    editValue: vi.fn(),
    reverseAction: vi.fn(),
  },
}));

vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: {
    listForRun: vi.fn(),
    confirm: vi.fn(),
    update: vi.fn(),
  },
}));

vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: vi.fn() } }));

import { curationAPI } from '@/lib/api/endpoints/curation';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';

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

async function selectCurationAction(action: string) {
  await userEvent.click(screen.getByRole('combobox'));
  await userEvent.click(screen.getByRole('option', { name: action }));
}

describe('CurationPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: runId,
      total: 0,
      actions: [],
      has_more: false,
    } as never);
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

  it('applies a quality action and refreshes run data', async () => {
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await userEvent.type(screen.getByPlaceholderText('UUIDs separated by commas'), measurementId);
    await userEvent.type(screen.getByLabelText('Reason'), 'Review point');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.markSuspect).toHaveBeenCalledWith({
      measurement_ids: [measurementId],
      reason: 'Review point',
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it.each([
    ['Mark invalid', curationAPI.markInvalid],
    ['Restore quality', curationAPI.restoreQuality],
  ])('routes %s quality actions to the matching endpoint', async (actionLabel, apiMethod) => {
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await selectCurationAction(actionLabel);
    await userEvent.type(screen.getByPlaceholderText('UUIDs separated by commas'), measurementId);
    await userEvent.type(screen.getByLabelText('Reason'), 'Review point');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(apiMethod).toHaveBeenCalledWith({
      measurement_ids: [measurementId],
      reason: 'Review point',
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('routes deviation notes with note text and optional reason', async () => {
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await selectCurationAction('Deviation note');
    await userEvent.type(screen.getByPlaceholderText('UUIDs separated by commas'), measurementId);
    await userEvent.type(screen.getByLabelText('Note'), 'Fed-batch deviation observed');
    await userEvent.type(screen.getByLabelText('Reason'), 'Deviation review');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.addDeviationNote).toHaveBeenCalledWith({
      measurement_ids: [measurementId],
      note: 'Fed-batch deviation observed',
      reason: 'Deviation review',
    });
    await waitFor(() => expect(screen.getByText('Curation action applied.')).toBeInTheDocument());
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('reverses an applied curation action from history', async () => {
    const onRunDataChanged = vi.fn();
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: runId,
      total: 1,
      actions: [curationAction],
      has_more: false,
    } as never);

    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() => expect(screen.getByText('mark suspect')).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Reverse mark suspect' }));
    const dialog = screen.getByRole('dialog', { name: 'Reverse Curation Action' });
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Entered on wrong row');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));

    expect(curationAPI.reverseAction).toHaveBeenCalledWith(curationAction.id, {
      reason: 'Entered on wrong row',
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('keeps value edits behind an explicit confirmation dialog', async () => {
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await userEvent.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm Value Edit' });
    expect(dialog).toBeInTheDocument();

    await userEvent.type(within(dialog).getByLabelText('Measurement ID'), measurementId);
    await userEvent.type(within(dialog).getByLabelText('Numeric value'), '42.5');
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).toHaveBeenCalledWith(measurementId, {
      reason: 'Calibration correction',
      value_numeric: 42.5,
    });
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('rejects empty numeric value edits before calling the API', async () => {
    const onRunDataChanged = vi.fn();
    render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await userEvent.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm Value Edit' });

    await userEvent.type(within(dialog).getByLabelText('Measurement ID'), measurementId);
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).not.toHaveBeenCalled();
    expect(
      screen.getByText('Measurement ID, numeric value, and reason are required.')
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
    render(<MappingReviewPanel runId={runId} />);

    await waitFor(() => expect(screen.getByText('OD 600 (AU)')).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(metricMappingsAPI.confirm).toHaveBeenCalledWith(mapping.id);
    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Reprocess the source to update existing data and plots.');
    expect(metricMappingsAPI.listForRun).toHaveBeenCalledTimes(1);
  });

  it('assigns a metric to an unresolved column, which used to be a dead end', async () => {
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
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric for OD 600 (AU)' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Glucose' }));

    expect(metricMappingsAPI.update).toHaveBeenCalledWith(unresolved.id, {
      measurement_type_code: 'glucose',
    });
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Confirm it, then reprocess the source');
  });

  it('says the catalog is empty rather than offering an empty picker', async () => {
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 } as never);

    render(<MappingReviewPanel runId={runId} />);

    expect(await screen.findByText(/The metric catalog is empty/)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Metric for OD 600 (AU)' })).toBeDisabled();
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
