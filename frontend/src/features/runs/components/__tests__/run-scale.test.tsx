import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { RunScale } from '@/lib/api/endpoints/run-scale';
import RunScalePanel from '../run-scale';
import { runId } from './analysis-tab-fixtures';

it('can cancel and remove a saved window after its channels disappear', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', '/api/runs/{run_id}/scale', {
    vessel_id: 'bench',
    data_revision: '3',
    catalog_fingerprint: 'a'.repeat(64),
    vessel_name: 'Bench vessel',
    has_channels: false,
    window: { start_hours: 0, end_hours: 4 },
    reading_count: 0,
    suggested: null,
    points: [],
    assumptions: [],
    means: [],
    warning: null,
  });
  api.on('get', '/api/vessels', { items: [], next_cursor: null });
  api.on('put', '/api/runs/{run_id}/vessel', {
    operation: 'run.vessel.set',
    receipt_id: runId,
    idempotency_key: 'ui-key',
    committed_at: '2026-12-31T00:00:00Z',
    status_code: 200,
    result: { kind: 'run' as const, id: runId, data_revision: '4' },
  });
  await renderApp(
    <RunScalePanel runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  await user.click(await screen.findByText('Equipment scale'));
  await user.click(screen.getByRole('button', { name: 'Edit scale window' }));
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  await user.click(screen.getByRole('button', { name: 'Edit scale window' }));
  await user.click(screen.getByRole('button', { name: 'Remove window' }));
  expect(api.requestsTo('put', '/api/runs/{run_id}/vessel')[0].body).toEqual({
    vessel_id: 'bench',
    scale_window: null,
  });
});

