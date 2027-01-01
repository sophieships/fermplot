import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, deferredReply } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { inspectionOf, previewOf } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { PREVIEW_DIGEST } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceFilePreview } from '@/lib/api/endpoints/source-files';
import type { components } from '@/lib/api/generated/openapi';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { createdProfiles, type LayoutBody, PREVIEW, previewed } from '../../__tests__/upload-api';
import { useRulePreview } from '../../hooks/use-rule-preview';
import {
  CONCENTRATIONS,
  GLUCOSE,
  GRAMS,
  METRIC,
  MILLIGRAMS,
  STAGED,
} from './layout-review-fixtures';
import {
  approveButton,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

const PERCENT = '44444444-4444-4444-8444-444444444444';
const UNITS = [
  ...CONCENTRATIONS,
  unitFixture({
    id: PERCENT,
    symbol: '%',
    name: 'percent',
    unit_type: 'dimensionless',
    base_unit_id: null,
  }),
];
const CELSIUS = { id: '22222222-2222-4222-8222-222222222222', symbol: 'C' };
const TEMPERATURE = {
  id: '33333333-3333-4333-8333-333333333333',
  code: 'temperature',
  name: 'Temperature',
};
const CHANNEL = 'Qzx widget';

function sheet(name: string): LayoutFields {
  return {
    container: { kind: 'workbook', sheet: name, header_rows: 1 },
    header: { find: ['Time (h)', CHANNEL] },
  };
}

const inspection = inspectionOf({
  sample: [
    { row: 1, cells: ['Time (h)', 'GLC'] },
    { row: 2, cells: ['0', '4.1'] },
    { row: 3, cells: ['1', '3.9'] },
  ],
  proposal: { evidence: {}, fields: { 'header.find': ['Time (h)', 'GLC'] }, questions: [] },
  channels: [
    {
      channel: 'GLC',
      column_position: 1,
      candidates: [{ metric: GLUCOSE, score: 0.4, canonical_unit: null }],
    },
  ],
  refusal: null,
  matches: [],
});

function readings(ignored: components['schemas']['SeriesRead']['ignore_reason'] = null) {
  return previewOf({
    preview_digest: PREVIEW_DIGEST,
    series: [
      {
        channel: 'GLC',
        column_position: 1,
        unit_symbol: null,
        record_count: 2,
        first: { row: 2, time_hours: 0, ts_utc: null, value_raw: '4.1', value: 4.1 },
        last: { row: 3, time_hours: 1, ts_utc: null, value_raw: '3.9', value: 3.9 },
        binding: null,
        withheld: null,
        ignore_reason: ignored,
      },
    ],
    accounting: null,
    refusal: null,
  });
}

function glucosePreview(unitResolution: string, unit: typeof GRAMS | null): SourceFilePreview {
  const shown = readings();
  return {
    ...shown,
    series: [
      {
        ...shown.series[0],
        binding: {
          metric: GLUCOSE,
          unit,
          candidates: null,
          confidence: 1,
          method: 'exact',
          unit_resolution: unitResolution,
        },
      },
    ],
  };
}

let api: ApiFetchStub;

beforeEach(() => {
  api = stubReviewApi();
  serveInspection(api, inspection);
  api.on('post', PREVIEW, ({ body }) => {
    const rule = (body as LayoutBody).channels.GLC;
    return readings(rule?.action === 'ignore' ? rule.reason : null);
  });
  api.on(
    'get',
    METRIC,
    metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id, default_unit_id: GRAMS.id })
  );
  api.on('get', '/api/units', UNITS);
});

async function openGlucose() {
  openReview('glucose.csv');
  await waitFor(() => expect(approveButton()).toBeEnabled());
  return userEvent.setup();
}

it('asks once for a metric when a separate unit conflicts with the label', async () => {
  const shown = readings();
  api.on('post', PREVIEW, {
    ...shown,
    series: [
      {
        ...shown.series[0],
        unit_symbol: '°C',
        binding: {
          confidence: 100,
          unit_resolution: 'resolved',
          metric: null,
          method: 'unresolved',
          unit: CELSIUS,
          candidates: ['glucose'],
        },
      },
    ],
  });
  await openGlucose();
  const region = within(screen.getByRole('region', { name: 'Readings' }));
  expect(region.getByText('Which metric fits GLC [°C]? Glucose')).toBeVisible();
});

it.each([
  ['absent', null, null],
  ['absent_default', GRAMS, null],
  ['explicit_unresolved', null, 'unknown'],
] as const)('keeps %s readings without saving a unit rule', async (resolution, unit, symbol) => {
  const shown = glucosePreview(resolution, unit);
  shown.series[0].unit_symbol = symbol;
  shown.series[0].withheld = symbol ? 'reported_unit_unresolved' : 'reported_unit_missing';
  api.on('post', PREVIEW, shown);
  const user = await openGlucose();

  expect(await screen.findByRole('combobox', { name: 'Unit for GLC' })).toHaveTextContent(
    'Set unit'
  );
  expect(screen.getByText(/^Excluded from calculations/)).toBeVisible();
  expect(previewed(api).at(-1)?.channels).toEqual({});
  await user.click(approveButton());

  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(createdProfiles(api)[0].channels).toEqual({});
});

