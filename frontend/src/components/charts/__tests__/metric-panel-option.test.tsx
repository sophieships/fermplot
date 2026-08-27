import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';

// The panel component is imported below only for the echarts.use() call it makes at module
// load, which is what these options are checked against. Standing in for the React wrapper
// keeps that import off happy-dom's unpaintable canvas.
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import '../metric-panel';
import {
  EVENT_LABEL_PAD_PX,
  estimatedTextLengthPx,
  PANEL_LABEL_SIZE_PX,
  placeEventLabels,
} from '../event-label-placement';
import { PANEL_Y_GUTTER_PX } from '../event-label-placement';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  PANEL_CHART_HEIGHT_PX,
  PANEL_PLOT_HEIGHT_PX,
  PANEL_WIDTH,
  PANEL_X_AXIS_BAND_PX,
  panelSlotColor,
  panelXAxisLabel,
} from '../metric-panel-option';
import { RUN_EVENT_SERIES_ID } from '../run-event-markers';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';

// SVG rather than canvas because happy-dom cannot paint a 2d context. As elsewhere in this
// folder, this only proves anything while vitest gives the file its own module registry --
// echarts.use() is process-wide.
echarts.use([SVGRenderer]);

function input(overrides: Partial<MetricPanelInput> = {}): MetricPanelInput {
  return {
    metricName: 'Acidity (pH)',
    unit: null,
    points: [
      [0, 7.05],
      [12, 6.98],
      [24, null],
      [36, 6.9],
      [48, 6.88],
    ],
    assayPoints: [],
    events: [
      { hours: 0, label: 'Inoculation' },
      { hours: 8, label: 'Feed start' },
    ],
    productionBand: { from: 12, to: 48 },
    xDomain: [0, 48],
    plotWidthPx: PANEL_WIDTH,
    xMode: 'relative',
    runStartMs: Date.UTC(2026, 7, 17, 2, 0, 0),
    slot: 0,
    theme: TEST_CHART_THEME,
    ...overrides,
  };
}

/** The option's series, narrowed past ECharts' `SeriesOption | SeriesOption[]` union. */
function seriesOf(option: ReturnType<typeof buildMetricPanelOption>) {
  const series = option.series;
  if (!Array.isArray(series)) throw new Error('expected an array of series');
  return series as (LineSeriesOption | ScatterSeriesOption)[];
}

function lineSeries(option: ReturnType<typeof buildMetricPanelOption>): LineSeriesOption {
  const line = seriesOf(option).find((entry) => entry.id !== RUN_EVENT_SERIES_ID);
  if (!line) throw new Error('expected a metric series');
  return line as LineSeriesOption;
}

function annotationSeries(option: ReturnType<typeof buildMetricPanelOption>) {
  return seriesOf(option).find((entry) => entry.id === RUN_EVENT_SERIES_ID);
}

/** Render the option through the SVG renderer, which is the only DOM a test can read. */
function renderSvg(option: ReturnType<typeof buildMetricPanelOption>, width = PANEL_WIDTH): string {
  const container = document.createElement('div');
  const chart = echarts.init(container, undefined, {
    renderer: 'svg',
    width,
    height: PANEL_CHART_HEIGHT_PX,
  });
  try {
    chart.setOption(option);
    return container.innerHTML;
  } finally {
    chart.dispose();
  }
}

/**
 * Screen x of every event rule and of every rotated event label in a rendered panel.
 *
 * The only way to prove which side of its rule a label lands on: ECharts resolves the
 * markLine label position into a rotation matrix, and the side is a property of that
 * matrix and the label's alignment together, not of the position string.
 */
function eventGeometry(svg: string) {
  const rules = [
    ...svg.matchAll(
      new RegExp(
        `<path d="M([\\d.]+) [\\d.]+L[\\d.]+ [\\d.]+"[^>]*stroke="${TEST_CHART_THEME.event}"`,
        'g'
      )
    ),
  ].map((match) => Number(match[1]));
  // A rotated label is the only <text> ECharts writes as a matrix; ticks are translates.
  const labels = [
    ...svg.matchAll(
      /<text[^>]*transform="matrix\(0,-1,1,0,(-?[\d.]+),(-?[\d.]+)\)"[^>]*>([^<]+)</g
    ),
  ].map((match) => ({ x: Number(match[1]), y: Number(match[2]), text: match[3] }));
  return { rules, labels };
}

