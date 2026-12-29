import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  type RecordedRequest,
  refusal,
} from '@/__tests__/fetch-stub';
import { gasFlowUnits, metricMapping as mapping } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import {
  GRAMS_PER_LITRE,
  glucose,
  MAPPING,
  MILLIGRAMS_PER_LITRE,
  renderMappings,
  serveMappings,
  serveMetrics,
} from './mapping-review-fixtures';

const GLUCOSE_UNITS = ['g/L (grams per liter)', 'mg/L (milligrams per liter)'];
const unitPicker = (column = 'GLC') =>
  screen.findByRole('combobox', { name: `Unit for ${column}` });

async function offeredUnits(column?: string) {
  await userEvent.click(await unitPicker(column));
  return (await screen.findAllByRole('option')).map((option) => option.textContent);
}

async function chooseUnit(name: RegExp, column?: string) {
  await userEvent.click(await unitPicker(column));
  await userEvent.click(await screen.findByRole('option', { name }));
}

const confirmAndReprocess = () => screen.queryByRole('button', { name: 'Confirm and reprocess' });

const glucoseMapping: MetricMapping = {
  ...mapping,
  original_column: 'GLC',
  current_metric: { ...mapping.current_metric, code: 'glucose', display_name: 'Glucose' },
  unit: null,
  unit_resolution: 'absent',
  unit_symbol_raw: null,
};

describe('unit resolution', () => {
  it('shows persisted unit resolution and original symbols without guessing dimensionlessness', async () => {
    serveMappings(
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
      }
    );
    await renderMappings();

    expect(await screen.findByText('No unit assigned')).toBeInTheDocument();
    for (const text of [
      'Resolved',
      'Unknown unit',
      'Metric default',
      'File: mystery',
      'File: C',
      '°C',
    ])
      expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Dimensionless/)).not.toBeInTheDocument();
  });

  it('labels a unit resolution and a method added by the API, and offers no confirmation', async () => {
    serveMappings({
      ...mapping,
      unit_resolution: 'pending_review' as MetricMapping['unit_resolution'],
      resolution_method: 'rules_v2' as MetricMapping['resolution_method'],
    });
    await renderMappings();

    expect(await screen.findByText('Unknown unit resolution')).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Unknown resolution method' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Unknown' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
    expect(confirmAndReprocess()).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /^Unit for/ })).not.toBeInTheDocument();
  });
});

describe('unit choice', () => {
  it('lists only the units that convert to the metric unit', async () => {
    serveMappings(glucoseMapping);
    await renderMappings();
    expect(await offeredUnits()).toEqual(GLUCOSE_UNITS);
  });

  it('drops a unit chosen for the previous metric when the metric changes', async () => {
    const column = mapping.original_column;
    serveMappings(mapping).on('patch', MAPPING, {
      ...mapping,
      current_metric: { ...mapping.current_metric, id: glucose.id, code: 'glucose' },
      resolution_method: 'manual',
    });
    await renderMappings();

    expect(await offeredUnits(column)).toEqual([
      ...GLUCOSE_UNITS,
      'mM (millimolar)',
      '% (percent)',
      'pH',
    ]);
    await userEvent.click(screen.getByRole('option', { name: '% (percent)' }));
    expect(confirmAndReprocess()).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: `Metric for ${column}` }));
    await userEvent.click(await screen.findByRole('option', { name: /^Glucose/ }));

    expect(await screen.findByText('glucose')).toBeInTheDocument();
    expect(confirmAndReprocess()).not.toBeInTheDocument();
    expect(await offeredUnits(column)).toEqual(GLUCOSE_UNITS);
  });

  it('offers only the hourly mapping units after loading and reassigning the metric', async () => {
    const [root, hourly] = gasFlowUnits;
    const airflow = metricFixture('airflow_lpm', 'Air Flow', { default_unit_id: root.id });
    const oxygen = metricFixture('o2_flow', 'Oxygen Flow', { default_unit_id: root.id });
    const column = 'Air Flow [sL/h]';
    const row: MetricMapping = {
      ...mapping,
      original_column: column,
      current_metric: airflow,
      unit: null,
      unit_resolution: 'explicit_unresolved',
      unit_symbol_raw: 'sL/h',
      admissible_unit_ids: [root.id, hourly.id],
      source_data_context: { ...mapping.source_data_context, unit_raw_values: ['sL/h'] },
    };
    const api = serveMappings(row);
    serveMetrics(api, [airflow, oxygen]);
    api.on('get', '/api/units', gasFlowUnits);
    api.on('patch', MAPPING, { ...row, current_metric: oxygen, resolution_method: 'manual' });
    await renderMappings();

    const expected = ['mol/h (molar flow)', 'SL/h 20°C 1 atm (hourly reference)'];
    expect(await offeredUnits(column)).toEqual(expected);
    await userEvent.keyboard('{Escape}');

    await userEvent.click(screen.getByRole('button', { name: `Metric for ${column}` }));
    await userEvent.click(await screen.findByRole('option', { name: /^Oxygen Flow/ }));
    expect(await screen.findByText('o2_flow')).toBeInTheDocument();
    expect(api.lastRequest('patch', MAPPING).body).toEqual({ measurement_type_code: 'o2_flow' });
    expect(await offeredUnits(column)).toEqual(expected);
  });

  it('offers Confirm and reprocess for another unit, never for the unit a profile rule gives', async () => {
    serveMappings({
      ...glucoseMapping,
      resolution_method: 'profile',
      unit: {
        id: GRAMS_PER_LITRE,
        symbol: 'g/L',
        name: 'grams per liter',
        unit_type: 'concentration',
      },
    });
    await renderMappings();

    await chooseUnit(/^g\/L/);
    expect(confirmAndReprocess()).not.toBeInTheDocument();
    await chooseUnit(/^mg\/L/);
    expect(confirmAndReprocess()).toBeInTheDocument();
  });
});