it('holds Approve on the unit a preview binds until the unit is shown', async () => {
  const listed = deferredReply<typeof UNITS>();
  api.on('get', '/api/units', listed.promise);
  api.on('post', PREVIEW, glucosePreview('resolved', GRAMS));
  openReview('glucose.csv');

  await waitFor(() =>
    expect(approveButton()).toHaveAccessibleDescription('Choose a unit for “GLC”.')
  );
  expect(approveButton()).toBeDisabled();

  listed.resolve(UNITS);

  expect(await screen.findByRole('combobox', { name: 'Unit for GLC' })).toHaveTextContent('g/L');
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api).at(-1)?.channels).toEqual({
    GLC: { action: 'metric', metric_id: GLUCOSE.id, unit_id: GRAMS.id },
  });
});

it('offers every unit for a metric with no canonical unit and approves under the one chosen', async () => {
  api.on('get', METRIC, metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id }));
  const user = await openGlucose();

  await user.click(screen.getByRole('button', { name: 'Glucose' }));

  expect(approveButton()).toHaveAccessibleDescription('Choose a unit for “GLC”.');
  await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));
  expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
    'g/L (grams per liter)',
    'mg/L (milligrams per liter)',
    '% (percent)',
  ]);
  await user.click(screen.getByRole('option', { name: '% (percent)' }));

  const rule = { action: 'metric', metric_id: GLUCOSE.id, unit_id: PERCENT };
  await waitFor(() => expect(previewed(api).at(-1)?.channels).toEqual({ GLC: rule }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(createdProfiles(api)[0].channels).toEqual({ GLC: rule });
});

it('ignores a channel for its reason and approves the profile with that rule', async () => {
  const user = await openGlucose();

  await user.click(screen.getByRole('combobox', { name: 'Reading of GLC' }));
  await user.click(await screen.findByRole('option', { name: 'Ignore: setpoint' }));

  await waitFor(() =>
    expect(previewed(api).at(-1)?.channels).toEqual({
      GLC: { action: 'ignore', reason: 'setpoint' },
    })
  );
  const shown = within(screen.getByRole('region', { name: 'Readings' }));
  expect(await shown.findByText('Ignored: Setpoint')).toBeVisible();
  expect(shown.getByText('4.1')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Metric for GLC' })).not.toBeInTheDocument();
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, expect.any(String), 'timeseries')
  );
  expect(createdProfiles(api)[0].channels).toEqual({
    GLC: { action: 'ignore', reason: 'setpoint' },
  });
});

it('holds Approve on a suggested metric until its unit is chosen, then reads under both', async () => {
  const user = await openGlucose();
  expect(previewed(api).at(-1)?.channels).toEqual({});

  await user.click(screen.getByRole('button', { name: 'Glucose' }));

  expect(approveButton()).toHaveAccessibleDescription('Choose a unit for “GLC”.');
  await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));
  await user.click(await screen.findByRole('option', { name: /^mg\/L/ }));

  const rule = { action: 'metric', metric_id: GLUCOSE.id, unit_id: MILLIGRAMS.id };
  await waitFor(() => expect(previewed(api).at(-1)?.channels).toEqual({ GLC: rule }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(createdProfiles(api)[0].channels).toEqual({ GLC: rule });
});

it('keeps a rule set on one sheet off a same-named column of another', async () => {
  api.on('get', '/api/units', [
    unitFixture({
      ...CELSIUS,
      name: 'degree Celsius',
      unit_type: 'temperature',
      base_unit_id: null,
    }),
  ]);
  api.on(
    'post',
    PREVIEW,
    previewOf({
      preview_digest: 'a'.repeat(64),
      series: [
        {
          channel: CHANNEL,
          column_position: 1,
          unit_symbol: null,
          record_count: 2,
          first: { row: 2, time_hours: 0, ts_utc: null, value_raw: '1.2', value: 1.2 },
          last: { row: 3, time_hours: 1, ts_utc: null, value_raw: '1.6', value: 1.6 },
          binding: null,
          withheld: null,
          ignore_reason: null,
        },
      ],
      accounting: null,
      refusal: {
        code: 'no_columns_matched_metric_catalog',
        message: 'No column matched.',
        context: {},
      },
    })
  );
  const { result, rerender } = renderHook(
    ({ layout }: { layout: LayoutFields }) => useRulePreview(STAGED, layout, 'UTC'),
    { initialProps: { layout: sheet('Temperature (C)') }, wrapper: testQueryWrapper() }
  );
  await waitFor(() => expect(result.current.choices.has(CHANNEL)).toBe(true));

  act(() =>
    result.current.choose(CHANNEL, { action: 'metric', metric: TEMPERATURE, unitId: CELSIUS.id })
  );
  const rule = { action: 'metric', metric_id: TEMPERATURE.id, unit_id: CELSIUS.id };
  await waitFor(() => expect(previewed(api).at(-1)?.channels).toEqual({ [CHANNEL]: rule }));

  rerender({ layout: sheet('Pressure (bar)') });
  await waitFor(() => expect(previewed(api).at(-1)?.channels).toEqual({}));
  expect(result.current.choices.get(CHANNEL)).toEqual({
    action: 'metric',
    metric: null,
    unitId: null,
  });

  rerender({ layout: sheet('Temperature (C)') });
  await waitFor(() => expect(previewed(api).at(-1)?.channels).toEqual({ [CHANNEL]: rule }));
});
