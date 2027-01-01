import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { gasFlowUnits, metricMapping as mapping } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import {
  chooseUnit,
  confirmedGlucose,
  GRAMS_PER_LITRE,
  giveReason,
  glucose,
  glucoseMapping,
  JOB,
  keyOf,
  MAPPING,
  MILLIGRAMS_PER_LITRE,
  REPROCESS,
  renderMappings,
  reprocessJob,
  serveMappings,
  serveMetrics,
  unitPicker,
} from './mapping-review-fixtures';

const GLUCOSE_UNITS = ['g/L (grams per liter)', 'mg/L (milligrams per liter)'];
async function offeredUnits(column?: string) {
  await userEvent.click(await unitPicker(column));
  return (await screen.findAllByRole('option')).map((option) => option.textContent);
}

const confirmAndReprocess = () => screen.queryByRole('button', { name: 'Confirm and reprocess' });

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
      'Mapped unit',
      'Unknown unit',
      'Metric default',
      'File: mystery',
      'File: C',
      '°C',
    ])
      expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'upload a corrected file' })[0]).toHaveAttribute(
      'href',
      `/upload?run_id=${mapping.run_id}`
    );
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
  let api: ApiFetchStub;
  beforeEach(() => {
    api = serveMappings(glucoseMapping);
    api.on('patch', MAPPING, confirmedGlucose);
    api.on('post', REPROCESS, reprocessJob);
  });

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

  it('includes the reviewed mapping only when the technician opts into layout reuse', async () => {
    await renderMappings();
    await chooseUnit(/^mg\/L/);
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));
    await userEvent.click(screen.getByRole('checkbox', { name: /Apply to unassigned columns/ }));
    await giveReason();

    expect(await screen.findByRole('status')).toHaveTextContent('Reprocessing the source.');
    expect(api.lastRequest('post', REPROCESS).body).toEqual({
      change_reason: 'recalibration',
      apply_mapping_to_layout: mapping.id,
    });
  });

  it('offers a retry if the queued job fails', async () => {
    api.on('get', JOB, ingestionJob({ ...reprocessJob, status: 'failed' }));
    await confirmMilligrams();

    expect(await screen.findByRole('alert')).toHaveTextContent('Reprocessing failed.');
    expect(screen.getByRole('button', { name: 'Retry reprocess' })).toBeEnabled();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('identifies a superseded job without reporting completion', async () => {
    api.on('get', JOB, ingestionJob({ ...reprocessJob, status: 'superseded' }));
    await confirmMilligrams();

    expect(
      await screen.findByText('GLC confirmed. A newer reprocess replaced this one.')
    ).toHaveRole('status');
    expect(screen.queryByRole('button', { name: 'Retry reprocess' })).not.toBeInTheDocument();
  });

  it('does not offer another write when access to job status is refused', async () => {
    api.on('get', JOB, refusal(404, 'Not Found'));
    await confirmMilligrams();

    expect(
      await screen.findByText('This status is no longer available in this workspace.')
    ).toHaveRole('status');
    expect(screen.queryByRole('button', { name: 'Retry reprocess' })).not.toBeInTheDocument();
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
        reprocessJob
      )
    );
    await confirmMilligrams();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The result could not be confirmed.'
    );

    await userEvent.click(screen.getByRole('button', { name: 'Retry reprocess' }));
    await giveReason();
    expect(await screen.findByText(/This file is already being processed\./)).toHaveRole('alert');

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
    const result = deferredReply<ReturnType<typeof ingestionJob>>();
    api.on('get', JOB, result.promise);
    await confirmMilligrams();
    expect(confirmAndReprocess()).toBeDisabled();
    expect(await unitPicker()).toBeDisabled();

    await act(async () => update.resolve(confirmedGlucose));
    await waitFor(() => expect(api.requestsTo('post', REPROCESS)).toHaveLength(1));
    expect(confirmAndReprocess()).toBeDisabled();

    await act(async () => reprocess.resolve(reprocessJob));
    await screen.findByText('GLC confirmed. Reprocessing the source.');
    expect(confirmAndReprocess()).toBeDisabled();
    expect(await unitPicker()).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Metric for GLC' })).toBeDisabled();

    await act(async () => result.resolve(ingestionJob({ ...reprocessJob, status: 'completed' })));
    await waitFor(() => expect(confirmAndReprocess()).toBeEnabled());
  });
});
