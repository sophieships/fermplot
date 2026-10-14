import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import { describe, expect, it } from 'vitest';
import { type MetricPanelEventBand, panelSlotColor } from '@/components/charts/metric-panel-option';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { GAP_SPAN_ALPHA } from '@/lib/chart-rules';
import { withAlpha } from '@/lib/chart-theme';
import type { CohortPanel, CohortRunSeries } from '../lib/compare-cohort';
import {
  buildCompareOverlayOption,
  MAX_OVERLAY_METRICS,
  overlayAxisGroup,
} from '../lib/compare-overlay-option';
import { seriesOf } from '@/__tests__/chart-series';

function runSeries(overrides: Partial<CohortRunSeries> = {}): CohortRunSeries {
  const points: [number, number | null][] = overrides.points ?? [
    [0, 1],
    [12, 2],
  ];
  return {
    seriesId: 'a',
    acquisitionId: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor('a'),
    seriesName: 'run_a',
    runId: 'a',
    runName: 'run_a',
    slot: 0,
    reusesColor: false,
    unit: 'g/L',
    pointCount: points.length,
    originalPointCount: points.length,
    downsampled: false,
    toleranceHours: 6,
    samples: points.map(([hours, value]) => ({
      observationOrigin: fixtureOrigin(),
      timestampUtc: null,
      hours,
      value,
      quality: 'good' as const,
      gapAfter: false,
    })),
    points,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    ...overrides,
  };
}

function panel(overrides: Partial<CohortPanel> = {}): CohortPanel {
  return {
    metricCode: 'titer',
    coordinateKey: 'run_relative',
    coordinateLabel: 'Hours from the persisted run origin',
    canUseRunAnnotations: true,
    code: 'titer',
    name: 'Titer',
    unit: 'g/L',
    series: [runSeries()],
    excluded: [],
    converted: [],
    yDomain: [0, 4],
    offline: false,
    ...overrides,
  };
}

function optionFor(
  panels: CohortPanel[],
  theme = TEST_CHART_THEME,
  eventBands: MetricPanelEventBand[] = [],
  highlightRunId?: string | null
) {
  return buildCompareOverlayOption({
    panels,
    xDomain: [0, 48],
    xMode: 'relative',
    clockOriginMs: null,
    eventBands,
    theme,
    plotWidthPx: 900,
    highlightRunId,
  });
}

function eventMarkLinesOf(option: ReturnType<typeof optionFor>) {
  const series = Array.isArray(option.series) ? option.series : [];
  const events = series.find((entry) => entry.id === '__fermplot_compare_events__');
  return (events as LineSeriesOption | undefined)?.markLine?.data ?? [];
}

function runSeriesOf(option: ReturnType<typeof optionFor>) {
  return seriesOf(option, { internal: false }).filter((entry): entry is LineSeriesOption => entry.type === 'line');
}

function flaggedSeriesOf(option: ReturnType<typeof optionFor>) {
  return seriesOf(option, { internal: false }).filter((entry): entry is ScatterSeriesOption => entry.type === 'scatter');
}

describe('overlayAxisGroup', () => {
  it('puts two metrics of one unit on one axis', () => {
    const { axes, leftBehind } = overlayAxisGroup([
      panel(),
      panel({ code: 'dcw', name: 'Dry Cell Weight', unit: 'g/L' }),
    ]);

    expect(axes).toHaveLength(1);
    expect(axes[0].map((entry) => entry.code)).toEqual(['titer', 'dcw']);
    expect(leftBehind).toEqual([]);
  });

  it('gives two metrics of different units one side each', () => {
    const { axes } = overlayAxisGroup([
      panel(),
      panel({ code: 'ph', name: 'Acidity', unit: null }),
    ]);

    expect(axes.map((group) => group.map((entry) => entry.code))).toEqual([['titer'], ['ph']]);
  });

  it('takes the first two metrics and leaves the rest to the footnote', () => {
    const { axes, leftBehind } = overlayAxisGroup([
      panel(),
      panel({ code: 'ph', unit: null }),
      panel({ code: 'do', name: 'Dissolved Oxygen', unit: '%' }),
    ]);

    expect(axes.flat()).toHaveLength(MAX_OVERLAY_METRICS);
    expect(leftBehind.map((entry) => entry.code)).toEqual(['do']);
  });

  it('has no axes at all for no panels', () => {
    expect(overlayAxisGroup([])).toEqual({ axes: [], leftBehind: [] });
  });
});

