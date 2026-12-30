import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { inspectionOf, previewOf } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  profileMatch,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { PreviewSeries, SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import type { components } from '@/lib/api/generated/openapi';
import {
  createdProfiles,
  PREVIEW,
  previewed,
  proposedRevisions,
  REVISIONS,
} from '../../__tests__/upload-api';
import { LayoutRefusalAlert } from '../layout-review-preview';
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

const HEADER = ['Time (h)', 'Glucose', 'Feed glucose', 'DO'];
const LAYOUT = { target: 'timeseries', header: { find: HEADER } };
const UNPINNED = { metric_fingerprint: null, unit_fingerprint: null };
const EDITED = { action: 'metric' as const, metric_id: GLUCOSE.id, unit_id: MILLIGRAMS.id };
const KEPT = { ...EDITED, unit_id: GRAMS.id, ...UNPINNED };
const RESOLVED = {
  candidates: null,
  confidence: 1,
  method: 'exact',
  unit_resolution: 'resolved',
} as const;
const AIRFLOW = '55555555-5555-4555-8555-555555555555';
const AIRFLOW_SETPOINT = '66666666-6666-4666-8666-666666666666';
const NORMAL_LITERS = '77777777-7777-4777-8777-777777777777';
const REFUSED = 'The file is refused under these answers.';
const UNMATCHED = 'No column matched a metric in the catalogue.';

type Rule = {
  action: string;
  metric_id?: string;
  unit_id?: string;
  reason?: components['schemas']['IgnoreRule']['reason'];
};
type RuleBody = { channels: Record<string, Rule> };

let api: ApiFetchStub;

beforeEach(() => {
  api = stubReviewApi();
  api.on(
    'get',
    METRIC,
    metricFixture(GLUCOSE.code, GLUCOSE.name, { id: GLUCOSE.id, default_unit_id: GRAMS.id })
  );
  api.on('get', '/api/units', CONCENTRATIONS);
});

function series(
  channel: string,
  column: number,
  stated: string,
  bound: typeof GRAMS | null
): PreviewSeries {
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
      ...RESOLVED,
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
function answer(analytes: string[], others: PreviewSeries[] = []) {
  api.on('post', PREVIEW, ({ body }) => {
    const { channels } = body as RuleBody;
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
    return previewOf({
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
    });
  });
}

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

async function openRules(matches: SourceProfileMatch[], header = HEADER) {
  serveInspection(
    api,
    inspectionOf({
      sample: [{ row: 1, cells: header }],
      proposal: { evidence: {}, fields: { 'header.find': header }, questions: [] },
      matches,
    })
  );
  openReview('reader.csv');
  return userEvent.setup();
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
  expect(api.lastRequest('post', REVISIONS).pathParams).toEqual({ profile_id: PROFILE_ID });
  expect(proposedRevisions(api)).toEqual([expect.objectContaining({ layout, channels })]);
}

const FIXES = [
  ['picking the stated unit', 'Unit for Glucose', /^mg\/L/, { unit_id: MILLIGRAMS.id }],
  ['ignoring the channel', 'Reading of Glucose', /^Ignore: setpoint/, { reason: 'setpoint' }],
] as const;

it.each(FIXES)(
  'keeps a contradicted unit pick editable and approves after %s',
  async (_, control, option, fixed) => {
    answer(['Glucose', 'Feed glucose']);
    const user = await openRules([]);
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
    expect(createdProfiles(api)[0].channels).toEqual(
      expect.objectContaining({ Glucose: expect.objectContaining(fixed) })
    );
  }
);

it('opens a known channel whose profile rule the file contradicts and extends the profile', async () => {
  answer(['Glucose'], [series('DO', 3, '%', null)]);
  const user = await openRules(extending({ Glucose: KEPT }));

  await expectRefusedWithControls('Glucose');
  expect(screen.getByRole('combobox', { name: 'Reading of DO' })).toBeVisible();
  expect(previewed(api)[0].channels).toEqual({ Glucose: KEPT });

  await pick(user, 'Unit for Glucose', /^mg\/L/);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  await user.click(approveButton());

  await expectProposed({ Glucose: EDITED });
});

it('keeps the rule controls when ignoring a contradicted channel leaves no metric', async () => {
  answer(['Glucose'], [series('DO', 3, '%', null)]);
  const user = await openRules(extending({ Glucose: KEPT }));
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
  const user = await openRules(extending({ Glucose: KEPT, 'Feed glucose': KEPT }));

  await expectRefusedWithControls('Feed glucose');
  expect(screen.getByRole('combobox', { name: 'Unit for Glucose' })).toHaveTextContent('g/L');

  await pick(user, 'Unit for Feed glucose', /^mg\/L/);
  await expectRefusedWithControls('Glucose');
  await pick(user, 'Unit for Glucose', /^mg\/L/);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(screen.getByRole('combobox', { name: 'Unit for Glucose' })).toHaveTextContent('mg/L');
  await user.click(approveButton());

  await expectProposed({ Glucose: EDITED, 'Feed glucose': EDITED });
});

it.each(['assigning a setpoint metric', 'ignoring the channel'] as const)(
  'extends a profile with a legacy setpoint rule after %s',
  async (repair) => {
    const channel = 'Air Flow SP (NL/min 0°C 1 atm)';
    const header = ['Time (h)', 'Glucose', channel, 'DO'];
    const layout = { ...LAYOUT, header: { find: header } };
    const measured: typeof KEPT = {
      action: 'metric',
      metric_id: AIRFLOW,
      unit_id: NORMAL_LITERS,
      ...UNPINNED,
    };
    const setpoint = metricFixture('airflow_setpoint', 'Air flow setpoint', {
      id: AIRFLOW_SETPOINT,
      default_unit_id: NORMAL_LITERS,
    });
    const liters = unitFixture({
      id: NORMAL_LITERS,
      symbol: 'NL/min 0°C 1 atm',
      name: 'NL/min 0°C 1 atm',
      unit_type: 'molar_flow',
      base_unit_id: null,
    });
    const message = `Column '${channel}' is a setpoint and requires a setpoint metric.`;
    api.on('get', '/api/metrics', { metrics: [setpoint], total: 1, limit: 100, offset: 0 });
    api.on('get', METRIC, setpoint);
    api.on('get', '/api/units', [...CONCENTRATIONS, liters]);
    api.on('post', PREVIEW, ({ body }) => {
      const rule = (body as RuleBody).channels[channel];
      const mismatched = rule?.metric_id === AIRFLOW;
      return previewOf({
        preview_digest: PREVIEW_DIGEST,
        series: [
          series('Glucose', 1, 'g/L', GRAMS),
          {
            ...series(channel, 2, liters.symbol, null),
            binding:
              rule?.metric_id === AIRFLOW_SETPOINT
                ? {
                    ...RESOLVED,
                    metric: { id: setpoint.id, code: setpoint.code, name: setpoint.display_name },
                    unit: { id: liters.id, symbol: liters.symbol },
                  }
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
      });
    });
    const user = await openRules(extending({ Glucose: KEPT, [channel]: measured }, layout), header);

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(approveButton()).toBeDisabled();
    expect(screen.getByRole('combobox', { name: `Reading of ${channel}` })).toBeEnabled();
    expect(screen.queryByRole('combobox', { name: 'Reading of Glucose' })).toBeNull();

    let fixed: Rule;
    if (repair === 'assigning a setpoint metric') {
      await user.click(screen.getByRole('button', { name: `Metric for ${channel}` }));
      await user.click(await screen.findByRole('option', { name: /^Air flow setpoint/ }));
      await pick(user, `Unit for ${channel}`, /^NL\/min/);
      fixed = { action: 'metric', metric_id: AIRFLOW_SETPOINT, unit_id: NORMAL_LITERS };
    } else {
      await pick(user, `Reading of ${channel}`, /^Ignore: setpoint/);
      fixed = { action: 'ignore', reason: 'setpoint' };
    }

    await waitFor(() => expect(approveButton()).toBeEnabled());
    await user.click(approveButton());
    await expectProposed({ Glucose: KEPT, [channel]: fixed }, layout);
  }
);