describe('Confirm and reprocess', () => {
  const REPROCESS = '/api/ingestions/{data_source_id}/reprocess';
  const confirmed: MetricMapping = {
    ...glucoseMapping,
    unit: {
      id: MILLIGRAMS_PER_LITRE,
      symbol: 'mg/L',
      name: 'milligrams per liter',
      unit_type: 'concentration',
    },
    unit_resolution: 'resolved',
    resolution_method: 'manual',
    is_confirmed: true,
  };
  const job: IngestionAcceptedResponse = {
    id: 'job-1',
    data_source_id: mapping.data_source_id,
    run_id: mapping.run_id,
    status: 'pending',
    current_step: null,
    completed_at: null,
    created_at: '2026-10-28T00:00:00Z',
  };
  const keyOf = ({ headers }: RecordedRequest) => headers.get('Idempotency-Key');

  let api: ApiFetchStub;
  beforeEach(() => {
    api = serveMappings(glucoseMapping);
    api.on('patch', MAPPING, confirmed);
    api.on('post', REPROCESS, job);
  });

  async function giveReason() {
    const dialog = within(await screen.findByRole('dialog', { name: 'Reprocess source' }));
    await userEvent.click(dialog.getByRole('radio', { name: 'Recalibration' }));
    await userEvent.click(dialog.getByRole('button', { name: 'Reprocess' }));
  }

  async function confirmMilligrams() {
    await renderMappings();
    await chooseUnit(/^mg\/L/);
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));
    await giveReason();
  }

  it('confirms the unit, then reprocesses the source with its own key', async () => {
    await confirmMilligrams();

    expect(await screen.findByRole('status')).toHaveTextContent(
      'GLC confirmed. Reprocessing the source.'
    );
    expect(screen.getByText('Confirmed')).toBeInTheDocument();
    const update = api.lastRequest('patch', MAPPING);
    const reprocess = api.lastRequest('post', REPROCESS);
    expect(update.pathParams.mapping_id).toBe(mapping.id);
    expect(update.body).toEqual({ unit_id: MILLIGRAMS_PER_LITRE, confirm: true });
    expect(reprocess.pathParams.data_source_id).toBe(mapping.data_source_id);
    expect(reprocess.body).toEqual({ change_reason: 'recalibration' });
    expect(keyOf(update)).toBeTruthy();
    expect(keyOf(reprocess)).toBeTruthy();
    expect(keyOf(update)).not.toBe(keyOf(reprocess));
  });

  it('stops before the reprocess when the update is refused', async () => {
    api.on('patch', MAPPING, refusal(422, { code: 'unit_not_found' }));
    await confirmMilligrams();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This unit is not in the unit catalog. Choose another unit.'
    );
    expect(api.requestsTo('post', REPROCESS)).toHaveLength(0);
  });

  it('retries only the reprocess, keeping the key of a lost response', async () => {
    api.on(
      'post',
      REPROCESS,
      inTurn(
        refusal(503, 'Service Unavailable'),
        refusal(409, { code: 'ingestion_already_active' }),
        job
      )
    );
    await confirmMilligrams();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The result could not be confirmed.'
    );

    await userEvent.click(screen.getByRole('button', { name: 'Retry reprocess' }));
    await giveReason();
    expect(
      await screen.findByText(/This data source already has ingestion work in progress\./)
    ).toHaveRole('alert');

    await userEvent.click(screen.getByRole('button', { name: 'Retry reprocess' }));
    await giveReason();
    expect(await screen.findByRole('status')).toHaveTextContent('Reprocessing the source.');
    expect(screen.queryByRole('button', { name: 'Retry reprocess' })).not.toBeInTheDocument();

    expect(api.requestsTo('patch', MAPPING)).toHaveLength(1);
    const sent = api.requestsTo('post', REPROCESS);
    expect(sent.map(({ pathParams }) => pathParams.data_source_id)).toEqual(
      Array(3).fill(mapping.data_source_id)
    );
    const keys = sent.map(keyOf);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('disables the action while the update and the reprocess are in flight', async () => {
    const update = deferredReply<MetricMapping>();
    const reprocess = deferredReply<IngestionAcceptedResponse>();
    api.on('patch', MAPPING, update.promise);
    api.on('post', REPROCESS, reprocess.promise);
    await confirmMilligrams();
    expect(confirmAndReprocess()).toBeDisabled();
    expect(await unitPicker()).toBeDisabled();

    await act(async () => update.resolve(confirmed));
    await waitFor(() => expect(api.requestsTo('post', REPROCESS)).toHaveLength(1));
    expect(confirmAndReprocess()).toBeDisabled();

    await act(async () => reprocess.resolve(job));
    await waitFor(() => expect(confirmAndReprocess()).toBeEnabled());
  });
});
