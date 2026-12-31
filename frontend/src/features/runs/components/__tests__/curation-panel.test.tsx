import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { curationMutationFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import type { CurationAction } from '@/lib/api/endpoints/curation';
import type { components } from '@/lib/api/generated/openapi';
import { CurationPanel } from '../curation-panel';
import {
  ACTIONS,
  actionPage,
  historyRow,
  markSuspect,
  RUN_ID,
  renderCuration,
  serveHistory,
} from './curation-fixtures';

type Schemas = components['schemas'];
type StoredPoint = Schemas['StoredPointRead'];

const MEASUREMENTS = '/api/data/normalized';
const MARK_SUSPECT = '/api/curation/measurements/mark-suspect';
const EDIT_VALUE = '/api/curation/measurements/edit-value';
const DENIED = 'Curating data quality needs the scientist role in this workspace.';
const NO_ACTIONS = 'No curation actions recorded for this run.';
const SOURCE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const OD_ID = '99999999-9999-9999-9999-999999999991';
const PH_ID = '99999999-9999-9999-9999-999999999992';

const pointAt = (row_index: number) => ({
  data_source_id: SOURCE_ID,
  column_name: 'OD 600 (AU)',
  row_index,
});

function stored(row: number, hours: number, value: number, patch: Partial<StoredPoint> = {}) {
  return {
    ...pointAt(row),
    run_id: RUN_ID,
    measurement_type_id: OD_ID,
    measurement_type_version: 1,
    variable_name: 'od_600',
    unit: 'AU',
    unit_resolution: 'resolved',
    time_hours: hours,
    ts_utc: null,
    value_numeric: value,
    curated_value_numeric: value,
    quality: 'good',
    curated_quality: 'good',
    validation_flags: null,
    ...patch,
  } satisfies StoredPoint;
}

const points: StoredPoint[] = [
  stored(0, 1, 0.5),
  stored(4, 5, 2),
  stored(0, 1, 7, { column_name: 'pH', measurement_type_id: PH_ID }),
];

function measurementsIn(query: URLSearchParams): Schemas['StoredPointsResponse'] {
  const from = Number(query.get('start_hours') ?? Number.NEGATIVE_INFINITY);
  const to = Number(query.get('end_hours') ?? Number.POSITIVE_INFINITY);
  const measurements = points.filter(
    (point) =>
      point.measurement_type_id === query.get('measurement_type_id') &&
      point.time_hours >= from &&
      point.time_hours <= to
  );
  return { run_id: RUN_ID, total: measurements.length, measurements };
}

let api: ApiFetchStub;
function serve(...actions: CurationAction[]) {
  api = serveHistory(...actions);
  api.on('get', '/api/runs/{run_id}/curation-metrics', {
    metrics: [
      { id: OD_ID, label: 'OD 600 (AU)', count: 2 },
      { id: PH_ID, label: 'pH', count: 1 },
    ],
  });
  api.on('get', MEASUREMENTS, ({ query }) => measurementsIn(query));
  api.on('post', MARK_SUSPECT, curationMutationFixture(RUN_ID));
}

async function choose(label: string, option: string) {
  await userEvent.click(await screen.findByRole('combobox', { name: label }));
  await userEvent.click(await screen.findByRole('option', { name: option }));
}

async function applyWith(text: Record<string, string>) {
  for (const [label, value] of Object.entries(text))
    await userEvent.type(screen.getByLabelText(label), value);
  await userEvent.click(screen.getByRole('radio', { name: 'Data curation' }));
  await userEvent.click(screen.getByRole('button', { name: 'Apply' }));
}

async function selectEarlyOd() {
  await choose('Metric', 'OD 600 (AU)');
  await userEvent.type(screen.getByLabelText('To (h)'), '2');
  expect(await screen.findByText('1 measurement selected')).toBeInTheDocument();
}

const earlyOdQuery = { measurement_type_id: OD_ID, start_hours: null, end_hours: 2 };

describe('the curation history', () => {
  beforeEach(() => serve(markSuspect));

  it('reports a failed read and reads again on retry', async () => {
    api.on('get', ACTIONS, inTurn(refusal(500, 'History is offline.'), actionPage([markSuspect])));
    await renderCuration();

    expect(await screen.findByText('History is offline.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(screen.queryByText('History is offline.')).not.toBeInTheDocument();
  });

  it("shows the newly selected run's history after a run switch", async () => {
    api.on('get', ACTIONS, ({ pathParams }) =>
      actionPage([
        pathParams.run_id === RUN_ID
          ? markSuspect
          : { ...markSuspect, id: 'other', action_type: 'mark_invalid' },
      ])
    );
    const { rerender } = await renderCuration();
    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();

    rerender(<CurationPanel runId="another-run" onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark invalid' })).toBeInTheDocument();
    expect(screen.queryByRole('cell', { name: 'Mark suspect' })).not.toBeInTheDocument();
  });

  it('labels applied and reversed actions', async () => {
    const reversed = { ...markSuspect, id: 'reversed', action_type: 'mark_invalid' as const };
    serve(markSuspect, { ...reversed, status: 'reversed' });
    await renderCuration();

    expect((await historyRow('Mark suspect')).getByText('Completed')).toBeInTheDocument();
    expect((await historyRow('Mark invalid')).getByText('Reversed')).toBeInTheDocument();
    expect(screen.queryByText('Unknown')).not.toBeInTheDocument();
  });

  it('pages to the 51st action and lets it be reversed', async () => {
    const latest = Array.from({ length: 50 }, (_, index) => ({
      ...markSuspect,
      id: `dddddddd-dddd-dddd-dddd-${String(index).padStart(12, '0')}`,
    }));
    const oldest = { ...markSuspect, id: 'oldest', action_type: 'mark_invalid' as const };
    api.on('get', ACTIONS, ({ query }) => {
      expect(query.get('limit')).toBe('50');
      return query.get('offset') === '50'
        ? actionPage([oldest], { total: 51, offset: 50 })
        : actionPage(latest, { total: 51 });
    });
    await renderCuration();

    expect(await screen.findAllByRole('cell', { name: 'Mark suspect' })).toHaveLength(50);
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Next/ }));

    expect(await screen.findByRole('cell', { name: 'Mark invalid' })).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reverse Mark invalid' })).toBeEnabled();
  });
});

describe('the role a write needs', () => {
  beforeEach(() => serve(markSuspect));

  it('disables every write for a viewer, says which role it needs, and reads no measurements', async () => {
    await renderCuration({ role: 'viewer' });

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    for (const name of ['Action', 'Metric']) {
      const select = screen.getByRole('combobox', { name });
      expect(select).toBeDisabled();
      // Radix opens on pointerdown unless its own `disabled` prop is set, which it marks here.
      expect(select).toHaveAttribute('data-disabled');
    }
    for (const name of ['Apply', 'Edit value', 'Reverse Mark suspect'])
      expect(screen.getByRole('button', { name })).toBeDisabled();
    expect(screen.getAllByTitle(DENIED)).toHaveLength(3);
    expect(screen.getByText(DENIED)).toBeInTheDocument();
    expect(api.requestsTo('get', /curation-metrics$|normalized$/)).toHaveLength(0);
  });

  it('is named when the server refuses the write', async () => {
    api.on('post', MARK_SUSPECT, refusal(403, { code: 'workspace_permission_denied' }));
    await renderCuration({ principal: { active_workspace: null } });

    await choose('Metric', 'OD 600 (AU)');
    await screen.findByText('2 measurements selected');
    await applyWith({ Reason: 'Review point' });

    expect(await screen.findByText(DENIED)).toBeInTheDocument();
  });
});

describe('a quality action', () => {
  beforeEach(() => serve());

  it('announces an incomplete selection', async () => {
    await renderCuration();
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Select measurements and enter a reason.'
    );
  });

  it('uses decimal hours for both preview and submission and blocks a malformed bound', async () => {
    await renderCuration();
    await choose('Metric', 'OD 600 (AU)');
    const upper = screen.getByLabelText('To (h)');
    await userEvent.type(upper, '1,5,2');
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
    await userEvent.clear(upper);
    await userEvent.type(upper, '1,5');
    await waitFor(() =>
      expect(api.lastRequest('get', MEASUREMENTS).query.get('end_hours')).toBe('1.5')
    );
    await applyWith({ Reason: 'Sample before feed' });
    expect(api.lastRequest('post', MARK_SUSPECT).body).toMatchObject({
      selection_query: { end_hours: 1.5 },
      points: [pointAt(0)],
    });
  });

  it("reads only the chosen metric's rows in the window, and shows history meanwhile", async () => {
    serve(markSuspect);
    api.on('get', MEASUREMENTS, deferredReply<Schemas['StoredPointsResponse']>().promise);
    await renderCuration();

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(api.requestsTo('get', MEASUREMENTS)).toHaveLength(0);
    await userEvent.type(screen.getByLabelText('From (h)'), '1');
    await choose('Metric', 'OD 600 (AU)');

    await waitFor(() => expect(api.requestsTo('get', MEASUREMENTS)).toHaveLength(1));
    expect(Object.fromEntries(api.lastRequest('get', MEASUREMENTS).query)).toEqual({
      run_id: RUN_ID,
      measurement_type_id: OD_ID,
      start_hours: '1',
    });
    expect(screen.getByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  });

  it('applies to the chosen metric and time range, lists itself and reports the revision', async () => {
    api.on('post', MARK_SUSPECT, () => {
      api.on('get', ACTIONS, actionPage([markSuspect]));
      return curationMutationFixture(RUN_ID);
    });
    const { onRunDataChanged } = await renderCuration();
    expect(await screen.findByText(NO_ACTIONS)).toBeInTheDocument();
    await selectEarlyOd();
    await applyWith({ Reason: 'Review point' });

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
    const { body, headers } = api.lastRequest('post', MARK_SUSPECT);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(body).toEqual({
      points: [pointAt(0)],
      reason: 'Review point',
      selection_query: earlyOdQuery,
      change_reason: 'data_curation',
    });
    expect(screen.getByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(screen.queryByText(NO_ACTIONS)).not.toBeInTheDocument();
  });

  it('says the data may be stale when it succeeds but the reload fails', async () => {
    api.on('get', ACTIONS, inTurn(actionPage([]), refusal(503, 'backend unavailable')));
    const { onRunDataChanged } = await renderCuration();
    await selectEarlyOd();
    await applyWith({ Reason: 'Review point' });

    expect(await screen.findByText('Curation action applied.')).toBeInTheDocument();
    expect(await screen.findByText('Data may be stale; please refresh.')).toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('is retried with the same key when its answer was lost', async () => {
    api.on(
      'post',
      MARK_SUSPECT,
      inTurn(refusal(502, 'Bad Gateway'), curationMutationFixture(RUN_ID))
    );
    const { onRunDataChanged } = await renderCuration();
    await selectEarlyOd();
    await applyWith({ Reason: 'Review point' });
    expect(await screen.findByText(/The result could not be confirmed\./)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
    const keys = api
      .requestsTo('post', MARK_SUSPECT)
      .map(({ headers }) => headers.get('Idempotency-Key'));
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it.each([
    ['Mark invalid', '/api/curation/measurements/mark-invalid'],
    ['Restore quality', '/api/curation/measurements/restore-quality'],
  ] as const)(
    'sends %s to its own endpoint, for the whole run without a range',
    async (action, path) => {
      api.on('post', path, curationMutationFixture(RUN_ID));
      const { onRunDataChanged } = await renderCuration();
      await choose('Action', action);
      await choose('Metric', 'OD 600 (AU)');
      await screen.findByText('2 measurements selected');
      await applyWith({ Reason: 'Review point' });

      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
      const { body, headers } = api.lastRequest('post', path);
      expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
      expect(body).toEqual({
        points: [pointAt(0), pointAt(4)],
        reason: 'Review point',
        selection_query: { measurement_type_id: OD_ID, start_hours: null, end_hours: null },
        change_reason: 'data_curation',
      });
    }
  );

  it('sends a deviation note with its reason and leaves the run data as it was', async () => {
    const DEVIATION = '/api/curation/measurements/deviation-note';
    api.on('post', DEVIATION, { ...markSuspect, action_type: 'add_deviation_note' });
    const { onRunDataChanged } = await renderCuration();
    await choose('Action', 'Deviation note');
    await selectEarlyOd();
    await applyWith({ Note: 'Fed-batch deviation observed', Reason: 'Deviation review' });

    expect(await screen.findByText('Curation action applied.')).toBeInTheDocument();
    const { body, headers } = api.lastRequest('post', DEVIATION);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(body).toEqual({
      points: [pointAt(0)],
      note: 'Fed-batch deviation observed',
      reason: 'Deviation review',
      selection_query: earlyOdQuery,
      change_reason: 'data_curation',
    });
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });
});

describe('a value edit', () => {
  const edits = () => api.requestsTo('post', EDIT_VALUE);

  beforeEach(() => {
    serve();
    api.on('post', EDIT_VALUE, curationMutationFixture(RUN_ID, { action_type: 'edit_value' }));
  });

  async function openEdit() {
    await choose('Metric', 'OD 600 (AU)');
    await screen.findByText('2 measurements selected');
    await userEvent.click(screen.getByRole('button', { name: 'Edit value' }));
    return within(screen.getByRole('dialog', { name: 'Confirm value edit' }));
  }

  async function editLatePoint() {
    const dialog = await openEdit();
    await choose('Measurement', '5.0 h · 2 AU · good');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Calibration correction');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    return dialog;
  }

  it('is sent for a picked measurement only once confirmed with a number', async () => {
    const { onRunDataChanged } = await renderCuration();
    const dialog = await editLatePoint();
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));
    expect(
      screen.getByText('Measurement, numeric value, and reason are required.')
    ).toBeInTheDocument();
    expect(edits()).toHaveLength(0);

    await userEvent.type(dialog.getByLabelText('Numeric value'), '42.5');
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
    expect(edits()[0].headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(edits().map(({ body }) => body)).toEqual([
      {
        point: pointAt(4),
        measurement_type_id: OD_ID,
        unit: 'AU',
        reason: 'Calibration correction',
        value_numeric: 42.5,
        change_reason: 'correction',
      },
    ]);
  });

  it('says why a remapped measurement was refused and reads the measurements again', async () => {
    const message =
      'The metric or unit of this measurement changed after it was loaded. Review the measurement again before editing its value.';
    api.on(
      'post',
      EDIT_VALUE,
      refusal(409, {
        code: 'point_channel_changed',
        message,
        measurement_type_id: PH_ID,
        unit: null,
      })
    );
    const { onRunDataChanged } = await renderCuration();
    const dialog = await editLatePoint();
    await userEvent.type(dialog.getByLabelText('Numeric value'), '42.5');
    const readsBefore = api.requestsTo('get', MEASUREMENTS).length;
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    expect(await screen.findByText(message)).toBeInTheDocument();
    await waitFor(() =>
      expect(api.requestsTo('get', MEASUREMENTS).length).toBeGreaterThan(readsBefore)
    );
    await waitFor(() => expect(dialog.getByLabelText('Numeric value')).toHaveValue(null));
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it('names each measurement by its curated value and quality', async () => {
    api.on('get', MEASUREMENTS, {
      run_id: RUN_ID,
      total: 2,
      measurements: [
        stored(0, 1, 0.5, { curated_value_numeric: 12.5, curated_quality: 'suspect' }),
        stored(1, 2, 0.5, { curated_quality: 'provisional' as StoredPoint['curated_quality'] }),
      ],
    });
    await renderCuration();
    await openEdit();
    await userEvent.click(screen.getByRole('combobox', { name: 'Measurement' }));

    for (const name of ['1.0 h · 12.5 AU · suspect', '2.0 h · 0.5 AU · unknown quality'])
      expect(screen.getByRole('option', { name })).toBeInTheDocument();
  });

  const TITER_ID = '99999999-9999-9999-9999-999999999993';
  const TEMPERATURE_ID = '99999999-9999-9999-9999-999999999994';
  const titer = stored(0, 1, 2.5, {
    column_name: 'Titer',
    measurement_type_id: TITER_ID,
    unit: 'g/L',
  });
  const temperature = stored(3, 4, 37, {
    column_name: 'Temperature',
    measurement_type_id: TEMPERATURE_ID,
    unit: '°C',
  });

  function serveTiterAndTemperature() {
    api.on('get', '/api/runs/{run_id}/curation-metrics', {
      metrics: [
        { id: TITER_ID, label: 'Titer', count: 1 },
        { id: TEMPERATURE_ID, label: 'Temperature', count: 1 },
      ],
    });
    api.on('get', MEASUREMENTS, ({ query }) => ({
      run_id: RUN_ID,
      total: 1,
      measurements: query.get('measurement_type_id') === TITER_ID ? [titer] : [temperature],
    }));
  }

  async function openOnlyPoint(metric: string) {
    await choose('Metric', metric);
    const trigger = screen.getByRole('button', { name: 'Edit value' });
    await waitFor(() => expect(trigger).toBeEnabled());
    await userEvent.click(trigger);
    return within(screen.getByRole('dialog', { name: 'Confirm value edit' }));
  }

  async function draftTiterEdit() {
    const dialog = await openOnlyPoint('Titer');
    await choose('Measurement', '1.0 h · 2.5 g/L · good');
    await userEvent.type(dialog.getByLabelText('Numeric value'), '2.8');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Titer dilution');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    await userEvent.type(dialog.getByLabelText('Note (optional)'), 'Dilution was 1:5');
    return dialog;
  }

  const pickedMeasurement = (dialog: ReturnType<typeof within>) =>
    dialog.getByRole('combobox', { name: 'Measurement' });

  function expectBlankDraft(dialog: ReturnType<typeof within>, picked = 'Select measurement') {
    expect(dialog.getByLabelText('Numeric value')).toHaveValue(null);
    expect(pickedMeasurement(dialog)).toHaveTextContent(picked);
    expect(dialog.getByLabelText('Reason')).toHaveValue('');
    expect(dialog.getByLabelText('Note (optional)')).toHaveValue('');
    for (const radio of dialog.getAllByRole('radio')) expect(radio).not.toBeChecked();
  }

  it.each([
    ['Cancel', () => userEvent.click(screen.getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => userEvent.keyboard('{Escape}')],
  ])('dismissed with %s leaves nothing behind for another metric', async (_, dismiss) => {
    serveTiterAndTemperature();
    await renderCuration();
    await draftTiterEdit();
    await dismiss();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    const dialog = await openOnlyPoint('Temperature');
    expectBlankDraft(dialog);

    await choose('Measurement', '4.0 h · 37 °C · good');
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));
    expect(edits()).toHaveLength(0);

    await userEvent.type(dialog.getByLabelText('Numeric value'), '36.5');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Probe offset');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(edits().map(({ body }) => body)).toEqual([
      {
        point: { ...pointAt(3), column_name: 'Temperature' },
        measurement_type_id: TEMPERATURE_ID,
        unit: '°C',
        reason: 'Probe offset',
        value_numeric: 36.5,
        change_reason: 'correction',
      },
    ]);
  });

  it('starts over when the picked measurement comes back in another unit', async () => {
    serveTiterAndTemperature();
    api.on(
      'post',
      EDIT_VALUE,
      refusal(409, {
        code: 'point_channel_changed',
        message: 'The unit of this measurement changed.',
        measurement_type_id: TITER_ID,
        unit: 'mg/L',
      })
    );
    await renderCuration();
    const dialog = await draftTiterEdit();
    api.on('get', MEASUREMENTS, {
      run_id: RUN_ID,
      total: 1,
      measurements: [{ ...titer, unit: 'mg/L' }],
    });
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expectBlankDraft(dialog));
  });

  it('tells apart measurements whose times round to the same tenth of an hour', async () => {
    const minuteLater = 1 + 1 / 60;
    const secondLater = 3 + 1 / 3600;
    const measurements = [
      stored(0, 1, 0.5),
      stored(1, minuteLater, 0.5),
      stored(2, 2, 0.5),
      stored(3, 3, 0.5),
      stored(4, secondLater, 0.5),
      stored(5, 4, 0.5),
      stored(5, 4, 0.5, { column_name: 'OD probe 2' }),
    ];
    api.on('get', MEASUREMENTS, { run_id: RUN_ID, total: measurements.length, measurements });
    await renderCuration();
    const dialog = await openOnlyPoint('OD 600 (AU)');
    await userEvent.click(dialog.getByRole('combobox', { name: 'Measurement' }));

    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      '1.00 h · 0.5 AU · good',
      '1.02 h · 0.5 AU · good',
      '2.0 h · 0.5 AU · good',
      '3.0000 h · 0.5 AU · good',
      '3.0003 h · 0.5 AU · good',
      '4.0 h · 0.5 AU · good · Uploaded file · row 5 · OD 600 (AU)',
      '4.0 h · 0.5 AU · good · Uploaded file · row 5 · OD probe 2',
    ]);

    await userEvent.click(screen.getByRole('option', { name: '1.02 h · 0.5 AU · good' }));
    await userEvent.type(dialog.getByLabelText('Numeric value'), '0.6');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Bubble');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expect(edits()).toHaveLength(1));
    expect(edits()[0].body).toMatchObject({ point: pointAt(1), value_numeric: 0.6 });
  });

  it('starts over when another measurement of the metric is picked, in another unit', async () => {
    serveTiterAndTemperature();
    const milligrams = stored(6, 2, 2500, {
      column_name: 'Titer (mg/L)',
      measurement_type_id: TITER_ID,
      unit: 'mg/L',
    });
    api.on('get', MEASUREMENTS, {
      run_id: RUN_ID,
      total: 2,
      measurements: [titer, milligrams],
    });
    await renderCuration();
    const dialog = await draftTiterEdit();
    await choose('Measurement', '2.0 h · 2500 mg/L · good');
    expectBlankDraft(dialog, '2.0 h · 2500 mg/L · good');

    await userEvent.type(dialog.getByLabelText('Numeric value'), '2800');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Wrong standard');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expect(edits()).toHaveLength(1));
    expect(edits()[0].body).toEqual({
      point: { ...pointAt(6), column_name: 'Titer (mg/L)' },
      measurement_type_id: TITER_ID,
      unit: 'mg/L',
      reason: 'Wrong standard',
      value_numeric: 2800,
      change_reason: 'correction',
    });
  });

  it('names the source only when two files hold the same reading in the same cell', async () => {
    const otherSource = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
    const measurements = [
      stored(0, 1, 0.5),
      stored(0, 1, 0.5, { data_source_id: otherSource }),
      stored(1, 2, 0.5),
      stored(1, 2, 0.7, { data_source_id: otherSource }),
    ];
    api.on('get', MEASUREMENTS, { run_id: RUN_ID, total: measurements.length, measurements });
    await renderCuration();
    const dialog = await openOnlyPoint('OD 600 (AU)');
    await userEvent.click(pickedMeasurement(dialog));

    const cell = (row: number) => `Uploaded file · row ${row} · OD 600 (AU)`;
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      `1.0 h · 0.5 AU · good · ${cell(0)} · source cccccccc`,
      `1.0 h · 0.5 AU · good · ${cell(0)} · source dddddddd`,
      `2.0 h · 0.5 AU · good · ${cell(1)}`,
      `2.0 h · 0.7 AU · good · ${cell(1)}`,
    ]);

    await userEvent.click(screen.getByRole('option', { name: /source dddddddd$/ }));
    await userEvent.type(dialog.getByLabelText('Numeric value'), '0.6');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Bubble');
    await userEvent.click(dialog.getByRole('radio', { name: 'Correction' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Confirm edit' }));

    await waitFor(() => expect(edits()).toHaveLength(1));
    expect(edits()[0].body).toMatchObject({
      point: { ...pointAt(0), data_source_id: otherSource },
      value_numeric: 0.6,
    });
  });
});