it('suggests the active window, saves edits and links a withheld value to its input', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const scale: RunScale = {
    vessel_id: 'bench',
    data_revision: '3',
    catalog_fingerprint: 'a'.repeat(64),
    vessel_name: 'Bench vessel',
    has_channels: true,
    window: null,
    reading_count: 4,
    suggested: [0, 4],
    points: [
      [0, 400],
      [1, 800],
      [4, 800],
      [5, 0],
    ],
    assumptions: [],
    means: [],
    warning: null,
  };
  api.on('get', '/api/runs/{run_id}/scale', () => scale);
  api.on('get', '/api/vessels', { items: [], next_cursor: null });
  api.on('put', '/api/runs/{run_id}/vessel', () => {
    scale.window = { start_hours: 0, end_hours: 3, volume_l: 2, viscosity_cp: 3 };
    scale.assumptions = [
      'Water density 1,000 kg/m³',
      'Stated viscosity 3 cP',
      'Stated working volume 2 L',
      'Turbulent · Independent impellers × 1 · Np 5 · Vendor sheet, p. 2',
      'Flow reference · NL/min',
    ];
    scale.warning = 'Minimum Re 8,000 · turbulent power assumes Re above 10,000';
    scale.means = [
      {
        metric: 'tip_speed',
        label: 'Tip speed',
        unit: 'm/s',
        value: 2.30383,
        reason: null,
        repair: null,
        readings: 3,
        skipped: 1,
      },
      {
        metric: 'power_per_volume',
        label: 'Ungassed power per volume',
        unit: 'W/m³',
        value: 3936,
        reason: null,
        repair: null,
        readings: 3,
        skipped: 1,
      },
      {
        metric: 'reynolds_number',
        label: 'Reynolds number',
        unit: '1',
        value: 14666.6667,
        reason: null,
        repair: null,
        readings: 3,
        skipped: 1,
      },
      {
        metric: 'vvm',
        label: 'Gas flow per volume',
        unit: 'vvm',
        value: 0.9166667,
        reason: null,
        repair: null,
        readings: 3,
        skipped: 1,
      },
      {
        metric: 'superficial_gas_velocity',
        label: 'Superficial gas velocity',
        unit: 'm/s',
        value: null,
        reason: 'Absolute vessel pressure missing',
        repair: 'window',
        readings: 3,
        skipped: 1,
      },
    ];
    return {
      operation: 'run.vessel.set',
      receipt_id: runId,
      idempotency_key: 'ui-key',
      committed_at: '2026-12-31T00:00:00Z',
      status_code: 200,
      result: { kind: 'run' as const, id: runId, data_revision: '4' },
    };
  });
  await renderApp(
    <RunScalePanel runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  await user.click(await screen.findByText('Equipment scale'));
  expect(await screen.findByRole('img', { name: /window from 0 to 4 hours/ })).toBeVisible();
  expect(screen.queryByText('Tip speed')).toBeNull();
  const end = screen.getByLabelText('End (h)');
  await user.clear(end);
  await user.type(end, '3');
  await user.type(screen.getByLabelText('Fixed working volume (L)'), '2');
  await user.type(screen.getByLabelText('Viscosity (cP)'), '3');
  await user.click(screen.getByRole('button', { name: 'Save scale window' }));
  expect(await screen.findByText('3936 W/m³')).toBeVisible();
  expect(api.requestsTo('put', '/api/runs/{run_id}/vessel')[0].body).toEqual({
    vessel_id: 'bench',
    scale_window: {
      start_hours: 0,
      end_hours: 3,
      volume_l: 2,
      viscosity_cp: 3,
      pressure_atm: null,
    },
  });
  expect(screen.getAllByText(/1 skipped/)[0]).toBeVisible();
  expect(screen.getByText('14,670')).toBeVisible();
  expect(screen.getByText(/Minimum Re 8,000/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Edit window and conditions' }));
  expect(screen.getByLabelText('Absolute pressure (atm)')).toBeVisible();
});

function serveMissingPower() {
  const api = stubApiFetch();
  const vessel = {
    id: 'v1',
    name: 'Bench vessel',
    record_revision: '7',
    created_at: '2026-12-01T00:00:00Z',
    total_volume_l: 3,
    tank_diameter_m: 0.13,
    impeller_diameter_m: 0.06,
    impeller_count: 1,
    impeller_type: 'rushton_turbine' as const,
    baffle_count: 4,
    sparger_type: 'ring',
    max_agitation_rpm: 1300,
    max_airflow_l_min: null,
    max_head_pressure_kpa: null,
    power_number: null,
    power_number_origin: null,
    power_number_reference: null,
  };
  api.on('get', '/api/vessels', { items: [vessel], next_cursor: null });
  api.on('get', '/api/runs/{run_id}/scale', {
    vessel_id: 'v1',
    data_revision: '3',
    catalog_fingerprint: 'a'.repeat(64),
    vessel_name: 'Bench vessel',
    has_channels: true,
    window: { start_hours: 0, end_hours: 4 },
    points: [],
    reading_count: 0,
    suggested: null,
    warning: null,
    assumptions: [],
    means: [
      {
        label: 'Ungassed power per volume',
        metric: 'power_per_volume',
        value: null,
        reason: 'Power number missing',
        repair: 'vessel',
        unit: 'W/m³',
        readings: 0,
        skipped: 0,
      },
    ],
  });
  return api;
}

it('shows viewers the saved result without equipment editing controls', async () => {
  const api = serveMissingPower();
  const user = userEvent.setup();
  await renderApp(
    <RunScalePanel
      runId={runId}
      dataRevision="3"
      catalogFingerprint={'a'.repeat(64)}
      canEdit={false}
    />
  );
  await user.click(await screen.findByText('Equipment scale'));
  expect(screen.getByText('Power number missing')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Review vessel' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Edit scale window' })).toBeNull();
  expect(api.requestsTo('get', '/api/vessels')).toHaveLength(0);
});

it('opens a missing power reference on the assigned vessel and preserves its limits', async () => {
  const api = serveMissingPower();
  const user = userEvent.setup();
  api.on('put', '/api/vessels/{vessel_id}', {
    operation: 'vessels.update',
    receipt_id: runId,
    idempotency_key: 'ui-key',
    committed_at: '2026-12-31T00:00:00Z',
    status_code: 200,
    result: { kind: 'vessel', id: 'v1', record_revision: '8' },
  });
  await renderApp(
    <RunScalePanel runId={runId} dataRevision="3" catalogFingerprint={'a'.repeat(64)} canEdit />
  );
  await user.click(await screen.findByText('Equipment scale'));
  await user.click(await screen.findByRole('button', { name: 'Review vessel' }));
  await user.type(await screen.findByLabelText('Power number'), '5');
  await user.selectOptions(screen.getByLabelText('Source'), 'vendor_sheet');
  await user.type(screen.getByLabelText('Power number reference'), 'Sheet 3');
  await user.click(screen.getByRole('button', { name: 'Update vessel for all linked runs' }));
  const [request] = api.requestsTo('put', '/api/vessels/{vessel_id}');
  expect(request.headers.get('If-Match')).toBe('"vessel:v1:7"');
  expect(request.body).toMatchObject({
    power_number: 5,
    power_number_origin: 'vendor_sheet',
    power_number_reference: 'Sheet 3',
    max_agitation_rpm: 1300,
  });
});
