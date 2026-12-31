import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredBody, inTurn, refusal } from '@/__tests__/fetch-stub';
import { apiClient } from '@/lib/api/client';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { previewOf, STAGED_ID } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { components } from '@/lib/api/generated/openapi';
import {
  SPECIFIED_SCHEMA,
  settle,
  stagedFiles,
  stubUploadApi,
  TIMEZONE,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { press, readAs, renderUpload, selectFiles, uploadButton } from './file-upload-harness';

type Review = components['schemas']['SpecifiedSchemaReview'];

const header = 'Temprature [°C]';
const suggestion = 'Temperature [°C]';
const corrections = { [header]: suggestion };
const metric = {
  id: '55555555-5555-4555-8555-555555555555',
  code: 'temperature',
  name: 'Temperature',
};
const unit = { id: '22222222-2222-4222-8222-222222222222', symbol: '°C' };
const typo = {
  sheets: [],
  sheet: null,
  problem: 'Check the marked column names and units.',
  columns: [{ header, matched: false, suggestion }],
  preview: null,
  upload: null,
} satisfies Review;
const corrected = {
  ...typo,
  problem: null,
  columns: [{ header, matched: true, suggestion: null }],
  preview: previewOf({
    series: [
      {
        channel: header,
        column_position: 1,
        record_count: 2,
        unit_symbol: '°C',
        first: { row: 2, time_hours: 0, ts_utc: null, value_raw: '25.1', value: 25.1 },
        last: { row: 3, time_hours: 1, ts_utc: null, value_raw: '26.3', value: 26.3 },
        binding: {
          metric,
          unit,
          confidence: 1,
          method: 'rule',
          candidates: null,
          unit_resolution: 'resolved',
        },
        ignore_reason: null,
        withheld: null,
      },
    ],
  }),
  upload: {
    sheet: null,
    corrections,
    preview_digest: 'd'.repeat(64),
    header: ['Time [h]', header],
    channels: {
      [header]: {
        action: 'metric',
        metric_id: metric.id,
        unit_id: unit.id,
        metric_fingerprint: 'a'.repeat(64),
        unit_fingerprint: 'b'.repeat(64),
      },
    },
  },
} satisfies Review;

let api: ApiFetchStub;

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  apiClient.setActiveWorkspace('workspace');
  api = stubUploadApi();
  api.on('get', TIMEZONE, { timezone: 'Europe/Paris' });
});

afterEach(() => apiClient.setActiveWorkspace(null));

const request = () => api.lastRequest('post', SPECIFIED_SCHEMA).body;
const correction = () => screen.findByRole('button', { name: 'Did you mean Temperature [°C]?' });

async function select(...names: string[]) {
  await renderUpload();
  await selectFiles(...names);
  const option = await screen.findByRole('option', { name: 'Specified schema' });
  expect(option).toHaveProperty('selected', false);
  expect(stagedFiles(api)).toEqual([]);
  fireEvent.change(readAs(), {
    target: { value: 'specified_schema' },
  });
}

it('requires confirmation and uploads the reviewed time series with its exact bindings', async () => {
  api.on('post', SPECIFIED_SCHEMA, inTurn<Review>(typo, corrected));
  await select('export.csv');
  const confirm = await correction();
  expect(confirm).toHaveAccessibleDescription('Temprature [°C]');
  expect(uploadButton()).toBeDisabled();
  const reviewed = api.lastRequest('post', SPECIFIED_SCHEMA);
  expect(reviewed.pathParams).toEqual({ source_file_id: STAGED_ID });
  expect(reviewed.headers.get('X-Workspace-ID')).toBe('workspace');
  expect(reviewed.headers.get('Content-Type')).toBe('application/json');
  expect(request()).toEqual({ sheet: null, timezone: 'Europe/Paris', corrections: {} });
  fireEvent.click(confirm);
  expect(uploadButton()).toBeDisabled();
  const readings = within(await screen.findByRole('region', { name: 'Readings' }));
  expect(readings.getByText('Temperature')).toBeVisible();
  expect(readings.getByText('25.1 °C')).toBeVisible();
  expect(request()).toEqual({
    sheet: null,
    timezone: 'Europe/Paris',
    corrections: { 'Temprature [°C]': 'Temperature [°C]' },
  });
  await press('Upload');
  const [body] = uploads(api);
  expect(body.get('staged_file_id')).toBe(STAGED_ID);
  expect(body.get('file_kind')).toBe('timeseries');
  expect(body.get('timezone')).toBe('Europe/Paris');
  expect(JSON.parse(body.get('specified_schema') as string)).toEqual(corrected.upload);
  expect(stagedFiles(api)).toHaveLength(1);
});

