import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';
import { platformApi } from 'zrender/lib/core/platform.js';

// Mocked: happy-dom cannot paint a canvas. The panel import is only for its echarts.use().
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import { seriesOf } from '@/__tests__/chart-series';
import { formatElapsedHours } from '@/lib/format-measurement';
import {
  eventLabelWidthPx,
  PANEL_RIGHT_PX,
  PANEL_Y_GUTTER_PX,
  placeEventLabels,
} from '../event-label-placement';
import { showPanelCursor } from '../metric-panel';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  metricPanelLogOmissions,
  nearestPlottedHours,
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

// A label's side of its rule is read from its anchor: `start` text runs right of the point.
function eventGeometry(svg: string) {
  const rules = [
    ...svg.matchAll(
      new RegExp(
        `<path d="M([\\d.]+) ([\\d.]+)L[\\d.]+ ([\\d.]+)"[^>]*stroke="${TEST_CHART_THEME.event}"`,
        'g'
      )
    ),
  ].map((match) => ({ x: Number(match[1]), top: Math.min(Number(match[2]), Number(match[3])) }));
  const labels = [
    ...svg.matchAll(
      new RegExp(
        `<text[^>]*text-anchor="(start|end)"[^>]*x="(-?[\\d.]+)"[^>]*transform="translate\\((-?[\\d.]+) (-?[\\d.]+)\\)"[^>]*fill="${TEST_CHART_THEME.event}"[^>]*>([^<]+)<`,
        'g'
      )
    ),
  ].map((match) => {
    const anchor = Number(match[3]) + Number(match[2]);
    const width = eventLabelWidthPx(match[5], TEST_CHART_THEME.sans);
    return {
      text: match[5],
      baseline: Number(match[4]),
      left: match[1] === 'start' ? anchor : anchor - width,
      right: match[1] === 'start' ? anchor + width : anchor,
    };
  });
  return { rules, labels };
}

type EventGeometry = ReturnType<typeof eventGeometry>;

function renderedTexts(svg: string): string[] {
  return [...svg.matchAll(/<text[^>]*>([^<]+)</g)].map((match) => match[1]);
}

/** The y tick labels from the bottom of the axis up. */
function yTickLabels(svg: string): string[] {
  return [
    ...svg.matchAll(
      new RegExp(
        `<text[^>]*text-anchor="end"[^>]*monospace[^>]*transform="translate\\(${PANEL_Y_GUTTER_PX - 8} ([\\d.]+)\\)"[^>]*>([^<]+)<`,
        'g'
      )
    ),
  ]
    .map((match) => ({ y: Number(match[1]), text: match[2] }))
    .sort((left, right) => right.y - left.y)
    .map(({ text }) => text);
}

function expectNoLabelOverlap({ labels }: EventGeometry) {
  for (let left = 0; left < labels.length; left += 1) {
    for (let right = left + 1; right < labels.length; right += 1) {
      const a = labels[left];
      const b = labels[right];
      expect(a.baseline === b.baseline && a.left < b.right && b.left < a.right).toBe(false);
    }
  }
}

