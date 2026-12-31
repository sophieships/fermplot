import {
  CustomChart,
  type CustomSeriesOption,
  LineChart,
  type LineSeriesOption,
  ScatterChart,
  type ScatterSeriesOption,
} from 'echarts/charts';
import { GridComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it } from 'vitest';
import { platformApi } from 'zrender/lib/core/platform.js';
import { seriesOf } from '@/__tests__/chart-series';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { type MetricPanelEventBand, panelSlotColor } from '@/components/charts/metric-panel-option';
import { GAP_SPAN_ALPHA } from '@/lib/chart-rules';
import { withAlpha } from '@/lib/chart-theme';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { CohortPanel, CohortRunSeries } from '../lib/compare-cohort';
import {
  buildCompareOverlayOption,
  overlayAxisGroup,
  overlayChoiceLabels,
  overlayChosenPanels,
  overlayEventMarkers,
  overlayMetricChoices,
  overlayPickerNote,
} from '../lib/compare-overlay-option';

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
    dash: 0,
    condition: null,
    unit: 'g/L',
    pointCount: points.length,
    originalPointCount: points.length,
    downsampled: false,
    summary: null,
    toleranceHours: 6,
    samples: points.map(([hours, value]) => ({
      observationOrigin: fixtureOrigin(),
      timestampUtc: null,
      hours,
      timeHours: hours,
      sourceTimeHours: hours,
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
    highlightRunId,
  });
}

function renderSvg(option: ReturnType<typeof optionFor>): string {
  echarts.use([CustomChart, GridComponent, LineChart, ScatterChart, SVGRenderer]);
  const chart = echarts.init(null, undefined, {
    renderer: 'svg',
    ssr: true,
    width: 640,
    height: 320,
  });
  try {
    chart.setOption(option);
    return chart.renderToSVGString();
  } finally {
    chart.dispose();
  }
}

function eventMarkLinesOf(option: ReturnType<typeof optionFor>) {
  const series = Array.isArray(option.series) ? option.series : [];
  const events = series.find((entry) => entry.id === '__fermplot_compare_events__');
  return (events as CustomSeriesOption | undefined)?.markLine?.data ?? [];
}

function runSeriesOf(option: ReturnType<typeof optionFor>) {
  return seriesOf(option, { internal: false }).filter(
    (entry): entry is LineSeriesOption => entry.type === 'line'
  );
}