it('removes the preview and rechecks the original header on undo', async () => {
  api.on('post', SPECIFIED_SCHEMA, inTurn<Review>(typo, corrected, typo));
  await select('run.csv');
  fireEvent.click(await correction());
  await waitFor(() => expect(uploadButton()).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Undo correction for Temprature [°C]' }));
  expect(uploadButton()).toBeDisabled();
  await correction();
  expect(screen.queryByRole('region', { name: 'Readings' })).toBeNull();
  expect(request()).toMatchObject({ corrections: {} });
});

it('leaves a header without a unique correction unresolved', async () => {
  api.on('post', SPECIFIED_SCHEMA, {
    ...typo,
    columns: [{ header: 'Gas [L]', matched: false, suggestion: null }],
  });
  await select('export.csv');
  expect(await screen.findByText('Gas [L]')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Did you mean/ })).toBeNull();
  expect(uploadButton()).toBeDisabled();
});

it('requires a sheet and discards corrections when the sheet changes', async () => {
  const sheets = ['Vessel A', 'Vessel B'];
  api.on(
    'post',
    SPECIFIED_SCHEMA,
    inTurn<Review>(
      { ...typo, sheets, columns: [], problem: null },
      { ...typo, sheets, sheet: 'Vessel A' },
      {
        ...corrected,
        sheets,
        sheet: 'Vessel A',
        upload: { ...corrected.upload, sheet: 'Vessel A' },
      },
      { ...typo, sheets, sheet: 'Vessel B' }
    )
  );
  await select('export.xlsx');
  const sheet = await screen.findByRole('combobox', { name: 'Sheet' });
  expect(sheet).toHaveValue('');
  expect(uploadButton()).toBeDisabled();
  fireEvent.change(sheet, { target: { value: 'Vessel A' } });
  fireEvent.click(await correction());
  await waitFor(() => expect(uploadButton()).toBeEnabled());
  fireEvent.change(sheet, { target: { value: 'Vessel B' } });
  expect(uploadButton()).toBeDisabled();
  await correction();
  expect(request()).toEqual({ sheet: 'Vessel B', timezone: 'Europe/Paris', corrections: {} });
  expect(stagedFiles(api)).toHaveLength(1);
});

it('ignores a late preview for the previous timezone and shows the cell refusal', async () => {
  const pending = deferredBody<Review>();
  const invalid = { code: 'time_invalid', message: 'Invalid time', context: { row: 5 } };
  api.on(
    'post',
    SPECIFIED_SCHEMA,
    inTurn<Review>(pending.response, {
      ...corrected,
      preview: previewOf({ refusal: invalid }),
      upload: null,
    })
  );
  await select('run.csv');
  await waitFor(() => expect(api.requestsTo('post', SPECIFIED_SCHEMA)).toHaveLength(1));
  fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
    target: { value: 'Asia/Tokyo' },
  });
  await screen.findByText('Invalid time');
  pending.resolve(corrected);
  await settle();
  expect(request()).toMatchObject({ timezone: 'Asia/Tokyo' });
  expect(screen.getByRole('alert')).toHaveTextContent('Row5');
  expect(uploadButton()).toBeDisabled();
});

it('requires a fresh preview when the reviewed bindings have changed', async () => {
  api.on('post', SPECIFIED_SCHEMA, inTurn<Review>(corrected, typo));
  api.on('post', UPLOAD, refusal(409, { code: 'preview_digest_mismatch' }));
  await select('run.csv');
  await waitFor(() => expect(uploadButton()).toBeEnabled());
  fireEvent.click(uploadButton());
  fireEvent.click(await screen.findByRole('button', { name: 'Refresh preview' }));
  await correction();
  expect(uploadButton()).toBeDisabled();
  expect(stagedFiles(api)).toHaveLength(1);
});

it('requires one source file before staging', async () => {
  await select('run.csv', 'second.csv');
  const upload = await screen.findByRole('button', { name: 'Upload' });
  expect(upload).toHaveAccessibleDescription('Select one file for a specified schema.');
  expect(upload).toBeDisabled();
  expect(stagedFiles(api)).toEqual([]);
});

it('shows a catalog header without changing the file or accepting a correction', async () => {
  api.on('get', '/api/metrics', {
    metrics: [metricFixture('lactate_conc', 'Lactate concentration', { default_unit_id: 'grams' })],
    total: 1,
    limit: 100,
    offset: 0,
  });
  api.on('get', '/api/units', [
    unitFixture({
      id: 'grams',
      name: 'Grams per liter',
      symbol: 'g/L',
      unit_type: 'mass',
      base_unit_id: null,
    }),
  ]);
  api.on('post', SPECIFIED_SCHEMA, typo);
  await select('export.csv');
  await correction();
  fireEvent.click(screen.getByText('Header format'));
  fireEvent.click(await screen.findByRole('button', { name: 'Look up a column header' }));
  fireEvent.click(await screen.findByText('Lactate concentration'));
  expect(await screen.findByText('lactate_conc [g/L]')).toBeVisible();
  expect(uploadButton()).toBeDisabled();
  expect(api.requestsTo('post', SPECIFIED_SCHEMA)).toHaveLength(1);
});
