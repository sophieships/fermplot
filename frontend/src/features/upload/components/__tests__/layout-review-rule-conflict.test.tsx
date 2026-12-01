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
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import type { components } from '@/lib/api/generated/openapi';
import { LayoutReview } from '../layout-review';
import { LayoutRefusalAlert } from '../layout-review-preview';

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
const GRAMS = { id: '22222222-2222-4222-8222-222222222222', symbol: 'g/L' };
const MILLIGRAMS = { id: '33333333-3333-4333-8333-333333333333', symbol: 'mg/L' };
const UNITS = [
  { ...GRAMS, name: 'grams per liter', unit_type: 'mass', base_unit_id: null },
  { ...MILLIGRAMS, name: 'milligrams per liter', unit_type: 'mass', base_unit_id: GRAMS.id },
];
const HEADER = ['Time (h)', 'Glucose', 'Feed glucose', 'DO'];
const LAYOUT = { target: 'timeseries', header: { find: HEADER } };
const KEPT: components['schemas']['MetricRule-Input'] = {
  action: 'metric',
  metric_id: GLUCOSE.id,
  unit_id: GRAMS.id,
};
const REFUSED = 'The file is refused under these answers.';
const UNMATCHED = 'No column matched a metric in the catalogue.';

type Unit = typeof GRAMS;
type Rule = {
  action: string;
  metric_id?: string;
  unit_id?: string;
  reason?: components['schemas']['IgnoreRule']['reason'];
};
type Body = { channels: Record<string, Rule> };

function series(channel: string, column: number, stated: string, bound: Unit | null) {
  return {
    channel,
    column_position: column,
    unit_symbol: stated,
    record_count: 2,
    first: { row: 2, time_hours: 0, ts_utc: null, value_raw: '4.1', value: 4.1 },
    last: { row: 3, time_hours: 1, ts_utc: null, value_raw: '3.9', value: 3.9 },
    binding: bound && {
      metric: GLUCOSE,
      unit: bound,
      candidates: null,
      confidence: 1,
      method: 'exact',
      unit_resolution: 'resolved',
    },
    withheld: null,
    ignore_reason: null,
  };
}

/**
 * Previews a file stating mg/L for each analyte: with no rule the resolver binds mg/L. A
 * rule declaring g/L withholds its channel and refuses, naming the first such channel; a
 * file with no channel bound to a metric refuses too. Every channel stays listed.
 */
function answer(analytes: string[], others: components['schemas']['SeriesRead'][] = []) {
  api.preview.mockImplementation((_id: string, { channels }: Body) => {
    const read = analytes.map((channel, index) => {
      const rule = channels[channel];
      const declared = [GRAMS, MILLIGRAMS].find(({ id }) => id === rule?.unit_id) ?? null;
      const bound = rule ? declared : MILLIGRAMS;
      return {
        ...series(channel, index + 1, MILLIGRAMS.symbol, bound),
        withheld: bound?.id === GRAMS.id ? 'layout_unit_conflict' : null,
        ignore_reason: rule?.reason ?? null,
      };
    });
    const [conflict] = read.filter((row) => row.withheld === 'layout_unit_conflict');
    const unmatched = read.every((row) => row.binding === null);
    return Promise.resolve(
      previewOf({
        preview_digest: PREVIEW_DIGEST,
        series: [...read, ...others],
        accounting: null,
        refusal: conflict
          ? {
              code: 'layout_unit_conflict',
              message: `Column '${conflict.channel}': unit 'mg/L' differs from 'g/L'.`,
              context: {
                column: conflict.channel,
                field: 'unit',
                value: 'mg/L',
                metric: 'glucose',
              },
            }
          : unmatched
            ? { code: 'no_columns_matched_metric_catalog', message: UNMATCHED, context: {} }
            : null,
      })
    );
  });
}

const onUpload = vi.fn();
const approveButton = () => screen.getByRole('button', { name: 'Approve' });

it('shows an inadmissible rule unit for a column with no stated unit', () => {
  render(
    <LayoutRefusalAlert
      title="Layout refused"
      refusal={{
        code: 'layout_unit_conflict',
        message: "Column 'Air Flow': the rule declares '%' for airflow_lpm.",
        context: { column: 'Air Flow', declared_unit: '%', reason: 'gas_unit_not_molar_flow' },
      }}
    />
  );

  const alert = within(screen.getByRole('alert'));
  expect(alert.getByText('Air Flow')).toBeVisible();
  expect(alert.getByText('Rule unit')).toBeVisible();
  expect(alert.getByText('%', { exact: true })).toBeVisible();
  expect(alert.queryByText('Cell')).not.toBeInTheDocument();
});

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  answerProfileCommands(profiles);
  catalogue.metrics.mockResolvedValue({ metrics: [], total: 0 });
  catalogue.metric.mockResolvedValue(
    metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id, default_unit_id: GRAMS.id })
  );
  catalogue.units.mockResolvedValue(UNITS);
});

