import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { apiClient } from '@/lib/api/client';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  previewOf,
  STAGED_ID,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { unitsAPI } from '@/lib/api/endpoints/units';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../file-upload';

const review = vi.fn<typeof fetch>();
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
} satisfies Awaited<ReturnType<typeof sourceFilesAPI.specifiedSchema>>;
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
} satisfies Awaited<ReturnType<typeof sourceFilesAPI.specifiedSchema>>;

beforeEach(() => {
  review.mockReset();
  vi.stubGlobal('fetch', review);
  apiClient.setActiveWorkspace('workspace');
  vi.spyOn(apiClient, 'get').mockResolvedValue({ timezone: 'Europe/Paris' });
  vi.spyOn(unitsAPI, 'list').mockResolvedValue([]);
  vi.spyOn(uploadAPI, 'limits').mockResolvedValue({
    accepted_extensions: ['.csv'],
    accepted_media_types: ['text/csv'],
    specified_schema_extensions: ['.csv', '.xlsx'],
    assay_readers: [],
    layout_profile_extensions: ['.csv', '.xlsx'],
    layout_profile_max_bytes: 1024,
    layout_profile_media_types: [],
    max_file_size_bytes: 1024,
    station_extensions: [],
  });
  vi.spyOn(uploadAPI, 'inferFileKind').mockResolvedValue({ file_kind: 'timeseries' });
  vi.spyOn(uploadAPI, 'plain').mockReturnValue(new Promise(() => undefined));
  vi.spyOn(sourceFilesAPI, 'stage').mockResolvedValue(stagedReceipt());
});

afterEach(() => {
  apiClient.setActiveWorkspace(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const upload = () => screen.getByRole('button', { name: 'Upload' });
const request = () => JSON.parse(review.mock.lastCall?.[1]?.body as string);
const correction = () => screen.findByRole('button', { name: 'Did you mean Temperature [°C]?' });

async function select(...names: string[]) {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TestAuthProvider auth={{ scopeKey: 'user:workspace' }}>
        <FileUpload scopeKey="user:workspace" />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  fireEvent.change(screen.getByLabelText('Browse for files'), {
    target: { files: names.map((name) => new File(['data'], name)) },
  });
  const option = await screen.findByRole('option', { name: 'Specified schema' });
  expect(option).toHaveProperty('selected', false);
  expect(sourceFilesAPI.stage).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole('combobox', { name: 'Read file as' }), {
    target: { value: 'specified_schema' },
  });
}

it('requires confirmation and uploads the reviewed time series with its exact bindings', async () => {
  review.mockResolvedValueOnce(jsonResponse(typo)).mockResolvedValueOnce(jsonResponse(corrected));
  await select('export.csv');
  const confirm = await correction();
  expect(confirm).toHaveAccessibleDescription('Temprature [°C]');
  expect(upload()).toBeDisabled();
  const [url, init] = review.mock.calls[0];
  expect(url).toContain(`/api/source-files/${STAGED_ID}/specified-schema`);
  expect(init?.method).toBe('POST');
  expect(new Headers(init?.headers).get('X-Workspace-ID')).toBe('workspace');
  expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
  expect(request()).toEqual({ sheet: null, timezone: 'Europe/Paris', corrections: {} });
  fireEvent.click(confirm);
  expect(upload()).toBeDisabled();
  const readings = within(await screen.findByRole('region', { name: 'Readings' }));
  expect(readings.getByText('Temperature')).toBeVisible();
  expect(readings.getByText('25.1 °C')).toBeVisible();
  expect(request()).toEqual({
    sheet: null,
    timezone: 'Europe/Paris',
    corrections: { 'Temprature [°C]': 'Temperature [°C]' },
  });
  fireEvent.click(upload());
  const [body] = vi.mocked(uploadAPI.plain).mock.calls[0];
  expect(body.get('staged_file_id')).toBe(STAGED_ID);
  expect(body.get('file_kind')).toBe('timeseries');
  expect(body.get('timezone')).toBe('Europe/Paris');
  expect(JSON.parse(body.get('specified_schema') as string)).toEqual(corrected.upload);
  expect(sourceFilesAPI.stage).toHaveBeenCalledTimes(1);
});

it('removes the preview and rechecks the original header on undo', async () => {
  review
    .mockResolvedValueOnce(jsonResponse(typo))
    .mockResolvedValueOnce(jsonResponse(corrected))
    .mockResolvedValueOnce(jsonResponse(typo));
  await select('run.csv');
  fireEvent.click(await correction());
  await waitFor(() => expect(upload()).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Undo correction for Temprature [°C]' }));
  expect(upload()).toBeDisabled();
  await correction();
  expect(screen.queryByRole('region', { name: 'Readings' })).toBeNull();
  expect(request().corrections).toEqual({});
});

it('leaves a header without a unique correction unresolved', async () => {
  review.mockResolvedValueOnce(
    jsonResponse({
      ...typo,
      columns: [{ header: 'Gas [L]', matched: false, suggestion: null }],
    })
  );
  await select('export.csv');
  expect(await screen.findByText('Gas [L]')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Did you mean/ })).toBeNull();
  expect(upload()).toBeDisabled();
});

it('requires a sheet and discards corrections when the sheet changes', async () => {
  const sheets = ['Vessel A', 'Vessel B'];
  review
    .mockResolvedValueOnce(jsonResponse({ ...typo, sheets, columns: [], problem: null }))
    .mockResolvedValueOnce(jsonResponse({ ...typo, sheets, sheet: 'Vessel A' }))
    .mockResolvedValueOnce(
      jsonResponse({
        ...corrected,
        sheets,
        sheet: 'Vessel A',
        upload: { ...corrected.upload, sheet: 'Vessel A' },
      })
    )
    .mockResolvedValueOnce(jsonResponse({ ...typo, sheets, sheet: 'Vessel B' }));
  await select('export.xlsx');
  const sheet = await screen.findByRole('combobox', { name: 'Sheet' });
  expect(sheet).toHaveValue('');
  expect(upload()).toBeDisabled();
  fireEvent.change(sheet, { target: { value: 'Vessel A' } });
  fireEvent.click(await correction());
  await waitFor(() => expect(upload()).toBeEnabled());
  fireEvent.change(sheet, { target: { value: 'Vessel B' } });
  expect(upload()).toBeDisabled();
  await correction();
  expect(request()).toEqual({ sheet: 'Vessel B', timezone: 'Europe/Paris', corrections: {} });
  expect(sourceFilesAPI.stage).toHaveBeenCalledTimes(1);
});

it('ignores a late preview for the previous timezone and shows the cell refusal', async () => {
  const pending = Promise.withResolvers<Response>();
  const refusal = { code: 'time_invalid', message: 'Invalid time', context: { row: 5 } };
  review
    .mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce(
      jsonResponse({ ...corrected, preview: previewOf({ refusal }), upload: null })
    );
  await select('run.csv');
  await waitFor(() => expect(review).toHaveBeenCalledTimes(1));
  fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
    target: { value: 'Asia/Tokyo' },
  });
  await screen.findByText('Invalid time');
  await act(async () => pending.resolve(jsonResponse(corrected)));
  expect(request().timezone).toBe('Asia/Tokyo');
  expect(screen.getByRole('alert')).toHaveTextContent('Row5');
  expect(upload()).toBeDisabled();
});

