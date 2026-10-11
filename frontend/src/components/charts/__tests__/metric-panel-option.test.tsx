import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';

// Mocked: happy-dom cannot paint a canvas. The panel import is only for its echarts.use().
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import '../metric-panel';
import { formatElapsedHours } from '@/lib/format-measurement';
import {
  EVENT_LABEL_PAD_PX,
  estimatedTextLengthPx,
  PANEL_LABEL_SIZE_PX,
  PANEL_Y_GUTTER_PX,
  placeEventLabels,
} from '../event-label-placement';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  metricPanelLogOmissions,
  PANEL_CHART_HEIGHT_PX,
  PANEL_WIDTH,
  PANEL_X_AXIS_BAND_PX,
  panelCursorLabel,
  panelSlotColor,
  panelXAxisLabel,
  zonedClockLabel,
} from '../metric-panel-option';
import { RUN_EVENT_SERIES_ID } from '../run-event-markers';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';

// SVG: happy-dom cannot paint a 2d context. echarts.use() is process-wide, so these
// assertions only hold while vitest gives this file its own module registry.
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
    flaggedPoints: [],
    events: [
      { hours: 0, label: 'Inoculation' },
      { hours: 8, label: 'Feed start' },
    ],
    productionBand: { from: 12, to: 48 },
    xDomain: [0, 48],
    plotWidthPx: PANEL_WIDTH,
    xMode: 'relative',
    clockOriginMs: Date.UTC(2026, 7, 17, 2, 0, 0),
    slot: 0,
    theme: TEST_CHART_THEME,
    ...overrides,
  };
}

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