async function openReview(matches: SourceProfileMatch[], header = HEADER) {
  api.inspect.mockResolvedValue(
    inspectionOf({
      sample: [{ row: 1, cells: header }],
      proposal: { evidence: {}, fields: { 'header.find': header }, questions: [] },
      channels: [],
      refusal: null,
      matches,
    })
  );
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReview
        file={new File([header.join(',')], 'reader.csv')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onUpload={onUpload}
      />
    </QueryClientProvider>
  );
  await user.click(screen.getByRole('button', { name: 'Review layout' }));
  return user;
}

function extending(kept: Record<string, typeof KEPT>, layout = LAYOUT) {
  return [
    {
      ...profileMatch('partial', { added: ['DO'], layout, channels: kept }),
      known: Object.keys(kept),
    },
  ];
}

async function pick(user: ReturnType<typeof userEvent.setup>, control: string, option: RegExp) {
  await user.click(screen.getByRole('combobox', { name: control }));
  await user.click(await screen.findByRole('option', { name: option }));
}

async function expectRefusedWithControls(channel: string) {
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent(
      `Column '${channel}': unit 'mg/L' differs from 'g/L'.`
    )
  );
  await waitFor(() => expect(approveButton()).toHaveAccessibleDescription(REFUSED));
  expect(approveButton()).toBeDisabled();
  const shown = within(screen.getByRole('region', { name: 'Readings' }));
  expect(await shown.findByRole('combobox', { name: `Reading of ${channel}` })).toBeEnabled();
  expect(shown.getByRole('combobox', { name: `Unit for ${channel}` })).toHaveTextContent('g/L');
}

async function expectProposed(channels: object, layout = LAYOUT) {
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(profiles.propose).toHaveBeenCalledWith(
    PROFILE_ID,
    expect.objectContaining({ layout, channels }),
    expect.any(String),
    expect.any(String)
  );
}

const FIXES = [
  ['picking the stated unit', 'Unit for Glucose', /^mg\/L/, { unit_id: MILLIGRAMS.id }],
  ['ignoring the channel', 'Reading of Glucose', /^Ignore: setpoint/, { reason: 'setpoint' }],
] as const;

it.each(FIXES)(
  'keeps a contradicted unit pick editable and approves after %s',
  async (_, control, option, fixed) => {
    answer(['Glucose', 'Feed glucose']);
    const user = await openReview([]);
    await waitFor(() => expect(approveButton()).toBeEnabled());

    await pick(user, 'Unit for Glucose', /^g\/L/);
    await expectRefusedWithControls('Glucose');

    await pick(user, control, option);
    await waitFor(() => expect(approveButton()).toBeEnabled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(approveButton());

    await waitFor(() =>
      expect(onUpload).toHaveBeenCalledWith(STAGED, expect.any(String), 'timeseries')
    );
    expect(profiles.create.mock.calls[0][0].channels).toEqual(
      expect.objectContaining({ Glucose: expect.objectContaining(fixed) })
    );
  }
);

it('opens a known channel whose profile rule the file contradicts and extends the profile', async () => {
  answer(['Glucose'], [series('DO', 3, '%', null)]);
  const user = await openReview(extending({ Glucose: KEPT }));

  await expectRefusedWithControls('Glucose');
  expect(screen.getByRole('combobox', { name: 'Reading of DO' })).toBeVisible();
  expect(api.preview.mock.calls[0][1].channels).toEqual({ Glucose: KEPT });

  await pick(user, 'Unit for Glucose', /^mg\/L/);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await expectProposed({ Glucose: { ...KEPT, unit_id: MILLIGRAMS.id } });
});

it('keeps the rule controls when ignoring a contradicted channel leaves no metric', async () => {
  answer(['Glucose'], [series('DO', 3, '%', null)]);
  const user = await openReview(extending({ Glucose: KEPT }));
  await expectRefusedWithControls('Glucose');

  await pick(user, 'Reading of Glucose', /^Ignore: setpoint/);

  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(UNMATCHED));
  expect(approveButton()).toBeDisabled();
  const shown = within(screen.getByRole('region', { name: 'Readings' }));
  expect(shown.getByRole('combobox', { name: 'Reading of Glucose' })).toBeEnabled();
  expect(shown.getByRole('combobox', { name: 'Reading of DO' })).toBeEnabled();
});