function expectInsidePlot({ labels }: EventGeometry, width = PANEL_WIDTH) {
  for (const label of labels) {
    expect(label.left).toBeGreaterThanOrEqual(PANEL_Y_GUTTER_PX);
    expect(label.right).toBeLessThanOrEqual(width - PANEL_RIGHT_PX);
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

  it('fits the y axis to its readings with room above the maximum, on whole steps', () => {
    const option = buildMetricPanelOption(
      input({
        points: [
          [0, 300],
          [12, 1200],
          [48, 1200],
        ],
      })
    );

    expect(option.yAxis).toMatchObject({ min: 200, max: 1400, interval: 200 });
  });

  it('fits the y axis to the readings inside the x window only', () => {
    const option = buildMetricPanelOption(
      input({
        xDomain: [5, 25],
        points: [
          [0, 5],
          [10, 1],
          [20, 2],
          [30, 50],
        ],
      })
    );

    expect(option.yAxis).toMatchObject({ min: 1, max: 2.5, interval: 0.5 });
  });

  it('labels every tick on one interval, the zero baseline included', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          points: [
            [0, 0],
            [48, 24],
          ],
        })
      )
    );

    expect(yTickLabels(svg)).toEqual(['0', '10', '20', '30']);
  });

  it('prints five- and six-glyph decimal ticks whole instead of cutting them to an ellipsis', () => {
    // happy-dom has no canvas, so zrender would measure a mono glyph at 1em; the browser's
    // JetBrains Mono advance is 0.6em (7.2px at 12px). A font only this test uses keeps
    // zrender's width cache from carrying these widths into other tests.
    const theme = { ...TEST_CHART_THEME, mono: "'Browser Mono', monospace" };
    const measureText = platformApi.measureText;
    echarts.setPlatformAPI({
      measureText: (text: string, font?: string) =>
        font?.includes('Browser Mono')
          ? ({ width: 0.6 * Number(/(\d+)px/.exec(font)?.[1]) * text.length } as TextMetrics)
          : measureText(text, font),
    });
    const ticks = (low: number, high: number) =>
      yTickLabels(
        renderSvg(
          buildMetricPanelOption(
            input({
              theme,
              points: [
                [12, low],
                [36, high],
              ],
            })
          )
        )
      );
    try {
      expect(ticks(0.052, 0.058)).toEqual(['0.052', '0.054', '0.056', '0.058', '0.06']);
      expect(ticks(0.0125, 0.0135)).toEqual(['0.0125', '0.013', '0.0135', '0.014']);
    } finally {
      echarts.setPlatformAPI({ measureText });
    }
  });

  it('names the x axis after what the hours count from, and the y axis after the unit', () => {
    const texts = renderedTexts(
      renderSvg(buildMetricPanelOption(input({ unit: 'g/L', xAxisName: 'Hours from inoculation' })))
    );

    expect(texts).toContain('Hours from inoculation');
    expect(texts).toContain('g/L');
  });

  it('names the x axis clock time in clock mode, and leaves a unitless y axis untitled', () => {
    const texts = renderedTexts(
      renderSvg(buildMetricPanelOption(input({ metricName: 'pH', unit: null, xMode: 'clock' })))
    );

    expect(texts).toContain('Clock time');
    expect(texts).not.toContain('pH');
  });

  it('draws one thin solid event rule per event, on its own annotation series', () => {
    const option = buildMetricPanelOption(input());
    const annotation = annotationSeries(option);

    expect(annotation?.markLine?.data).toHaveLength(2);
    expect(annotation?.markLine?.lineStyle).toMatchObject({ type: 'solid', width: 1 });
    expect(annotation?.markLine?.lineStyle?.color).toBe(TEST_CHART_THEME.event);
  });

  it('writes every event label above the plot, where no curve is drawn', () => {
    const { rules, labels } = eventGeometry(renderSvg(buildMetricPanelOption(input())));

    expect(labels.map((label) => label.text)).toEqual(['Inoculation', 'Feed start']);
    for (const label of labels) expect(label.baseline).toBeLessThan(rules[0].top);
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
    // A ring smaller than the filled point would vanish into it when the two coincide.
    expect(scatters[1].symbolSize).toBeGreaterThan(Number(scatters[0].symbolSize));
  });

  it('draws a censored assay result at its bound on an open triangle', () => {
    const option = buildMetricPanelOption(
      input({
        assayPoints: [
          { hours: 0, value: 7, quality: 'good' },
          { hours: 24, value: 10.04, quality: 'good', censoring: 'left' },
          { hours: 48, value: 0.264, quality: 'suspect', censoring: 'right' },
        ],
      })
    );
    const scatters = seriesOf(option).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );

    expect(scatters.map((entry) => entry.data)).toEqual([[[0, 7]], [[24, 10.04]], [[48, 0.264]]]);
    const [, below, above] = scatters;
    for (const marker of [below, above]) {
      expect(marker.symbol).toBe('triangle');
      expect(marker.itemStyle).toMatchObject({ color: 'transparent' });
    }
    expect(below.symbolRotate).not.toBe(above.symbolRotate);
  });

  it('draws a good assay point as large as Overlay does, 10 px across', () => {
    const option = buildMetricPanelOption(
      input({ assayPoints: [{ hours: 6, value: 7, quality: 'good' }] })
    );
    const [scatter] = seriesOf(option).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );

    expect(Number(scatter.symbolSize)).toBeGreaterThanOrEqual(10);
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

  it('reserves the gutter and the x band the tick labels and the axis title need', () => {
    const option = buildMetricPanelOption(input());

    expect(option.grid).toMatchObject({
      left: PANEL_Y_GUTTER_PX,
      bottom: PANEL_X_AXIS_BAND_PX,
      outerBoundsMode: 'none',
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

  it('draws one cursor time on every linked panel, whatever each panel sampled (#1267)', () => {
    const charts = [
      input({
        points: [
          [0, 7],
          [23, 6.9],
          [48, 6.8],
        ],
      }),
      input({ points: [], assayPoints: [{ hours: 12, value: 0.1, quality: 'good' }] }),
      input({ points: [], assayPoints: [{ hours: 36, value: 0.4, quality: 'good' }] }),
    ].map((panelInput) => {
      const chart = echarts.init(document.createElement('div'), undefined, {
        renderer: 'svg',
        width: PANEL_WIDTH,
        height: PANEL_CHART_HEIGHT_PX,
      });
      chart.setOption(buildMetricPanelOption(panelInput));
      chart.group = 'linked-1267';
      return chart;
    });
    echarts.connect('linked-1267');
    const pointer = (chart: echarts.ECharts) =>
      (chart.getOption().xAxis as { axisPointer: { value?: number; status?: string } }[])[0]
        .axisPointer;
    try {
      for (const chart of charts) showPanelCursor(chart, 24);
      expect(charts.map((chart) => pointer(chart))).toEqual(
        Array(3).fill(expect.objectContaining({ value: 24, status: 'show' }))
      );

      for (const chart of charts) showPanelCursor(chart, null);
      expect(charts.map((chart) => pointer(chart).status)).toEqual(['hide', 'hide', 'hide']);
    } finally {
      echarts.disconnect('linked-1267');
      for (const chart of charts) chart.dispose();
    }
  });

  it('puts the t = 0 label right of its rule and a label at the domain end left of its own', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 0, label: 'Inoculation' },
              { hours: 48, label: 'Harvest' },
            ],
          })
        )
      )
    );
    const { rules, labels } = geometry;

    expect(rules).toHaveLength(2);
    expect(labels.map((label) => label.text)).toEqual(['Inoculation', 'Harvest']);
    expect(labels[0].left).toBeGreaterThan(rules[0].x);
    expect(labels[1].right).toBeLessThan(rules[1].x);
    expectInsidePlot(geometry);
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
    expectNoLabelOverlap(geometry);
  });

  it('lifts a label to the second row when both sides of its rule are taken', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 70, label: 'Feed' },
              { hours: 71, label: 'Media' },
            ],
          })
        )
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed', 'Media']);
    expectNoLabelOverlap(geometry);
    expect(new Set(geometry.labels.map((label) => label.baseline)).size).toBe(2);
  });

  it('fits the four process events of a 48 h run across a panel without overlap', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 0, label: 'Inoculation' },
              { hours: 7, label: 'Feed start' },
              { hours: 14, label: 'Induction' },
              { hours: 48, label: 'Harvest' },
            ],
          })
        )
      )
    );

    expect(geometry.labels).toHaveLength(4);
    expectNoLabelOverlap(geometry);
    expectInsidePlot(geometry);
  });

  it('keeps adjacent pairs inside the plot at both edges', () => {
    const render = (events: MetricPanelInput['events']) =>
      eventGeometry(
        renderSvg(buildMetricPanelOption(input({ xDomain: [0, 96], productionBand: null, events })))
      );
    const start = render([
      { hours: 0, label: 'Inoculation' },
      { hours: 1.5, label: 'Feed' },
    ]);
    const end = render([
      { hours: 94.5, label: 'Feed' },
      { hours: 96, label: 'Harvest' },
    ]);

    for (const geometry of [start, end]) {
      expect(geometry.labels).toHaveLength(2);
      expectInsidePlot(geometry);
      expectNoLabelOverlap(geometry);
    }
  });

  it('holds at a narrow panel', () => {
    const width = 200;
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            plotWidthPx: width,
            events: [
              { hours: 0, label: 'Inoculation' },
              { hours: 70, label: 'Feed' },
              { hours: 71.5, label: 'Media' },
            ],
          })
        ),
        width
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Inoculation', 'Feed', 'Media']);
    expectInsidePlot(geometry, width);
    expectNoLabelOverlap(geometry);
  });

  it.each([386, 640])(
    'writes the four events of a 14-day run on one row in a %ipx panel',
    (width) => {
      const geometry = eventGeometry(
        renderSvg(
          buildMetricPanelOption(
            input({
              xDomain: [0, 336],
              productionBand: null,
              plotWidthPx: width,
              events: [
                { hours: 0, label: 'Inoculation' },
                { hours: 72, label: 'Feed start' },
                { hours: 144, label: 'Temperature shift' },
                { hours: 336, label: 'Harvest' },
              ],
            })
          ),
          width
        )
      );

      expect(geometry.labels).toHaveLength(4);
      expect(new Set(geometry.labels.map((label) => label.baseline)).size).toBe(1);
      expectInsidePlot(geometry, width);
      expectNoLabelOverlap(geometry);
    }
  );

  it('draws every rule of a crowded run and only the labels that fit', () => {
    const events = [
      { hours: 46, label: 'Feed start' },
      { hours: 47, label: 'Base addition' },
      { hours: 48, label: 'Temperature shift' },
      { hours: 49, label: 'Antifoam' },
      { hours: 50, label: 'Sample' },
    ];
    const geometry = eventGeometry(
      renderSvg(buildMetricPanelOption(input({ xDomain: [0, 96], productionBand: null, events })))
    );

    expect(geometry.rules).toHaveLength(events.length);
    expect(geometry.labels.length).toBeGreaterThan(0);
    expect(geometry.labels.length).toBeLessThan(events.length);
    expectInsidePlot(geometry);
    expectNoLabelOverlap(geometry);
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
    const xs = [...svg.matchAll(/\bx="(-?[\d.]+)"(?:[^>]*transform="translate\((-?[\d.]+))?/g)].map(
      (match) => Number(match[1]) + Number(match[2] ?? 0)
    );

    expect(xs.length).toBeGreaterThan(0);
    for (const x of xs) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(PANEL_WIDTH);
    }
  });
});