// Which side of its rule a label lands on is only readable from the rendered matrix and
// alignment together, not from the position string.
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

  it('keeps the x domain the grid gave it, on every panel', () => {
    const option = buildMetricPanelOption(input({ xDomain: [0, 312] }));

    expect(option.xAxis).toMatchObject({ min: 0, max: 312, scale: false });
  });

  it('draws one event rule per event, on its own annotation series', () => {
    const option = buildMetricPanelOption(input());
    const annotation = annotationSeries(option);

    expect(annotation?.markLine?.data).toHaveLength(2);
    expect(annotation?.markLine?.lineStyle).toMatchObject({ type: 'solid', width: 1 });
    expect(annotation?.markLine?.lineStyle?.color).toBe(TEST_CHART_THEME.event);
  });

  // `insideEndBottom` is right of the rule: a vertical markLine is rotated a quarter turn.
  it('puts an event label to the right of its rule, clear of the y-axis gutter', () => {
    const option = buildMetricPanelOption(input({ events: [{ hours: 0, label: 'Inoculation' }] }));
    const data = option && annotationSeries(option)?.markLine?.data;

    expect(data).toMatchObject([{ xAxis: 0, label: { position: 'insideEndBottom' } }]);
  });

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
    // A hex `--event`: the fixture's colour keywords cannot carry an alpha.
    const option = buildMetricPanelOption(
      input({ theme: { ...TEST_CHART_THEME, event: '#db7028' } })
    );
    const markArea = annotationSeries(option)?.markArea;

    expect(markArea?.data).toEqual([
      // `--event` at 4%, as rgba: the canvas renderer cannot parse `color-mix()`.
      [{ xAxis: 12, itemStyle: { color: 'rgba(219, 112, 40, 0.04)' } }, { xAxis: 48 }],
    ]);
  });

  it('still draws rules and the band on a panel with no line', () => {
    const option = buildMetricPanelOption(input({ points: [] }));

    expect(annotationSeries(option)?.markLine?.data).toHaveLength(2);
    expect(annotationSeries(option)?.markArea?.data).toHaveLength(1);
  });

  it('omits the annotation series when there is nothing to annotate', () => {
    const option = buildMetricPanelOption(input({ events: [], productionBand: null }));

    expect(annotationSeries(option)).toBeUndefined();
  });

  it('breaks and shades a server-marked gap in a metric panel', () => {
    const option = buildMetricPanelOption(
      input({
        points: [
          [0, 1],
          [1, 2],
          [7, null],
          [7, 3],
        ],
        gapSpans: [{ from: 1, to: 7 }],
        events: [],
        productionBand: null,
        theme: { ...TEST_CHART_THEME, mutedForeground: '#57646f' },
      })
    );

    expect(lineSeries(option).data).toContainEqual([7, null]);
    expect(annotationSeries(option)?.markArea?.data).toEqual([
      [{ xAxis: 1, itemStyle: { color: 'rgba(87, 100, 111, 0.08)' } }, { xAxis: 7 }],
    ]);
  });

  it('splits assay points by quality: filled, hollow, and hollow apart', () => {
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

    expect(scatters).toHaveLength(3);
    expect(scatters[0].itemStyle).toMatchObject({
      color: TEST_CHART_THEME.series[0],
      borderColor: TEST_CHART_THEME.card,
    });
    expect(scatters[0].data).toHaveLength(1);
    expect(scatters.slice(1).map((entry) => entry.data)).toEqual([[[24, 6.9]], [[48, 6.8]]]);
    // The contract names one symbol per quality, assay points included: a `bad` result drawn
    // as the suspect circle is separable only in the hover card and the table.
    expect(scatters[1].symbol).not.toBe(scatters[2].symbol);
    expect(scatters[1].itemStyle).toMatchObject({ color: 'transparent' });
    expect(scatters[1].symbolSize).toBeGreaterThan(Number(scatters[0].symbolSize));
  });

  it('draws an invalidated point on its own symbol, in the slot colour', () => {
    const option = buildMetricPanelOption(
      input({
        flaggedPoints: [
          { hours: 12, value: 6.98, quality: 'suspect' },
          { hours: 36, value: 6.9, quality: 'bad' },
        ],
      })
    );
    const scatters = seriesOf(option).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );

    expect(scatters).toHaveLength(2);
    expect(scatters[0].data).toEqual([[12, 6.98]]);
    expect(scatters[1].data).toEqual([[36, 6.9]]);
    expect(scatters[0].symbol).not.toBe(scatters[1].symbol);
    for (const scatter of scatters) {
      expect(scatter.itemStyle).toMatchObject({
        color: 'transparent',
        borderColor: TEST_CHART_THEME.series[0],
      });
    }
  });

  it('takes its colour from the plot slot, not from the metric', () => {
    const first = buildMetricPanelOption(input({ slot: 0 }));
    const third = buildMetricPanelOption(input({ slot: 2 }));

    expect(lineSeries(first).itemStyle?.color).toBe(TEST_CHART_THEME.series[0]);
    expect(lineSeries(third).itemStyle?.color).toBe(TEST_CHART_THEME.series[2]);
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
  });

  it('renders no tooltip box of its own', () => {
    const option = buildMetricPanelOption(input());

    expect(option.tooltip).toMatchObject({ trigger: 'axis', showContent: false });
  });

  it('paints the cursor and its chip in --primary, on the axis itself', () => {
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
    expect(labels[0].x).toBeGreaterThan(rules[0]);
    expect(labels[0].x).toBeGreaterThanOrEqual(PANEL_Y_GUTTER_PX);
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
    expect(
      placeEventLabels([{ hours: 80, label: 'Event' }], [0, 400], PANEL_WIDTH)[0].position
    ).toBe('insideEndBottom');
    expect(
      placeEventLabels([{ hours: 80, label: 'Event' }], [0, 90], PANEL_WIDTH)[0].position
    ).toBe('insideEndTop');
  });

  it('keeps a label off the gutter when the domain has collapsed to a point', () => {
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
    expect(
      panelXAxisLabel(26, 'clock', Date.UTC(2026, 0, 1, 7), {
        locale: 'en-US',
        timeZone: 'America/Los_Angeles',
      })
    ).toBe('Jan 2, 01:00 AM');
  });

  it('falls back to hours for a run with no absolute start', () => {
    expect(panelXAxisLabel(24, 'clock', null)).toBe('24');
  });
});

describe('zonedClockLabel', () => {
  it('ends the wall-clock time with the zone it is read in', () => {
    expect(
      zonedClockLabel(26, Date.UTC(2026, 0, 1, 7), {
        locale: 'en-US',
        timeZone: 'America/Los_Angeles',
      })
    ).toBe('Jan 2, 01:00 AM PST');
  });
});

