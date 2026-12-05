import { describe, expect, it } from 'vitest';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { buildMetricPanelOption, PANEL_WIDTH } from '@/components/charts/metric-panel-option';
import type { RunComparisonSeries } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { cohortPanels } from '../lib/compare-cohort';
import {
  assignRunColorSlots,
  assignRunStyles,
  type RunCondition,
  sameRunColorSlots,
} from '../lib/run-color-slots';

const RUN_A = 'run-a';
const RUN_B = 'run-b';
const RUN_C = 'run-c';

describe('assignRunColorSlots', () => {
  it('hands out slots in selection order', () => {
    expect([...assignRunColorSlots(new Map(), [RUN_A, RUN_B, RUN_C])]).toEqual([
      [RUN_A, 0],
      [RUN_B, 1],
      [RUN_C, 2],
    ]);
  });

  it('leaves the surviving runs their colours when one is deselected', () => {
    const three = assignRunColorSlots(new Map(), [RUN_A, RUN_B, RUN_C]);
    const two = assignRunColorSlots(three, [RUN_A, RUN_C]);

    expect(two.get(RUN_A)).toBe(three.get(RUN_A));
    expect(two.get(RUN_C)).toBe(three.get(RUN_C));
    expect(two.has(RUN_B)).toBe(false);
  });

  it('gives the freed slot to the next run selected', () => {
    const three = assignRunColorSlots(new Map(), [RUN_A, RUN_B, RUN_C]);
    const withoutB = assignRunColorSlots(three, [RUN_A, RUN_C]);
    const withD = assignRunColorSlots(withoutB, [RUN_A, RUN_C, 'run-d']);

    expect(withD.get('run-d')).toBe(1);
  });

  it('starts a fresh comparison at the first slot', () => {
    const emptied = assignRunColorSlots(assignRunColorSlots(new Map(), [RUN_A, RUN_B]), []);

    expect([...assignRunColorSlots(emptied, [RUN_C])]).toEqual([[RUN_C, 0]]);
  });
});

describe('sameRunColorSlots', () => {
  it('is true only for the same assignment', () => {
    const slots = assignRunColorSlots(new Map(), [RUN_A, RUN_B]);

    expect(sameRunColorSlots(slots, new Map(slots))).toBe(true);
    expect(sameRunColorSlots(slots, assignRunColorSlots(new Map(), [RUN_B, RUN_A]))).toBe(false);
    expect(sameRunColorSlots(slots, assignRunColorSlots(new Map(), [RUN_A]))).toBe(false);
  });
});

function series(runId: string, variableName: string): RunComparisonSeries {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, { unit_symbol: 'AU' }),
    series_id: variableName,
    run_id: runId,
    variable_name: variableName,
    variable_display_name: variableName,
    unit: 'AU',
    downsampled: false,
    original_point_count: 2,
    frame: 'run_relative',
    anchor_event_type: null,
    median_interval_hours: 1,
    gap_after: [false, false],
    observation_origins: [fixtureOrigin(), fixtureOrigin()],
    times: [0, 1],
    source_time_hours: [0, 1],
    timestamps: [null, null],
    values: [0.5, 0.7],
    qualities: ['good', 'good'],
  };
}

const COMPARISON = comparisonResponseFixture({
  eligibility_exclusions: [],
  request: comparisonRequestFixture({ run_ids: [RUN_A, RUN_B], max_points_per_series: 10 }),
  runs: [
    runListItemFixture({ id: RUN_A, name: 'Run A' }),
    runListItemFixture({ id: RUN_B, name: 'Run B' }),
  ],
  metrics: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      units: ['AU'],
      run_ids: [RUN_A, RUN_B],
      measurement_category: null,
    },
  ],
  series: [series(RUN_A, 'OD600'), series(RUN_B, 'OD600')],
  missing_series: [],
  warnings: [],
});

function panelsFor(runIds: string[], slots: ReadonlyMap<string, number>) {
  return cohortPanels({
    comparison: COMPARISON,
    metricCodes: ['OD600'],
    runIds,
    runStyles: assignRunStyles(runIds, slots, new Map()),
    runNames: new Map([
      [RUN_A, 'Run A'],
      [RUN_B, 'Run B'],
    ]),
    units: 'strict',
    mode: 'relative',
    offlineCodes: new Set(),
  });
}

function seriesColors(option: ReturnType<typeof buildMetricPanelOption>): string[] {
  return (option.series as Array<{ itemStyle?: { color?: string } }>)
    .map((entry) => entry.itemStyle?.color)
    .filter((color): color is string => typeof color === 'string');
}

describe('comparison colours follow the run, not the panel', () => {
  const slots = assignRunColorSlots(new Map(), [RUN_A, RUN_B]);

  it('colours every cohort series by its run slot', () => {
    const [panel] = panelsFor([RUN_A, RUN_B], slots);
    const option = buildMetricPanelOption({
      metricName: panel.name,
      unit: panel.unit,
      series: panel.series.map((entry) => ({
        key: entry.runId,
        name: entry.runName,
        slot: entry.slot,
        dash: entry.dash,
        points: entry.points,
        gapSpans: entry.gapSpans,
        flaggedPoints: entry.flaggedPoints,
      })),
      flaggedPoints: [],
      events: [],
      productionBand: null,
      xDomain: [0, 1],
      plotWidthPx: PANEL_WIDTH,
      xMode: 'relative',
      clockOriginMs: null,
      theme: TEST_CHART_THEME,
    });

    expect(seriesColors(option)).toEqual([TEST_CHART_THEME.series[0], TEST_CHART_THEME.series[1]]);
  });

  it('keeps a run its colour when the cohort in front of it shrinks', () => {
    const [both] = panelsFor([RUN_A, RUN_B], slots);
    const survivors = assignRunColorSlots(slots, [RUN_B]);
    const [alone] = panelsFor([RUN_B], survivors);

    const before = both.series.find((entry) => entry.runId === RUN_B);
    const after = alone.series.find((entry) => entry.runId === RUN_B);
    expect(after?.slot).toBe(before?.slot);
    expect(after?.slot).toBe(1);
  });
});