it('opens every contradicted known channel, whichever one the refusal names', async () => {
  answer(['Feed glucose', 'Glucose'], [series('DO', 3, '%', null)]);
  const user = await openReview(extending({ Glucose: KEPT, 'Feed glucose': KEPT }));

  await expectRefusedWithControls('Feed glucose');
  expect(screen.getByRole('combobox', { name: 'Unit for Glucose' })).toHaveTextContent('g/L');

  await pick(user, 'Unit for Feed glucose', /^mg\/L/);
  await expectRefusedWithControls('Glucose');
  await pick(user, 'Unit for Glucose', /^mg\/L/);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(screen.getByRole('combobox', { name: 'Unit for Glucose' })).toHaveTextContent('mg/L');
  await user.click(approveButton());

  const fixed = { ...KEPT, unit_id: MILLIGRAMS.id };
  await expectProposed({ Glucose: fixed, 'Feed glucose': fixed });
});

it.each(['assigning a setpoint metric', 'ignoring the channel'] as const)(
  'extends a profile with a legacy setpoint rule after %s',
  async (repair) => {
    const channel = 'Air Flow SP (NL/min 0°C 1 atm)';
    const header = ['Time (h)', 'Glucose', channel, 'DO'];
    const layout = { ...LAYOUT, header: { find: header } };
    const measured: typeof KEPT = {
      action: 'metric',
      metric_id: 'airflow',
      unit_id: 'normal-liters',
    };
    const setpoint = {
      id: 'airflow-setpoint',
      code: 'airflow_setpoint',
      display_name: 'Air flow setpoint',
      default_unit_id: 'normal-liters',
    };
    const liters = {
      id: 'normal-liters',
      symbol: 'NL/min 0°C 1 atm',
      name: 'NL/min 0°C 1 atm',
      unit_type: 'molar_flow',
      base_unit_id: null,
    };
    const message = `Column '${channel}' is a setpoint and requires a setpoint metric.`;
    catalogue.metrics.mockResolvedValue({ metrics: [setpoint], total: 1 });
    catalogue.metric.mockResolvedValue(setpoint);
    catalogue.units.mockResolvedValue([...UNITS, liters]);
    api.preview.mockImplementation(async (_id: string, { channels }: Body) => {
      const rule = channels[channel];
      const mismatched = rule?.metric_id === 'airflow';
      const row = series(channel, 2, liters.symbol, null);
      return {
        schema_version: 1,
        preview_digest: PREVIEW_DIGEST,
        series: [
          series('Glucose', 1, 'g/L', GRAMS),
          {
            ...row,
            binding:
              rule?.metric_id === 'airflow-setpoint'
                ? { metric: { ...setpoint, name: setpoint.display_name }, unit: liters }
                : null,
            withheld: mismatched ? 'channel_rule_setpoint_mismatch' : null,
            ignore_reason: rule?.reason ?? null,
          },
          series('DO', 3, '%', null),
        ],
        accounting: null,
        refusal: mismatched
          ? { code: 'channel_rule_setpoint_mismatch', message, context: { column: channel } }
          : null,
      };
    });
    const user = await openReview(
      extending({ Glucose: KEPT, [channel]: measured }, layout),
      header
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(approveButton()).toBeDisabled();
    expect(screen.getByRole('combobox', { name: `Reading of ${channel}` })).toBeEnabled();
    expect(screen.queryByRole('combobox', { name: 'Reading of Glucose' })).toBeNull();

    let fixed: Rule;
    if (repair === 'assigning a setpoint metric') {
      await user.click(screen.getByRole('button', { name: `Metric for ${channel}` }));
      await user.click(await screen.findByRole('option', { name: /^Air flow setpoint/ }));
      await pick(user, `Unit for ${channel}`, /^NL\/min/);
      fixed = { action: 'metric', metric_id: 'airflow-setpoint', unit_id: 'normal-liters' };
    } else {
      await pick(user, `Reading of ${channel}`, /^Ignore: setpoint/);
      fixed = { action: 'ignore', reason: 'setpoint' };
    }

    await waitFor(() => expect(approveButton()).toBeEnabled());
    await user.click(approveButton());
    await expectProposed({ Glucose: KEPT, [channel]: fixed }, layout);
  }
);