describe('placeEventLabels', () => {
  const place = (
    rules: Parameters<typeof placeEventLabels>[0],
    xDomain: readonly [number, number],
    width = PANEL_WIDTH,
    insets?: Parameters<typeof placeEventLabels>[4]
  ) => placeEventLabels(rules, xDomain, width, TEST_CHART_THEME.sans, insets);

  it.each([
    [0, 'left'],
    [60, 'left'],
    [75, 'left'],
    [76, 'right'],
    [100, 'right'],
  ])('aligns the label of a rule at t=%i to the %s of the label', (hours, align) => {
    expect(place([{ hours, label: 'Event' }], [0, 100])[0].slot?.align).toBe(align);
  });

  it('reads the fraction of the domain, not the absolute hour', () => {
    expect(place([{ hours: 80, label: 'Event' }], [0, 400])[0].slot?.align).toBe('left');
    expect(place([{ hours: 80, label: 'Event' }], [0, 90])[0].slot?.align).toBe('right');
  });

  it('keeps a label off the gutter when the domain has collapsed to a point', () => {
    expect(place([{ hours: 12, label: 'Event' }], [12, 12])[0].slot).toEqual({
      align: 'left',
      row: 0,
    });
  });

  it('places a marker at the end of the domain against the plot inset it is given', () => {
    const [placement] = place([{ hours: 64, label: 'Harvest' }], [0, 64], 400, {
      left: 44,
      right: 44,
    });

    expect(placement.slot).toEqual({ align: 'right', row: 0 });
  });

  it('measures a label in the font it is drawn in', () => {
    const events = [
      { hours: 0, label: 'Inoculation' },
      { hours: 30, label: 'Feed start' },
    ];
    const measureText = platformApi.measureText;
    echarts.setPlatformAPI({
      measureText: (text: string, font?: string) =>
        font?.includes('Wide Sans')
          ? ({ width: 11 * text.length } as TextMetrics)
          : measureText(text, font),
    });
    try {
      const rows = (fontFamily: string) =>
        placeEventLabels(events, [0, 96], PANEL_WIDTH, fontFamily).map(({ slot }) => slot?.row);

      expect(rows(TEST_CHART_THEME.sans)).toEqual([0, 0]);
      expect(rows("'Wide Sans', sans-serif")).toEqual([0, 1]);
    } finally {
      echarts.setPlatformAPI({ measureText });
    }
  });

  it('leaves a label out when both rows are taken on both sides of its rule', () => {
    const placements = place(
      [
        { hours: 46, label: 'Feed start' },
        { hours: 47, label: 'Base addition' },
        { hours: 48, label: 'Temperature shift' },
        { hours: 49, label: 'Antifoam' },
        { hours: 50, label: 'Sample' },
      ],
      [0, 96]
    );

    expect(placements.map(({ label }) => label)).toEqual([
      'Feed start',
      'Base addition',
      'Temperature shift',
      'Antifoam',
      'Sample',
    ]);
    expect(placements.filter(({ slot }) => slot === null).length).toBeGreaterThan(0);
    expect(placements.filter(({ slot }) => slot !== null).length).toBeGreaterThan(0);
  });
});