describe('buildCompareOverlayOption', () => {
  it('colours by the run, never by the metric', () => {
    const option = optionFor([
      panel({
        series: [
          runSeries(),
          runSeries({
            seriesId: 'b',
            acquisitionId: FIXTURE_ACQUISITION_ID,
            descriptor: fixtureDescriptor('b'),
            seriesName: 'run_b',
            runId: 'b',
            runName: 'run_b',
            slot: 1,
          }),
        ],
      }),
    ]);

    expect(runSeriesOf(option).map((entry) => entry.itemStyle?.color)).toEqual([
      TEST_CHART_THEME.series[0],
      TEST_CHART_THEME.series[1],
    ]);
  });

  it('dashes the second metric and leaves the first solid', () => {
    const option = optionFor([panel(), panel({ code: 'dcw', name: 'Dry Cell Weight' })]);
    const [first, second] = runSeriesOf(option);

    expect(first.lineStyle?.type).toBeUndefined();
    expect(second.lineStyle?.type).toEqual([3, 2.5]);
  });

  it('dashes by metric only: a run reusing a colour is solid on the first metric and heavier on both', () => {
    const reused = runSeries({ slot: 8, reusesColor: true });
    const option = optionFor([
      panel({ series: [reused] }),
      panel({ code: 'dcw', name: 'Dry Cell Weight', series: [reused] }),
    ]);

    expect(runSeriesOf(option).map((entry) => entry.lineStyle)).toEqual([
      { width: 3 },
      { width: 3, type: [3, 2.5] },
    ]);
  });

  it('fades the other runs behind the highlighted one on both metrics', () => {
    const runs = [
      runSeries(),
      runSeries({ seriesId: 'b', seriesName: 'run_b', runId: 'b', runName: 'run_b', slot: 1 }),
    ];
    const option = optionFor(
      [panel({ series: runs }), panel({ code: 'dcw', name: 'Dry Cell Weight', series: runs })],
      TEST_CHART_THEME,
      [],
      'b'
    );

    expect(
      runSeriesOf(option).map((entry) => [entry.name, entry.lineStyle?.opacity])
    ).toEqual([
      ['run_a — Titer', 0.15],
      ['run_b — Titer', 1],
      ['run_a — Dry Cell Weight', 0.15],
      ['run_b — Dry Cell Weight', 1],
    ]);
  });

  it('returns every run to full opacity when the highlight is cleared', () => {
    const runs = [
      runSeries(),
      runSeries({ seriesId: 'b', seriesName: 'run_b', runId: 'b', runName: 'run_b', slot: 1 }),
    ];
    const option = optionFor([panel({ series: runs })], TEST_CHART_THEME, [], null);

    expect(
      runSeriesOf(option).map((entry) => [entry.name, entry.lineStyle?.opacity])
    ).toEqual([
      ['run_a — Titer', 1],
      ['run_b — Titer', 1],
    ]);
  });

  it('fades the comparison gap band of a run behind the highlighted one', () => {
    const gapped = runSeries({
      seriesId: 'b',
      seriesName: 'run_b',
      runId: 'b',
      runName: 'run_b',
      slot: 1,
      points: [
        [0, 1],
        [1, 2],
        [7, null],
        [7, 3],
      ],
      gapSpans: [{ from: 1, to: 7 }],
    });
    const option = optionFor(
      [panel({ series: [runSeries(), gapped] })],
      TEST_CHART_THEME,
      [],
      'a'
    );

    const band = runSeriesOf(option)[1].markArea?.data?.[0] as [
      { itemStyle?: { opacity?: number } },
      unknown,
    ];
    expect(band[0].itemStyle?.opacity).toBe(0.15);
  });

  it('shows a symbol for a series with a single plottable point', () => {
    const option = optionFor([panel({ series: [runSeries({ points: [[6, 3]] })] })]);

    expect(runSeriesOf(option)[0].showSymbol).toBe(true);
  });

  it('counts a gap as no point, so one reading among nulls still shows', () => {
    const option = optionFor([
      panel({
        series: [
          runSeries({
            points: [
              [0, null],
              [6, 3],
              [12, null],
            ],
          }),
        ],
      }),
    ]);

    expect(runSeriesOf(option)[0].showSymbol).toBe(true);
  });

  it('leaves symbols off a real curve, where they would be a band', () => {
    const option = optionFor([panel()]);

    expect(runSeriesOf(option)[0].showSymbol).toBe(false);
  });

  // Without these the overlay draws a default read's `suspect` points as ordinary data.
  it('marks a flagged point on its own hollow symbol, in the run’s colour', () => {
    const option = optionFor([
      panel({
        series: [
          runSeries({
            flaggedPoints: [
              { hours: 6, value: 3, quality: 'suspect' },
              { hours: 12, value: 2, quality: 'bad' },
            ],
          }),
        ],
      }),
    ]);
    const flagged = flaggedSeriesOf(option);

    expect(flagged.map((entry) => entry.data)).toEqual([[[6, 3]], [[12, 2]]]);
    expect(flagged[0].symbol).not.toBe(flagged[1].symbol);
    expect(flagged[0].itemStyle).toMatchObject({
      color: 'transparent',
      borderColor: TEST_CHART_THEME.series[0],
    });
  });

  it("renders the comparison gap as a null and a span in the run's own colour", () => {
    const option = optionFor([
      panel({
        series: [
          runSeries({ slot: 1 }),
          runSeries({
            seriesId: 'b',
            acquisitionId: FIXTURE_ACQUISITION_ID,
            descriptor: fixtureDescriptor('b'),
            seriesName: 'run_b',
            runId: 'b',
            runName: 'run_b',
            slot: 3,
            points: [
              [0, 1],
              [1, 2],
              [7, null],
              [7, 3],
            ],
            gapSpans: [{ from: 1, to: 7 }],
          }),
        ],
      }),
    ]);
    const [first, gapped] = runSeriesOf(option);

    expect(gapped.data).toContainEqual([7, null]);
    // Attribution: the band is tinted with the run's line colour, not an anonymous grey.
    expect(gapped.markArea?.data).toEqual([
      [
        {
          xAxis: 1,
          itemStyle: {
            color: withAlpha(panelSlotColor(3, TEST_CHART_THEME), GAP_SPAN_ALPHA),
          },
        },
        { xAxis: 7 },
      ],
    ]);
    expect(first.markArea).toBeUndefined();
  });

  it('renders no comparison gap artifact for continuous irregular points', () => {
    const option = optionFor([
      panel({
        series: [
          runSeries({
            points: [
              [0, 1],
              [1, 2],
              [3, 3],
              [6, 4],
            ],
          }),
        ],
      }),
    ]);

    expect(runSeriesOf(option)[0].data).not.toContainEqual([expect.any(Number), null]);
    expect(
      Array.isArray(option.series) &&
        option.series.some((entry) => String(entry.name).startsWith('__fermplot'))
    ).toBe(false);
  });

  it('spans the union of both panels on a shared axis, rounded out above the maximum', () => {
    const option = optionFor([
      panel({ yDomain: [0, 4] }),
      panel({ code: 'dcw', name: 'Dry Cell Weight', yDomain: [-2, 30] }),
    ]);
    const axes = Array.isArray(option.yAxis) ? option.yAxis : [option.yAxis];

    expect(axes).toHaveLength(1);
    expect(axes[0]).toMatchObject({ min: -10, max: 40, interval: 10 });
  });

  it('puts the second axis on as many round steps as the first, so they share gridlines', () => {
    const option = optionFor([
      panel({ yDomain: [0, 4] }),
      panel({ code: 'ph', name: 'Acidity', unit: null, yDomain: [6.5, 7.3] }),
    ]);
    const axes = Array.isArray(option.yAxis) ? option.yAxis : [option.yAxis];

    expect(axes).toHaveLength(2);
    expect(axes[0]).toMatchObject({ min: 0, max: 5, interval: 1, splitLine: { show: true } });
    expect(axes[1]).toMatchObject({ min: 6.4, max: 7.4, interval: 0.2, splitLine: { show: false } });
  });

  it('names the x axis after the frame and each y axis after its unit', () => {
    const option = optionFor([
      panel(),
      panel({ code: 'ph', name: 'Acidity', unit: null, yDomain: [6.5, 7.3] }),
    ]);
    const axes = Array.isArray(option.yAxis) ? option.yAxis : [option.yAxis];

    expect(option.xAxis).toMatchObject({ name: 'Elapsed hours' });
    expect(axes.map((axis) => axis?.name)).toEqual(['g/L', undefined]);
  });
});

