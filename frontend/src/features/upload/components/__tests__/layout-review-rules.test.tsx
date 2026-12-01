import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  inspectionOf,
  previewOf,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  answerProfileCommands,
  PREVIEW_DIGEST,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { components } from '@/lib/api/generated/openapi';
import { LayoutReview } from '../layout-review';

const api = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  revision: vi.fn(),
}));
vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: profiles,
}));
const catalogue = vi.hoisted(() => ({ metrics: vi.fn(), metric: vi.fn(), units: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: catalogue.metrics, get: catalogue.metric } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({ unitsAPI: { list: catalogue.units } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/units')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const STAGED = '11111111-1111-4111-8111-111111111111';
const GLUCOSE = { id: '88888888-8888-4888-8888-888888888888', code: 'glucose', name: 'Glucose' };
const GRAMS = '22222222-2222-4222-8222-222222222222';
const MILLIGRAMS = '33333333-3333-4333-8333-333333333333';
const PERCENT = '44444444-4444-4444-8444-444444444444';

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

const onUpload = vi.fn();
const approveButton = () => screen.getByRole('button', { name: 'Approve' });
const lastChannels = () => api.preview.mock.calls.at(-1)?.[1].channels;

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  api.inspect.mockResolvedValue(inspection);
  api.preview.mockImplementation(
    (
      _id: string,
      body: { channels: Record<string, { reason?: components['schemas']['IgnoreRule']['reason'] }> }
    ) => Promise.resolve(readings(body.channels.GLC?.reason ?? null))
  );
  answerProfileCommands(profiles);
  catalogue.metrics.mockResolvedValue({ metrics: [], total: 0 });
  catalogue.metric.mockResolvedValue(
    metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id, default_unit_id: GRAMS })
  );
  catalogue.units.mockResolvedValue(UNITS);
});

const UNITS = [
  { id: GRAMS, symbol: 'g/L', name: 'grams per liter', unit_type: 'mass', base_unit_id: null },
  {
    id: MILLIGRAMS,
    symbol: 'mg/L',
    name: 'milligrams per liter',
    unit_type: 'mass',
    base_unit_id: GRAMS,
  },
  { id: PERCENT, symbol: '%', name: 'percent', unit_type: 'dimensionless', base_unit_id: null },
];

function boundToGrams() {
  const shown = readings();
  return {
    ...shown,
    series: [
      { ...shown.series[0], binding: { metric: GLUCOSE, unit: { id: GRAMS, symbol: 'g/L' } } },
    ],
  };
}

function renderReview() {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReview
        file={new File(['Time (h),GLC'], 'glucose.csv')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onUpload={onUpload}
      />
    </QueryClientProvider>
  );
  return user;
}

async function openReview() {
  const user = renderReview();
  await user.click(screen.getByRole('button', { name: 'Review layout' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  return user;
}

it('holds Approve on the unit a preview binds until the unit is shown', async () => {
  let listUnits: (units: typeof UNITS) => void = () => {};
  catalogue.units.mockReturnValue(new Promise((resolve) => (listUnits = resolve)));
  api.preview.mockResolvedValue(boundToGrams());
  const user = renderReview();
  await user.click(screen.getByRole('button', { name: 'Review layout' }));

  await waitFor(() =>
    expect(approveButton()).toHaveAccessibleDescription('Choose a unit for “GLC”.')
  );
  expect(approveButton()).toBeDisabled();

  listUnits(UNITS);

  expect(await screen.findByRole('combobox', { name: 'Unit for GLC' })).toHaveTextContent('g/L');
  await waitFor(() => expect(approveButton()).toBeEnabled());
});

it('offers every unit for a metric with no canonical unit and approves under the one chosen', async () => {
  catalogue.metric.mockResolvedValue(metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id }));
  const user = await openReview();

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
  await waitFor(() => expect(lastChannels()).toEqual({ GLC: rule }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(profiles.create.mock.calls[0][0].channels).toEqual({ GLC: rule });
});

it('ignores a channel for its reason and approves the profile with that rule', async () => {
  const user = await openReview();

  await user.click(screen.getByRole('combobox', { name: 'Reading of GLC' }));
  await user.click(await screen.findByRole('option', { name: 'Ignore: setpoint' }));

  await waitFor(() =>
    expect(lastChannels()).toEqual({ GLC: { action: 'ignore', reason: 'setpoint' } })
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
  expect(profiles.create.mock.calls[0][0].channels).toEqual({
    GLC: { action: 'ignore', reason: 'setpoint' },
  });
});

it('holds Approve on a suggested metric until its unit is chosen, then reads under both', async () => {
  const user = await openReview();
  expect(lastChannels()).toEqual({});

  await user.click(screen.getByRole('button', { name: 'Glucose' }));

  expect(approveButton()).toHaveAccessibleDescription('Choose a unit for “GLC”.');
  await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));
  await user.click(await screen.findByRole('option', { name: /^mg\/L/ }));

  const rule = { action: 'metric', metric_id: GLUCOSE.id, unit_id: MILLIGRAMS };
  await waitFor(() => expect(lastChannels()).toEqual({ GLC: rule }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await waitFor(() => expect(onUpload).toHaveBeenCalled());
  expect(profiles.create.mock.calls[0][0].channels).toEqual({ GLC: rule });
});