describe('panelXAxisLabel', () => {
  it('labels elapsed hours as whole hours', () => {
    expect(panelXAxisLabel(186.4, 'relative', Date.UTC(2026, 0, 1))).toBe('186');
  });

  it('swaps the label for wall-clock time rather than adding a second axis', () => {
    expect(
      panelXAxisLabel(26, 'clock', Date.UTC(2026, 0, 1, 7), {
        timeZone: 'America/Los_Angeles',
      })
    ).toBe('2 Jan, 01:00');
  });

  it('falls back to hours for a run with no absolute start', () => {
    expect(panelXAxisLabel(24, 'clock', null)).toBe('24');
  });
});

describe('zonedClockLabel', () => {
  it('ends the wall-clock time with the zone it is read in', () => {
    expect(
      zonedClockLabel(26, Date.UTC(2026, 0, 1, 7), {
        timeZone: 'America/Los_Angeles',
      })
    ).toBe('2 Jan, 01:00 GMT-8');
  });
});

describe('nearestPlottedHours (#1267)', () => {
  it('snaps to the nearest drawn reading or assay and skips gaps', () => {
    const panel = input({
      points: [
        [0, 7],
        [10, null],
        [20, 6.9],
      ],
      assayPoints: [{ hours: 13, value: 6.95, quality: 'good' }],
    });

    expect([9, 11, 17, 40].map((hours) => nearestPlottedHours(panel, hours, [0, 48]))).toEqual([
      13, 13, 20, 20,
    ]);
  });

  it('ignores readings outside the visible window', () => {
    const panel = input({
      points: [
        [0, 7],
        [10, 6.9],
        [20, 6.8],
        [30, 6.7],
      ],
    });

    expect(nearestPlottedHours(panel, 12.5, [12, 24])).toBe(20);
    expect(nearestPlottedHours(panel, 25, [24, 26])).toBe(25);
  });

  it('keeps the pointer time on a panel that plots nothing', () => {
    expect(nearestPlottedHours(input({ points: [] }), 7.25, [0, 48])).toBe(7.25);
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
      slot: 0,
      dash: 1,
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
      panelSlotColor(0, TEST_CHART_THEME),
    ]);
  });

  it('dashes a run that shares a color with an earlier one', () => {
    const option = buildMetricPanelOption(input({ points: [], series: cohort }));
    const lines = seriesOf(option).filter(
      (entry) => entry.type === 'line' && entry.id !== RUN_EVENT_SERIES_ID
    ) as LineSeriesOption[];

    expect(lines.map((line) => line.lineStyle)).toEqual([
      { width: 1.5 },
      { width: 1.5 },
      { width: 1.5, type: [6, 3], cap: 'round' },
    ]);
  });

  it('fades every run but the highlighted one', () => {
    const option = buildMetricPanelOption(
      input({
        points: [],
        series: cohort.map((entry) => ({ ...entry, dimmed: entry.key !== 'run-b' })),
      })
    );
    const lines = seriesOf(option).filter(
      (entry) => entry.type === 'line' && entry.id !== RUN_EVENT_SERIES_ID
    ) as LineSeriesOption[];

    expect(lines.map((line) => line.lineStyle?.opacity)).toEqual([0.15, 1, 0.15]);
  });

  it('rounds the shared y extent out to whole steps above its maximum', () => {
    const option = buildMetricPanelOption(input({ points: [], series: cohort, yDomain: [0, 10] }));

    expect(option.yAxis).toMatchObject({ min: 0, max: 15, interval: 5 });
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