describe('overlay event bands', () => {
  const induction: MetricPanelEventBand[] = [{ label: 'Induction', from: 10, to: 14 }];

  it('draws the bands when one plotted metric cannot carry run annotations', () => {
    const option = optionFor(
      [panel(), panel({ code: 'od', name: 'OD600', unit: null, canUseRunAnnotations: false })],
      TEST_CHART_THEME,
      induction
    );

    expect(eventMarkLinesOf(option)).toMatchObject([
      { xAxis: 10, name: 'Induction', label: { position: 'end' } },
    ]);
  });

  it('draws no bands when no plotted metric can carry run annotations', () => {
    const option = optionFor([panel({ canUseRunAnnotations: false })], TEST_CHART_THEME, induction);

    expect(eventMarkLinesOf(option)).toEqual([]);
  });
});

describe('offline overlay quality', () => {
  it('draws every offline observation with its quality marker and no connecting line', () => {
    const option = optionFor([
      panel({
        offline: true,
        series: [
          runSeries({
            points: [],
            assayPoints: [
              { hours: 0, value: 1, quality: 'suspect' },
              { hours: 12, value: 2, quality: 'good' },
              { hours: 24, value: 3, quality: 'bad' },
            ],
            flaggedPoints: [],
          }),
        ],
      }),
    ]);
    const markers = flaggedSeriesOf(option);
    expect(markers).toHaveLength(3);
    expect(markers).toMatchObject([
      { data: [[12, 2]], yAxisIndex: 0, itemStyle: { color: panelSlotColor(0, TEST_CHART_THEME) } },
      { data: [[0, 1]], yAxisIndex: 0, symbol: 'circle', itemStyle: { color: 'transparent' } },
      { data: [[24, 3]], yAxisIndex: 0, symbol: 'diamond', itemStyle: { color: 'transparent' } },
    ]);
    expect(runSeriesOf(option)).toEqual([]);
  });
});
