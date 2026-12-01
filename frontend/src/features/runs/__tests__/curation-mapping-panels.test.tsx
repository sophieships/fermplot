import { screen, waitFor, within } from '@testing-library/react';
import userEvent, { type UserEvent } from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { CurationPanel } from '../components/curation-panel';
import { renderWithProviders as render } from './test-utils';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

vi.mock(
  '@/lib/api/endpoints/curation',
  () =>
    ({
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
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { curationAPI } from '@/lib/api/endpoints/curation';

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const sourceId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const odTypeId = '99999999-9999-9999-9999-999999999991';
const earlyPoint = { data_source_id: sourceId, column_name: 'OD 600 (AU)', row_index: 0 };
const latePoint = { data_source_id: sourceId, column_name: 'OD 600 (AU)', row_index: 4 };

function stored(
  point: { data_source_id: string; column_name: string; row_index: number },
  typeId: string,
  hours: number,
  value: number
) {
  return {
    ...point,
    measurement_type_id: typeId,
    unit: 'AU',
    time_hours: hours,
    value_numeric: value,
    curated_value_numeric: value,
    curated_quality: 'good' as const,
  };
}

const runMeasurements = [
  stored(earlyPoint, odTypeId, 1, 0.5),
  stored(latePoint, odTypeId, 5, 2),
  stored(
    { data_source_id: sourceId, column_name: 'pH', row_index: 0 },
    '99999999-9999-9999-9999-999999999992',
    1,
    7
  ),
];

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

const curationAction = {
  id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  action_type: 'mark_suspect',
  status: 'applied',
  replay_outcomes: [],
  actor: 'curator',
  reason: 'Review point',
  note: null,
  affected_count: 1,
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

async function pasteInto(user: UserEvent, field: HTMLElement, text: string) {
  await user.click(field);
  await user.paste(text);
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
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await selectEarlyOd(user);
    await pasteInto(user, screen.getByLabelText('Reason'), 'Review point');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.markSuspect).toHaveBeenCalledWith(
      { points: [earlyPoint], reason: 'Review point', selection_query: earlyOdQuery },
      expect.any(String)
    );
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('retries a quality action whose answer was lost with the same key', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    vi.mocked(curationAPI.markSuspect).mockRejectedValueOnce(new APIError(502, 'Bad Gateway'));
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await selectEarlyOd(user);
    await pasteInto(user, screen.getByLabelText('Reason'), 'Review point');
    await user.click(screen.getByRole('button', { name: 'Apply' }));
    expect(await screen.findByText(/The result could not be confirmed\./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
    const keys = vi.mocked(curationAPI.markSuspect).mock.calls.map(([, key]) => key);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it.each([
    ['Mark invalid', curationAPI.markInvalid],
    ['Restore quality', curationAPI.restoreQuality],
  ])('routes %s quality actions to the matching endpoint', async (actionLabel, apiMethod) => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Action', actionLabel);
    await choose(user, 'Metric', 'OD 600 (AU)');
    await pasteInto(user, screen.getByLabelText('Reason'), 'Review point');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(apiMethod).toHaveBeenCalledWith(
      {
        points: [earlyPoint, latePoint],
        reason: 'Review point',
        selection_query: { measurement_type_id: odTypeId, start_hours: null, end_hours: null },
      },
      expect.any(String)
    );
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('routes deviation notes with note text and optional reason', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Action', 'Deviation note');
    await selectEarlyOd(user);
    await pasteInto(user, screen.getByLabelText('Note'), 'Fed-batch deviation observed');
    await pasteInto(user, screen.getByLabelText('Reason'), 'Deviation review');
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.addDeviationNote).toHaveBeenCalledWith(
      {
        points: [earlyPoint],
        note: 'Fed-batch deviation observed',
        reason: 'Deviation review',
        selection_query: earlyOdQuery,
      },
      expect.any(String)
    );
    await waitFor(() => expect(screen.getByText('Curation action applied.')).toBeInTheDocument());
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('keeps value edits of a picked measurement behind an explicit confirmation dialog', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Metric', 'OD 600 (AU)');
    await user.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm value edit' });
    expect(dialog).toBeInTheDocument();

    await choose(user, 'Measurement', '5.0 h · 2 AU · good');
    await user.type(within(dialog).getByLabelText('Numeric value'), '42.5');
    await pasteInto(user, within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).toHaveBeenCalledWith(
      {
        point: latePoint,
        measurement_type_id: odTypeId,
        unit: 'AU',
        reason: 'Calibration correction',
        value_numeric: 42.5,
      },
      expect.any(String)
    );
    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
  });

  it('says why an edit of a remapped measurement was refused and reads the measurements again', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    const message =
      'The metric or unit of this measurement changed after it was loaded. Review the measurement again before editing its value.';
    vi.mocked(curationAPI.editValue).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'point_channel_changed',
          message,
          measurement_type_id: '99999999-9999-9999-9999-999999999992',
          unit: null,
        },
      })
    );
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await choose(user, 'Metric', 'OD 600 (AU)');
    await user.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm value edit' });
    await choose(user, 'Measurement', '5.0 h · 2 AU · good');
    await user.type(within(dialog).getByLabelText('Numeric value'), '42.5');
    await pasteInto(user, within(dialog).getByLabelText('Reason'), 'Calibration correction');
    const readsBefore = vi.mocked(curationAPI.listMetricMeasurements).mock.calls.length;
    await user.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(await screen.findByText(message)).toBeInTheDocument();
    await waitFor(() =>
      expect(vi.mocked(curationAPI.listMetricMeasurements).mock.calls.length).toBeGreaterThan(
        readsBefore
      )
    );
    expect(within(dialog).getByLabelText('Numeric value')).toHaveValue(null);
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('rejects empty numeric value edits before calling the API', async () => {
    const user = userEvent.setup();
    const onRunDataChanged = vi.fn();
    await render(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await selectEarlyOd(user);
    await user.click(screen.getByRole('button', { name: 'Edit value' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm value edit' });

    await choose(user, 'Measurement', '1.0 h · 0.5 AU · good');
    await pasteInto(user, within(dialog).getByLabelText('Reason'), 'Calibration correction');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm edit' }));

    expect(curationAPI.editValue).not.toHaveBeenCalled();
    expect(
      screen.getByText('Measurement, numeric value, and reason are required.')
    ).toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });
});