type EventGeometry = ReturnType<typeof eventGeometry>;

function labelBox(label: EventGeometry['labels'][number], ruleX: number) {
  const bandWidth = PANEL_LABEL_SIZE_PX + 2 * EVENT_LABEL_PAD_PX;
  const right =
    label.x > ruleX
      ? label.x + PANEL_LABEL_SIZE_PX + EVENT_LABEL_PAD_PX
      : label.x + EVENT_LABEL_PAD_PX;
  return {
    left: right - bandWidth,
    right,
    top: label.y,
    bottom: label.y + estimatedTextLengthPx(label.text),
  };
}

function expectNoLabelOverlap({ rules, labels }: EventGeometry) {
  const boxes = labels.map((label, index) => labelBox(label, rules[index]));
  for (let left = 0; left < boxes.length; left += 1) {
    for (let right = left + 1; right < boxes.length; right += 1) {
      const a = boxes[left];
      const b = boxes[right];
      expect(a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom).toBe(
        false
      );
    }
  }
}

describe('buildMetricPanelOption', () => {
  it('never smooths, never animates and never joins across a gap', () => {
    const option = buildMetricPanelOption(input());
    const line = lineSeries(option);

    expect(option.animation).toBe(false);
    expect(line.smooth).toBe(false);
    expect(line.connectNulls).toBe(false);
  });

  it('scales the y axis to the metric rather than to zero', () => {
    // pH lives in a narrow band far from zero; a zero-anchored axis draws it as a straight
    // line across the top of a 150px plot.
    const option = buildMetricPanelOption(input());

    expect(option.yAxis).toMatchObject({ type: 'value', scale: true });
  });

  it('keeps the x domain the grid gave it, on every panel', () => {
    // `scale: false` is the point: a niced domain would leave two panels of one grid
    // showing different spans, and the shared cursor would mean two different t.
    const option = buildMetricPanelOption(input({ xDomain: [0, 312] }));

    expect(option.xAxis).toMatchObject({ min: 0, max: 312, scale: false });
  });

  it('draws one event rule per event, on its own annotation series', () => {
    const option = buildMetricPanelOption(input());
    const annotation = annotationSeries(option);

    expect(annotation?.markLine?.data).toHaveLength(2);
    // Solid 1px, not the comparison chart's dashed 1.5: at panel size a dashed rule reads
    // as a dotted series.
    expect(annotation?.markLine?.lineStyle).toMatchObject({ type: 'solid', width: 1 });
    expect(annotation?.markLine?.lineStyle?.color).toBe(TEST_CHART_THEME.event);
  });

  // `insideEndBottom` is "right of the rule": a vertical markLine is rotated a quarter
  // turn, so the label's vertical alignment is what decides its horizontal side.
  it('puts an event label to the right of its rule, clear of the y-axis gutter', () => {
    const option = buildMetricPanelOption(input({ events: [{ hours: 0, label: 'Inoculation' }] }));
    const data = option && annotationSeries(option)?.markLine?.data;

    expect(data).toMatchObject([{ xAxis: 0, label: { position: 'insideEndBottom' } }]);
  });

  // Right of a rule in the last quarter of the domain would be drawn off the plot, or
  // squeezed against its right edge -- the design flips the label at 72px from that edge.
  it('flips a label near the end of the domain to the left of its rule', () => {
    const option = buildMetricPanelOption(
      input({
        xDomain: [0, 100],
        events: [
          { hours: 74, label: 'Induction' },
          { hours: 76, label: 'Harvest' },
        ],
      })
    );

    expect(annotationSeries(option)?.markLine?.data).toMatchObject([
      { xAxis: 74, label: { position: 'insideEndBottom' } },
      { xAxis: 76, label: { position: 'insideEndTop' } },
    ]);
  });

  it('keeps the events off the metric series, so hiding data cannot hide them', () => {
    const option = buildMetricPanelOption(input());

    expect(lineSeries(option).markLine).toBeUndefined();
  });

  it('bands the production phase and nothing else', () => {
    // A hex `--event`, because that is what `globals.css` holds and what the 4% band is
    // re-expressed from; the fixture's colour keywords cannot carry an alpha.
    const option = buildMetricPanelOption(
      input({ theme: { ...TEST_CHART_THEME, event: '#db7028' } })
    );
    const markArea = annotationSeries(option)?.markArea;

    // The style rides on the datum, not on the component: one markArea now carries both
    // this band and Compare's cohort event bands, which are drawn at a different alpha.
    expect(markArea?.data).toEqual([
      // `--event` at 4%, as rgba: the canvas renderer cannot parse `color-mix()`.
      [{ xAxis: 12, itemStyle: { color: 'rgba(219, 112, 40, 0.04)' } }, { xAxis: 48 }],
    ]);
  });

  it('still draws rules and the band on a panel with no line', () => {
    // An assay-only metric has no continuous series at all; the annotation layer is its
    // own series precisely so it survives that.
    const option = buildMetricPanelOption(input({ points: [] }));

    expect(annotationSeries(option)?.markLine?.data).toHaveLength(2);
    expect(annotationSeries(option)?.markArea?.data).toHaveLength(1);
  });

  it('omits the annotation series when there is nothing to annotate', () => {
    const option = buildMetricPanelOption(input({ events: [], productionBand: null }));

    expect(annotationSeries(option)).toBeUndefined();
  });

  it('splits assay points by quality into a filled and a hollow mark', () => {
    const option = buildMetricPanelOption(
      input({
        assayPoints: [
          { hours: 0, value: 7, quality: 'good' },
          { hours: 24, value: 6.9, quality: 'suspect' },
          { hours: 48, value: 6.8, quality: 'bad' },
        ],
      })
    );
    const scatters = seriesOf(option).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );

    expect(scatters).toHaveLength(2);
    // Filled in the series colour, ringed in `--card` so it reads on top of its own line.
    expect(scatters[0].itemStyle).toMatchObject({
      color: TEST_CHART_THEME.series[0],
      borderColor: TEST_CHART_THEME.card,
    });
    expect(scatters[0].data).toHaveLength(1);
    // Hollow, not a second colour: the flag has to survive greyscale. Suspect and bad are
    // both "flagged" here -- the glyph in the hover card is what tells them apart.
    expect(scatters[1].itemStyle).toMatchObject({ color: 'transparent' });
    expect(scatters[1].data).toHaveLength(2);
    expect(scatters[1].symbolSize).toBeGreaterThan(Number(scatters[0].symbolSize));
  });

  it('takes its colour from the plot slot, not from the metric', () => {
    const first = buildMetricPanelOption(input({ slot: 0 }));
    const third = buildMetricPanelOption(input({ slot: 2 }));

    expect(lineSeries(first).itemStyle?.color).toBe(TEST_CHART_THEME.series[0]);
    expect(lineSeries(third).itemStyle?.color).toBe(TEST_CHART_THEME.series[2]);
    // The ninth panel wraps rather than running out of colours.
    expect(panelSlotColor(8, TEST_CHART_THEME)).toBe(TEST_CHART_THEME.series[0]);
  });

  it('re-themes without a stylesheet, because it is pure in the theme', () => {
    const dark = buildMetricPanelOption(input({ theme: TEST_DARK_CHART_THEME }));

    expect(lineSeries(dark).itemStyle?.color).toBe(TEST_DARK_CHART_THEME.series[0]);
    expect(annotationSeries(dark)?.markLine?.lineStyle?.color).toBe(TEST_DARK_CHART_THEME.event);
  });

  it('reserves the design geometry: 34px gutter, 150px plot, 18px x band', () => {
    const option = buildMetricPanelOption(input());

    expect(option.grid).toMatchObject({
      left: PANEL_Y_GUTTER_PX,
      bottom: PANEL_X_AXIS_BAND_PX,
      containLabel: false,
    });
    expect(PANEL_CHART_HEIGHT_PX).toBeGreaterThan(PANEL_PLOT_HEIGHT_PX + PANEL_X_AXIS_BAND_PX - 1);
  });

  it('renders no tooltip box of its own', () => {
    // One hover card serves the whole grid; four ECharts tooltips for one cursor is four
    // answers to one question.
    const option = buildMetricPanelOption(input());

    expect(option.tooltip).toMatchObject({ trigger: 'axis', showContent: false });
  });

  it('paints the cursor and its chip in --primary, on the axis itself', () => {
    // On the x axis and not under `tooltip`: a pointer configured through the tooltip is
    // collected only while that tooltip is a live component, and this one shows no
    // content at all.
    const option = buildMetricPanelOption(input());
    const pointer = (
      option.xAxis as unknown as {
        axisPointer: {
          show: boolean;
          lineStyle: { color: string; type: string };
          label: { backgroundColor: string; color: string };
        };
      }
    ).axisPointer;

    expect(pointer.show).toBe(true);
    expect(pointer.lineStyle.color).toBe(TEST_CHART_THEME.primary);
    // Solid: ECharts' own default is dashed, which at panel size reads as a gapped series.
    expect(pointer.lineStyle.type).toBe('solid');
    expect(pointer.label.backgroundColor).toBe(TEST_CHART_THEME.primary);
    expect(pointer.label.color).toBe(TEST_CHART_THEME.primaryForeground);
  });

  it('renders the t = 0 label right of its rule and the last one back inside the plot', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          xDomain: [0, 48],
          productionBand: null,
          events: [
            { hours: 0, label: 'Inoculation' },
            { hours: 46, label: 'Harvest' },
          ],
        })
      )
    );
    const { rules, labels } = eventGeometry(svg);

    expect(rules).toHaveLength(2);
    expect(labels.map((label) => label.text)).toEqual(['Inoculation', 'Harvest']);
    // The t = 0 rule sits on the axis line, so a label to its left is drawn over the y
    // tick labels -- on every panel of the grid at once.
    expect(labels[0].x).toBeGreaterThan(rules[0]);
    expect(labels[0].x).toBeGreaterThanOrEqual(PANEL_Y_GUTTER_PX);
    // The last rule is a few percent from the right edge; its label turns back inward.
    expect(labels[1].x).toBeLessThan(rules[1]);
  });

  it('separates two labels whose rules are 1.5 h apart', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 70, label: 'Feed' },
              { hours: 71.5, label: 'Media' },
            ],
          })
        )
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed', 'Media']);
    expect(geometry.labels[0].x).toBeGreaterThan(geometry.rules[0]);
    expect(geometry.labels[1].x).toBeLessThan(geometry.rules[1]);
    expect(Math.abs(geometry.labels[0].x - geometry.labels[1].x)).toBeGreaterThanOrEqual(
      PANEL_LABEL_SIZE_PX
    );
    expectNoLabelOverlap(geometry);
  });

  it('stacks a third label when both sides of a cluster are taken', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 70, label: 'Feed' },
              { hours: 71, label: 'Media' },
              { hours: 72, label: 'Sample' },
            ],
          })
        )
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed', 'Media', 'Sample']);
    expectNoLabelOverlap(geometry);
    expect(geometry.labels[2].y - geometry.labels[0].y).toBeGreaterThanOrEqual(
      estimatedTextLengthPx(geometry.labels[0].text)
    );
  });

  it('keeps an adjacent pair off the y-axis gutter', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 0, label: 'Inoculation' },
              { hours: 1.5, label: 'Feed' },
            ],
          })
        )
      )
    );

    expect(geometry.labels).toHaveLength(2);
    expect(geometry.labels.every(({ x }) => x >= PANEL_Y_GUTTER_PX)).toBe(true);
    expectNoLabelOverlap(geometry);
  });

  it('keeps an adjacent pair inside the right edge', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 94.5, label: 'Feed' },
              { hours: 96, label: 'Harvest' },
            ],
          })
        )
      )
    );

    expect(geometry.labels).toHaveLength(2);
    expect(
      geometry.labels.every(
        (label, index) => labelBox(label, geometry.rules[index]).right <= PANEL_WIDTH
      )
    ).toBe(true);
    expectNoLabelOverlap(geometry);
  });

  it('holds at a narrow panel', () => {
    const width = 200;
    const render = (events: MetricPanelInput['events']) =>
      eventGeometry(
        renderSvg(
          buildMetricPanelOption(
            input({ xDomain: [0, 96], productionBand: null, events, plotWidthPx: width })
          ),
          width
        )
      );
    const middle = render([
      { hours: 70, label: 'Feed' },
      { hours: 71.5, label: 'Media' },
    ]);
    const start = render([
      { hours: 0, label: 'Inoculation' },
      { hours: 1.5, label: 'Feed' },
    ]);

    expect(middle.labels.map(({ text }) => text)).toEqual(['Feed', 'Media']);
    expect(start.labels.map(({ text }) => text)).toEqual(['Inoculation', 'Feed']);
    expect(middle.labels[0].x).toBeGreaterThan(middle.rules[0]);
    expect(middle.labels[1].x).toBeLessThan(middle.rules[1]);
    expect(Math.abs(middle.labels[0].x - middle.labels[1].x)).toBeGreaterThanOrEqual(
      PANEL_LABEL_SIZE_PX
    );
    expect(start.labels.every(({ x }) => x >= PANEL_Y_GUTTER_PX)).toBe(true);
    expectNoLabelOverlap(middle);
    expectNoLabelOverlap(start);
  });

  // `max` is hard, so ECharts labels the domain end as well as the last round hour, and
  // at 313px they touch: `60 64`. The design labels neither.
  it('does not label the domain end, and keeps the one at t = 0', () => {
    const svg = renderSvg(buildMetricPanelOption(input({ xDomain: [0, 64] })));
    const ticks = [...svg.matchAll(/font-family: monospace;[^>]*>([^<]+)</g)].map(
      (match) => match[1]
    );

    expect(ticks).toContain('0');
    expect(ticks).not.toContain('64');
  });

  it('keeps every tick inside the panel it is drawn in', () => {
    const svg = renderSvg(buildMetricPanelOption(input({ xDomain: [0, 312] })));
    const xs = [...svg.matchAll(/\bx="(-?[\d.]+)"/g)].map((match) => Number(match[1]));

    expect(xs.length).toBeGreaterThan(0);
    for (const x of xs) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(PANEL_WIDTH);
    }
  });
});