function methanol(gramsPerLiter: number): RunCondition {
  return {
    key: `methanol:${gramsPerLiter}`,
    label: `Methanol setpoint ${gramsPerLiter} g/L`,
    order: [gramsPerLiter],
  };
}

const TWELVE = Array.from({ length: 12 }, (_, index) => `run-${index + 1}`);

describe('assignRunStyles', () => {
  it('colors runs by condition in setpoint order and dashes the replicates', () => {
    const setpoints = [2, 0.5, 4, 1];
    const conditions = new Map(
      TWELVE.map((runId, index) => [runId, methanol(setpoints[index % 4])])
    );

    const styles = assignRunStyles(TWELVE, assignRunColorSlots(new Map(), TWELVE), conditions);

    expect(TWELVE.map((runId) => styles.get(runId))).toEqual([
      { slot: 2, dash: 0, condition: 'Methanol setpoint 2 g/L' },
      { slot: 0, dash: 0, condition: 'Methanol setpoint 0.5 g/L' },
      { slot: 3, dash: 0, condition: 'Methanol setpoint 4 g/L' },
      { slot: 1, dash: 0, condition: 'Methanol setpoint 1 g/L' },
      { slot: 2, dash: 1, condition: 'Methanol setpoint 2 g/L' },
      { slot: 0, dash: 1, condition: 'Methanol setpoint 0.5 g/L' },
      { slot: 3, dash: 1, condition: 'Methanol setpoint 4 g/L' },
      { slot: 1, dash: 1, condition: 'Methanol setpoint 1 g/L' },
      { slot: 2, dash: 2, condition: 'Methanol setpoint 2 g/L' },
      { slot: 0, dash: 2, condition: 'Methanol setpoint 0.5 g/L' },
      { slot: 3, dash: 2, condition: 'Methanol setpoint 4 g/L' },
      { slot: 1, dash: 2, condition: 'Methanol setpoint 1 g/L' },
    ]);
  });

  it('puts runs without a condition in their own color after the conditions', () => {
    const styles = assignRunStyles(
      [RUN_A, RUN_B, RUN_C],
      assignRunColorSlots(new Map(), [RUN_A, RUN_B, RUN_C]),
      new Map([[RUN_B, methanol(1)]])
    );

    expect([RUN_A, RUN_B, RUN_C].map((runId) => [runId, styles.get(runId)])).toEqual([
      [RUN_A, { slot: 1, dash: 0, condition: 'No condition' }],
      [RUN_B, { slot: 0, dash: 0, condition: 'Methanol setpoint 1 g/L' }],
      [RUN_C, { slot: 1, dash: 1, condition: 'No condition' }],
    ]);
  });

  it('gives unconditioned runs a color each and dashes the ones past the eighth', () => {
    const styles = assignRunStyles(TWELVE, assignRunColorSlots(new Map(), TWELVE), new Map());

    expect(TWELVE.map((runId) => styles.get(runId))).toEqual([
      { slot: 0, dash: 0, condition: null },
      { slot: 1, dash: 0, condition: null },
      { slot: 2, dash: 0, condition: null },
      { slot: 3, dash: 0, condition: null },
      { slot: 4, dash: 0, condition: null },
      { slot: 5, dash: 0, condition: null },
      { slot: 6, dash: 0, condition: null },
      { slot: 7, dash: 0, condition: null },
      { slot: 0, dash: 1, condition: null },
      { slot: 1, dash: 1, condition: null },
      { slot: 2, dash: 1, condition: null },
      { slot: 3, dash: 1, condition: null },
    ]);
  });

  it('keeps a color per run when one condition has more replicates than there are dashes', () => {
    const five = TWELVE.slice(0, 5);
    const conditions = new Map([
      ...five.map((runId): [string, RunCondition] => [runId, methanol(1)]),
      [TWELVE[5], methanol(2)],
    ]);
    const six = TWELVE.slice(0, 6);

    const styles = assignRunStyles(six, assignRunColorSlots(new Map(), six), conditions);

    expect(six.map((runId) => styles.get(runId)?.slot)).toEqual([0, 1, 2, 3, 4, 5]);
    expect(six.map((runId) => styles.get(runId)?.condition)).toEqual([
      null,
      null,
      null,
      null,
      null,
      null,
    ]);
  });

  it('keeps a color per run when every run shares one condition', () => {
    const styles = assignRunStyles(
      [RUN_A, RUN_B],
      assignRunColorSlots(new Map(), [RUN_A, RUN_B]),
      new Map([
        [RUN_A, methanol(1)],
        [RUN_B, methanol(1)],
      ])
    );

    expect([...styles.values()]).toEqual([
      { slot: 0, dash: 0, condition: null },
      { slot: 1, dash: 0, condition: null },
    ]);
  });
});