it('requires a fresh preview when the reviewed bindings have changed', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  review.mockResolvedValueOnce(jsonResponse(corrected)).mockResolvedValueOnce(jsonResponse(typo));
  vi.mocked(uploadAPI.plain).mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'preview_digest_mismatch' } })
  );
  await select('run.csv');
  await waitFor(() => expect(upload()).toBeEnabled());
  fireEvent.click(upload());
  fireEvent.click(await screen.findByRole('button', { name: 'Refresh preview' }));
  await correction();
  expect(upload()).toBeDisabled();
  expect(sourceFilesAPI.stage).toHaveBeenCalledTimes(1);
});

it('requires one source file before staging', async () => {
  await select('run.csv', 'second.csv');
  expect(upload()).toHaveAccessibleDescription('Select one file for a specified schema.');
  expect(upload()).toBeDisabled();
  expect(sourceFilesAPI.stage).not.toHaveBeenCalled();
});

it('shows a catalog header without changing the file or accepting a correction', async () => {
  vi.spyOn(metricsAPI, 'list').mockResolvedValue({
    metrics: [metricFixture('lactate_conc', 'Lactate concentration', { default_unit_id: 'grams' })],
    total: 1,
  });
  vi.mocked(unitsAPI.list).mockResolvedValue([
    unitFixture({
      id: 'grams',
      name: 'Grams per liter',
      symbol: 'g/L',
      unit_type: 'mass',
      base_unit_id: null,
    }),
  ]);
  review.mockResolvedValueOnce(jsonResponse(typo));
  await select('export.csv');
  await correction();
  fireEvent.click(screen.getByText('Header format'));
  fireEvent.click(await screen.findByRole('button', { name: 'Look up a column header' }));
  fireEvent.click(await screen.findByText('Lactate concentration'));
  expect(await screen.findByText('lactate_conc [g/L]')).toBeVisible();
  expect(upload()).toBeDisabled();
  expect(review).toHaveBeenCalledTimes(1);
});