describe('placeEventLabels', () => {
  it.each([
    [0, 'insideEndBottom'],
    [60, 'insideEndBottom'],
    [75, 'insideEndBottom'],
    [76, 'insideEndTop'],
    [100, 'insideEndTop'],
  ])('places a rule at t=%i as %s', (hours, position) => {
    expect(placeEventLabels([{ hours, label: 'Event' }], [0, 100], PANEL_WIDTH)[0].position).toBe(
      position
    );
  });

  it('reads the fraction of the domain, not the absolute hour', () => {
    // The same hour is early in a long run and late in a short one.
    expect(
      placeEventLabels([{ hours: 80, label: 'Event' }], [0, 400], PANEL_WIDTH)[0].position
    ).toBe('insideEndBottom');
    expect(
      placeEventLabels([{ hours: 80, label: 'Event' }], [0, 90], PANEL_WIDTH)[0].position
    ).toBe('insideEndTop');
  });

  it('keeps a label off the gutter when the domain has collapsed to a point', () => {
    // One sample, so every rule is the axis line; left would be over the tick labels.
    expect(
      placeEventLabels([{ hours: 12, label: 'Event' }], [12, 12], PANEL_WIDTH)[0].position
    ).toBe('insideEndBottom');
  });
});

describe('panelXAxisLabel', () => {
  it('labels elapsed hours as whole hours', () => {
    expect(panelXAxisLabel(186.4, 'relative', Date.UTC(2026, 0, 1))).toBe('186');
  });

  it('swaps the label for wall-clock time rather than adding a second axis', () => {
    const label = panelXAxisLabel(24, 'clock', Date.UTC(2026, 0, 1, 0, 0, 0));

    expect(label).not.toBe('24');
    expect(label).toMatch(/\d/);
  });

  it('falls back to hours for a run with no absolute start', () => {
    // Most runs arrive as a CSV of elapsed hours; there is no origin to convert against,
    // and a guessed one would put every event at the wrong time of day.
    expect(panelXAxisLabel(24, 'clock', null)).toBe('24');
  });
});