function scatterSeriesOf(option: ReturnType<typeof optionFor>) {
  return seriesOf(option, { internal: false }).filter(
    (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
  );
}

describe('overlayAxisGroup', () => {
  it('puts two metrics of one unit on one axis', () => {
    const axes = overlayAxisGroup([
      panel(),
      panel({ code: 'dcw', name: 'Dry Cell Weight', unit: 'g/L' }),
    ]);

    expect(axes.map((group) => group.map((entry) => entry.code))).toEqual([['titer', 'dcw']]);
  });

  it('gives two metrics of different units one side each', () => {
    const axes = overlayAxisGroup([panel(), panel({ code: 'ph', name: 'Acidity', unit: null })]);

    expect(axes.map((group) => group.map((entry) => entry.code))).toEqual([['titer'], ['ph']]);
  });

  it('has no axes at all for no panels', () => {
    expect(overlayAxisGroup([])).toEqual([]);
  });
});

const TITER = panel();
const PH = panel({ code: 'ph', name: 'pH', unit: null });
const DO = panel({ code: 'do', name: 'DO', unit: '%' });
const WEIGHT = panel({ code: 'weight', name: 'Vessel Weight', unit: 'kg' });
const SAMPLE = panel({
  code: 'glucose',
  name: 'Glucose',
  coordinateKey: 'sample',
  coordinateLabel: 'Sample-relative hours',
});

describe('overlayChosenPanels (#895)', () => {
  it('takes the first two metrics until the user picks', () => {
    expect(overlayChosenPanels([TITER, PH, DO], null).map((entry) => entry.code)).toEqual([
      'titer',
      'ph',
    ]);
  });

  it('draws the metrics the user chose, in panel order', () => {
    expect(
      overlayChosenPanels([TITER, PH, DO, WEIGHT], ['weight', 'ph']).map((entry) => entry.code)
    ).toEqual(['ph', 'weight']);
  });

  it('falls back to the first two when every chosen metric has left the cohort', () => {
    expect(overlayChosenPanels([TITER, PH, DO], ['weight']).map((entry) => entry.code)).toEqual([
      'titer',
      'ph',
    ]);
  });

  it('keeps only the chosen metrics on the first chosen metric’s x axis', () => {
    expect(
      overlayChosenPanels([TITER, SAMPLE, PH], ['titer', 'glucose']).map((entry) => entry.code)
    ).toEqual(['titer']);
  });
});

describe('overlayMetricChoices (#895)', () => {
  function locks(panels: CohortPanel[], chosen: CohortPanel[]) {
    return overlayMetricChoices(panels, chosen).map((choice) => [
      choice.panel.code,
      choice.chosen,
      choice.locked,
    ]);
  }

  it('locks the unchosen metrics once two are chosen', () => {
    expect(locks([TITER, PH, DO, WEIGHT], [TITER, PH])).toEqual([
      ['titer', true, null],
      ['ph', true, null],
      ['do', false, 'limit'],
      ['weight', false, 'limit'],
    ]);
  });

  it('keeps the only chosen metric and leaves the others free', () => {
    expect(locks([TITER, PH, DO], [PH])).toEqual([
      ['titer', false, null],
      ['ph', true, 'last'],
      ['do', false, null],
    ]);
  });

  it('locks a metric on another x axis', () => {
    expect(locks([TITER, SAMPLE], [TITER])).toEqual([
      ['titer', true, 'last'],
      ['glucose', false, 'axis'],
    ]);
  });
});

describe('overlayChoiceLabels (#895)', () => {
  it('adds the unit only where split panels repeat a metric name', () => {
    const grams = panel({ code: 'titer:g', name: 'Titer', unit: 'g/L' });
    const milligrams = panel({ code: 'titer:mg', name: 'Titer', unit: 'mg/L' });

    expect(
      overlayChoiceLabels(overlayMetricChoices([grams, milligrams, PH], [grams, milligrams]))
    ).toEqual(['Titer (g/L)', 'Titer (mg/L)', 'pH']);
  });
});

describe('overlayPickerNote (#895)', () => {
  it('names the metrics left out by the limit', () => {
    expect(overlayPickerNote(overlayMetricChoices([TITER, PH, DO, WEIGHT], [TITER, PH]))).toBe(
      'Clear a metric to overlay DO or Vessel Weight.'
    );
  });

  it('says why a metric on another x axis stays in Grid view', () => {
    expect(overlayPickerNote(overlayMetricChoices([TITER, SAMPLE], [TITER]))).toBe(
      'Glucose is plotted against Sample-relative hours, not Hours from the persisted run origin, so it stays in Grid view.'
    );
  });

  it('says nothing when every metric can be toggled', () => {
    expect(overlayPickerNote(overlayMetricChoices([TITER, PH, DO], [TITER]))).toBeNull();
  });
});

describe('buildCompareOverlayOption', () => {
  it('keeps the time axis and both unit axes at the plot edges when the range crosses zero', () => {
    const option = buildCompareOverlayOption({
      panels: [
        panel({
          yDomain: [-2, 4],
          series: [
            runSeries({
              points: [
                [-40, -2],
                [80, 4],
              ],
            }),
          ],
        }),
        panel({ code: 'ph', name: 'Acidity', unit: null }),
      ],
      xDomain: [-40, 80],
      xMode: 'relative',
      clockOriginMs: null,
      eventBands: [],
      theme: TEST_CHART_THEME,
    });

    expect(option.xAxis).toMatchObject({ min: -40, max: 80, axisLine: { onZero: false } });
    expect(option.yAxis).toMatchObject([
      { axisLine: { onZero: false } },
      { axisLine: { onZero: false } },
    ]);
  });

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

  it('dashes by metric only: a run that shares a color is solid on the first metric and wider on both', () => {
    const reused = runSeries({ slot: 0, dash: 2 });
    const option = optionFor([
      panel({ series: [reused] }),
      panel({ code: 'dcw', name: 'Dry Cell Weight', series: [reused] }),
    ]);

    expect(runSeriesOf(option).map((entry) => entry.lineStyle)).toEqual([
      { width: 3.5 },
      { width: 3.5, type: [3, 2.5] },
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

    expect(runSeriesOf(option).map((entry) => [entry.name, entry.lineStyle?.opacity])).toEqual([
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

    expect(runSeriesOf(option).map((entry) => [entry.name, entry.lineStyle?.opacity])).toEqual([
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
    const option = optionFor([panel({ series: [runSeries(), gapped] })], TEST_CHART_THEME, [], 'a');

    const band = runSeriesOf(option)[1].markArea?.data?.[0] as [
      { itemStyle?: { opacity?: number } },
      unknown,
    ];
    expect(band[0].itemStyle?.opacity).toBe(0.15);
  });

  it('shows a symbol for a series with a single plottable point', () => {
    const option = optionFor([panel({ series: [runSeries({ points: [[6, 3]] })] })]);

    expect(scatterSeriesOf(option).map((entry) => entry.data)).toEqual([[[6, 3]]]);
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

    expect(scatterSeriesOf(option).map((entry) => entry.data)).toEqual([[[6, 3]]]);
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
    const flagged = scatterSeriesOf(option);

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
          name: 'Data gap',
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

  it('widens tight pH and temperature ranges before aligning the overlay ticks', () => {
    const option = optionFor([
      panel({ code: 'ph', name: 'Acidity', unit: 'pH', yDomain: [4.96, 5.04] }),
      panel({ code: 'temperature', name: 'Temperature', unit: '°C', yDomain: [24.6, 25.1] }),
    ]);
    const [ph, temperature] = option.yAxis as { min: number; max: number; interval: number }[];
    expect(ph.min).toBeLessThanOrEqual(4.75);
    expect(ph.max).toBeGreaterThanOrEqual(5.25);
    expect(temperature.min).toBeLessThanOrEqual(23.85);
    expect(temperature.max).toBeGreaterThanOrEqual(25.85);
    expect((temperature.max - temperature.min) / temperature.interval).toBeCloseTo(
      (ph.max - ph.min) / ph.interval
    );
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
    expect(axes[1]).toMatchObject({
      min: 6.4,
      max: 7.4,
      interval: 0.2,
      splitLine: { show: false },
    });
  });

  it('fits a metric that spans zero beside one whose values nearly coincide', () => {
    const option = optionFor([
      panel({ yDomain: [1.000000000005, 1.00000000000501] }),
      panel({ code: 'orp', name: 'Redox', unit: 'mV', yDomain: [-1, 1] }),
    ]);
    const axes = Array.isArray(option.yAxis) ? option.yAxis : [option.yAxis];

    expect(axes[0]).toMatchObject({ min: 1.000000000005, max: 1.0000000000052, interval: 1e-13 });
    expect(axes[1]).toMatchObject({ min: -2, max: 2, interval: 2 });
  });

  it('labels closely spaced ticks on both axes whole, inside gutters that fit them', () => {
    const theme = { ...TEST_CHART_THEME, mono: "'Overlay Mono', monospace" };
    const measureText = platformApi.measureText;
    echarts.setPlatformAPI({
      measureText: (text: string, font?: string) =>
        font?.includes('Overlay Mono')
          ? ({ width: 0.6 * Number(/(\d+)px/.exec(font)?.[1]) * text.length } as TextMetrics)
          : measureText(text, font),
    });
    try {
      const svg = renderSvg(
        optionFor(
          [
            panel({ yDomain: [1013.1, 1013.45] }),
            panel({ code: 'mass', name: 'Mass', unit: 'g', yDomain: [-123456.4, -123456.1] }),
          ],
          theme
        )
      );
      const texts = Array.from(svg.matchAll(/<text[^>]*>([^<]+)<\/text>/g), ([, text]) => text);
      const left = texts.filter((text) => text.startsWith('1013'));
      const right = texts.filter((text) => text.startsWith('-123456'));
      expect(left).toEqual(['1013.1', '1013.2', '1013.3', '1013.4', '1013.5']);
      expect(right).toHaveLength(left.length);
      expect(new Set(right).size).toBe(right.length);
      expect(right).toContain('-123456.4');
    } finally {
      echarts.setPlatformAPI({ measureText });
    }
  });

  it.each([
    { high: 7.9e307, redoxAxis: 'left', drawn: [true, true] },
    { high: 7.9e307, redoxAxis: 'right', drawn: [true, true] },
    { high: 1e308, redoxAxis: 'left', drawn: [true, false] },
    { high: 1e308, redoxAxis: 'right', drawn: [true, false] },
  ])(
    'draws what fits an axis and says what does not: -1e308 to $high on the $redoxAxis',
    ({ high, redoxAxis, drawn }) => {
      const titer = panel();
      const redox = panel({
        code: 'orp',
        name: 'Redox',
        unit: 'mV',
        yDomain: [-1e308, high],
        series: [
          runSeries({
            slot: 1,
            points: [
              [0, -1e308],
              [12, high],
            ],
            flaggedPoints: [{ hours: 12, value: high, quality: 'suspect' }],
          }),
        ],
      });

      const svg = renderSvg(optionFor(redoxAxis === 'left' ? [redox, titer] : [titer, redox]));

      const hasCurve = (slot: number) =>
        new RegExp(
          `<path d="M[\\d.]+ [\\d.]+L[^"]+"[^>]*stroke="${panelSlotColor(slot, TEST_CHART_THEME)}"`
        ).test(svg);
      expect([hasCurve(0), hasCurve(1)]).toEqual(drawn);
      expect(svg.includes('Range too wide to draw')).toBe(!drawn[1]);
      if (drawn[1]) expect(svg).not.toMatch(/>[-\d.]+(?:…|\.\.\.)<\/text>/);
      expect(svg).not.toMatch(/NaN|Infinity/);
    }
  );

  it('names the x axis after the frame and each y axis after its unit', () => {
    const option = optionFor([
      panel(),
      panel({ code: 'ph', name: 'Acidity', unit: null, yDomain: [6.5, 7.3] }),
    ]);
    const axes = Array.isArray(option.yAxis) ? option.yAxis : [option.yAxis];

    expect(option.xAxis).toMatchObject({ name: 'Elapsed hours' });
    expect(axes.map((axis) => axis?.name)).toEqual(['g/L', undefined]);
  });

  it('keeps the aligned event in the x axis title when another event shares its hour 0', () => {
    const { view, ...descriptor } = fixtureDescriptor('a');
    const aligned = runSeries({
      descriptor: { ...descriptor, view: { ...view, frame: 'anchor_relative' } },
    });
    const option = optionFor(
      [panel({ series: [aligned], anchorLabel: 'Unassigned' })],
      TEST_CHART_THEME,
      [{ label: 'Transfer', from: 0, to: 0, kind: 'transfer', everyRun: true }]
    );

    expect(option.xAxis).toMatchObject({ name: 'Hours from Unassigned' });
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

    expect(eventMarkLinesOf(option)).toEqual([{ xAxis: 10, name: 'Induction' }]);
  });

  it('marks an incident without a rule and lists it among the events the card can name', () => {
    const bands: MetricPanelEventBand[] = [
      ...induction,
      { label: 'Foam-out', from: 20, to: 20, kind: 'foam_out' },
    ];
    const option = optionFor([panel()], TEST_CHART_THEME, bands);
    const series = Array.isArray(option.series) ? option.series : [];
    const events = series.find((entry) => entry.id === '__fermplot_compare_events__') as
      | CustomSeriesOption
      | undefined;

    expect(eventMarkLinesOf(option)).toEqual([{ xAxis: 10, name: 'Induction' }]);
    expect(events?.data).toEqual([[10], [20]]);
    expect(
      overlayEventMarkers({ xMode: 'relative', eventBands: bands, xDomain: [0, 48] }, [panel()])
    ).toEqual([
      { hours: 10, label: 'Induction' },
      { hours: 20, label: 'Foam-out', kind: 'foam_out' },
    ]);
  });

  it('draws no bands when no plotted metric can carry run annotations', () => {
    const option = optionFor([panel({ canUseRunAnnotations: false })], TEST_CHART_THEME, induction);

    expect(eventMarkLinesOf(option)).toEqual([]);
  });

  it('drops a clock-mode band that covers most of the overlay’s own axis', () => {
    // The cohort axis is 240 h wide; the overlay plots only 0–12 h, where a 0–11 h band is a tint.
    const option = buildCompareOverlayOption({
      panels: [panel()],
      xDomain: [0, 240],
      xMode: 'clock',
      clockOriginMs: 0,
      eventBands: [
        { label: 'Inoculation', from: 0, to: 11 },
        { label: 'Induction', from: 5, to: 6 },
      ],
      theme: TEST_CHART_THEME,
    });

    expect(eventMarkLinesOf(option)).toMatchObject([{ xAxis: 5, name: 'Induction' }]);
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
    const markers = scatterSeriesOf(option);
    expect(markers).toHaveLength(3);
    expect(markers).toMatchObject([
      { data: [[12, 2]], yAxisIndex: 0, itemStyle: { color: panelSlotColor(0, TEST_CHART_THEME) } },
      { data: [[0, 1]], yAxisIndex: 0, symbol: 'circle', itemStyle: { color: 'transparent' } },
      { data: [[24, 3]], yAxisIndex: 0, symbol: 'diamond', itemStyle: { color: 'transparent' } },
    ]);
    expect(runSeriesOf(option)).toEqual([]);
  });
});
