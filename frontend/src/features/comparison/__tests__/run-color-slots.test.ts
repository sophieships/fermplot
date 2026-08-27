import { describe, expect, it } from 'vitest';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { buildMetricPanelOption, PANEL_WIDTH } from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { cohortPanels } from '../lib/compare-cohort';
import {
  assignRunColorSlots,
  runColor,
  runSlotIsDashed,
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

  // The rule the whole map exists for: deselecting one run must not repaint the
  // others, which is what colouring by array position did.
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

describe('runColor', () => {
  it('reads the slot out of the theme and wraps past the last one', () => {
    expect(runColor(TEST_CHART_THEME, new Map([[RUN_A, 1]]), RUN_A)).toBe(
      TEST_CHART_THEME.series[1]
    );
    expect(
      runColor(TEST_CHART_THEME, new Map([[RUN_A, TEST_CHART_THEME.series.length]]), RUN_A)
    ).toBe(TEST_CHART_THEME.series[0]);
  });

  it('falls to the first slot for a run nothing has assigned', () => {
    expect(runColor(TEST_CHART_THEME, new Map(), RUN_A)).toBe(TEST_CHART_THEME.series[0]);
  });
});

function series(runId: string, variableName: string) {
  return {
    run_id: runId,
    variable_name: variableName,
    variable_display_name: variableName,
    unit: 'AU',
    point_count: 2,
    downsampled: false,
    points: [
      { time_hours: 0, value: 0.5, quality: 'good' },
      { time_hours: 1, value: 0.7, quality: 'good' },
    ],
  };
}

const COMPARISON = {
  runs: [
    { id: RUN_A, name: 'Run A' },
    { id: RUN_B, name: 'Run B' },
  ],
  metrics: [{ variable_name: 'OD600', variable_display_name: 'OD600', units: ['AU'] }],
  series: [series(RUN_A, 'OD600'), series(RUN_B, 'OD600')],
  alignment: { mode: 'relative', x_field: 'time_hours', sparse: false, interpolation: 'none' },
  missing_series: [],
  warnings: [],
} as unknown as RunComparisonResponse;

function panelsFor(runIds: string[], slots: ReadonlyMap<string, number>) {
  return cohortPanels({
    comparison: COMPARISON,
    metricCodes: ['OD600'],
    runIds,
    runSlots: slots,
    runNames: new Map([
      [RUN_A, 'Run A'],
      [RUN_B, 'Run B'],
    ]),
    units: 'strict',
    mode: 'relative',
    offlineCodes: new Set(),
  });
}

/** The colour of every line ECharts was told to draw, in series order. */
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
        dashed: entry.dashed,
        points: entry.points,
      })),
      events: [],
      productionBand: null,
      xDomain: [0, 1],
      plotWidthPx: PANEL_WIDTH,
      xMode: 'relative',
      runStartMs: null,
      theme: TEST_CHART_THEME,
    });

    expect(seriesColors(option)).toEqual([TEST_CHART_THEME.series[0], TEST_CHART_THEME.series[1]]);
  });

  // The bug this replaces: colour came from the position of a series in the *filtered*
  // array, so removing one run repainted the rest and a single-series panel was always
  // slot zero.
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

describe('runSlotIsDashed', () => {
  it('leaves the eight palette slots solid', () => {
    expect([0, 7].map(runSlotIsDashed)).toEqual([false, false]);
  });

  // Twelve runs share eight colours, so the ninth reuses the first — and a repeated
  // colour has to be told apart by something the chip can also state.
  it('dashes the runs that are reusing a colour', () => {
    expect([8, 11].map(runSlotIsDashed)).toEqual([true, true]);
  });
});