describe('panelCursorLabel (#894)', () => {
  it('reads the cursor time to the decimal the hover card shows', () => {
    expect(panelCursorLabel(16.47, 'relative', null)).toBe(formatElapsedHours(16.47));
    expect(panelCursorLabel(16.47, 'relative', null)).toBe('16.5 h');
  });

  it('puts the same time in the crosshair badge as in the card header', () => {
    const badge = (
      buildMetricPanelOption(input()).xAxis as unknown as {
        axisPointer: { label: { formatter: (params: { value: number }) => string } };
      }
    ).axisPointer.label.formatter({ value: 16.47 });

    expect(badge).toBe(formatElapsedHours(16.47));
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
      gapSpans: [],
      flaggedPoints: [],
    },
    {
      key: 'run-b',
      name: 'run_1002_do_probe_spike',
      slot: 1,
      points: [
        [0, 2],
        [24, 9],
      ],
      gapSpans: [],
      flaggedPoints: [],
    },
    {
      key: 'run-c',
      name: 'run_1003_ph_probe_flatline',
      slot: 8,
      dashed: true,
      points: [[0, 4]],
      gapSpans: [],
      flaggedPoints: [],
    },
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

    expect(annotation?.markArea?.data).toEqual([
      [{ xAxis: 8, itemStyle: { color: 'rgba(219, 112, 40, 0.06)' } }, { xAxis: 14 }],
    ]);
    expect(annotation?.markLine?.data).toMatchObject([{ xAxis: 8, name: 'Induction' }]);
  });

  it('collapses a band the cohort agrees on to a single rule', () => {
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

describe('buildMetricPanelOption — a logarithmic y axis (#803)', () => {
  const mixed: [number, number | null][] = [
    [0, 1],
    [12, 0],
    [24, null],
    [36, -2],
    [48, 4],
  ];

  it('keeps the linear value axis when no scale is asked for', () => {
    expect(buildMetricPanelOption(input()).yAxis).toMatchObject({ type: 'value', scale: true });
  });

  it('draws base 10 on request', () => {
    expect(buildMetricPanelOption(input({ yScale: 'log' })).yAxis).toMatchObject({
      type: 'log',
      logBase: 10,
    });
  });

  it('breaks the curve at a nonpositive value and leaves the stored points alone', () => {
    const points = mixed.map((point) => [...point]) as [number, number | null][];
    const option = buildMetricPanelOption(input({ points, yScale: 'log' }));

    expect(lineSeries(option).data).toEqual([
      [0, 1],
      [12, null],
      [24, null],
      [36, null],
      [48, 4],
    ]);
    expect(points).toEqual(mixed);
  });

  it('drops nonpositive assay and flagged points instead of moving them', () => {
    const option = buildMetricPanelOption(
      input({
        points: [],
        assayPoints: [
          { hours: 0, value: 2, quality: 'good' },
          { hours: 24, value: 0, quality: 'good' },
        ],
        flaggedPoints: [
          { hours: 12, value: 3, quality: 'suspect' },
          { hours: 36, value: -1, quality: 'suspect' },
        ],
        yScale: 'log',
      })
    );
    const scatters = seriesOf(option).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );

    expect(scatters.map((entry) => entry.data)).toEqual([[[0, 2]], [[12, 3]]]);
  });

  it('gives a panel with nothing drawable a safe extent, and renders without a console error', () => {
    const errors: string[] = [];
    const spy = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
      errors.push(args.join(' '));
    });
    const option = buildMetricPanelOption(
      input({
        points: [
          [0, 0],
          [12, -3],
        ],
        events: [],
        productionBand: null,
        yScale: 'log',
      })
    );

    try {
      expect(renderSvg(option)).toContain('<svg');
    } finally {
      spy.mockRestore();
    }
    expect(option.yAxis).toMatchObject({ type: 'log', min: 1, max: 10 });
    expect(errors).toEqual([]);
  });

  it('drops a nonpositive shared bound rather than clamping it', () => {
    const option = buildMetricPanelOption(input({ yDomain: [0, 10], yScale: 'log' }));

    expect(option.yAxis).not.toHaveProperty('min');
    expect(option.yAxis).toMatchObject({ max: 10 });
  });

  it('counts curve and assay readings without counting flagged annotations again', () => {
    expect(
      metricPanelLogOmissions(
        input({
          points: mixed,
          assayPoints: [{ hours: 0, value: 0, quality: 'good' }],
          flaggedPoints: [{ hours: 12, value: 0, quality: 'suspect' }],
        })
      )
    ).toEqual({ omitted: 3, drawn: 2 });
  });
});