describe('buildMetricPanelOption — a cohort on one panel (#569)', () => {
  const cohort: MetricPanelInput['series'] = [
    {
      key: 'run-a',
      name: 'run_1001_clean',
      slot: 0,
      points: [
        [0, 1],
        [24, 3],
      ],
    },
    {
      key: 'run-b',
      name: 'run_1002_do_probe_spike',
      slot: 1,
      points: [
        [0, 2],
        [24, 9],
      ],
    },
    // Slot 8 wraps to `--chart-1`, which is why it is drawn dashed: twelve runs share
    // eight colours, and a repeated colour has to be told apart by something.
    { key: 'run-c', name: 'run_1003_ph_probe_flatline', slot: 8, dashed: true, points: [[0, 4]] },
  ];

  it("draws one line per run, each in the run's own slot colour", () => {
    const option = buildMetricPanelOption(input({ points: [], series: cohort }));
    const lines = seriesOf(option).filter(
      (entry) => entry.type === 'line' && entry.id !== RUN_EVENT_SERIES_ID
    );

    expect(lines.map((line) => line.name)).toEqual([
      'run_1001_clean',
      'run_1002_do_probe_spike',
      'run_1003_ph_probe_flatline',
    ]);
    expect(lines.map((line) => line.itemStyle?.color)).toEqual([
      panelSlotColor(0, TEST_CHART_THEME),
      panelSlotColor(1, TEST_CHART_THEME),
      panelSlotColor(8, TEST_CHART_THEME),
    ]);
  });

  it('dashes the runs past the eighth, which are reusing a colour', () => {
    const option = buildMetricPanelOption(input({ points: [], series: cohort }));
    const lines = seriesOf(option).filter(
      (entry) => entry.type === 'line' && entry.id !== RUN_EVENT_SERIES_ID
    ) as LineSeriesOption[];

    expect(lines[0].lineStyle?.type).toBeUndefined();
    expect(lines[2].lineStyle?.type).toEqual([6, 3]);
  });

  it('holds the shared y extent so a panel reads run to run', () => {
    const option = buildMetricPanelOption(input({ points: [], series: cohort, yDomain: [0, 10] }));

    expect(option.yAxis).toMatchObject({ min: 0, max: 10 });
  });

  it('lets a metric keep its own extent when no cohort domain is given', () => {
    const option = buildMetricPanelOption(input());

    expect(option.yAxis).not.toHaveProperty('min');
    expect(option.yAxis).toMatchObject({ scale: true });
  });

  it('bands an event across the cohort instead of ruling it once per run', () => {
    const option = buildMetricPanelOption(
      input({
        theme: { ...TEST_CHART_THEME, event: '#db7028' },
        events: [],
        productionBand: null,
        eventBands: [{ label: 'Induction', from: 8, to: 14 }],
      })
    );
    const annotation = annotationSeries(option);

    // 6%, two points above the phase band: it is the only band on Compare.
    expect(annotation?.markArea?.data).toEqual([
      [{ xAxis: 8, itemStyle: { color: 'rgba(219, 112, 40, 0.06)' } }, { xAxis: 14 }],
    ]);
    // One label, on the leading edge — where the earliest run in the cohort did it.
    expect(annotation?.markLine?.data).toMatchObject([{ xAxis: 8, name: 'Induction' }]);
  });

  it('collapses a band the cohort agrees on to a single rule', () => {
    // Aligning to induction re-zeroes every run at its own, so min and max meet at 0.
    const option = buildMetricPanelOption(
      input({
        events: [],
        productionBand: null,
        eventBands: [{ label: 'Induction', from: 0, to: 0 }],
      })
    );
    const annotation = annotationSeries(option);

    expect(annotation?.markArea).toBeUndefined();
    expect(annotation?.markLine?.data).toMatchObject([{ xAxis: 0, name: 'Induction' }]);
  });
});
