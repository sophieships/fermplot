import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import * as echarts from 'echarts/core';
import { describe, expect, it, vi } from 'vitest';
import { platformApi } from 'zrender/lib/core/platform.js';

import { seriesOf } from '@/__tests__/chart-series';
import { eventLabelWidthPx, PANEL_RIGHT_PX, PANEL_Y_GUTTER_PX } from '../event-label-placement';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  metricPanelLogOmissions,
  PANEL_WIDTH,
  PANEL_X_AXIS_BAND_PX,
  panelSlotColor,
} from '../metric-panel-option';
import { RUN_EVENT_SERIES_ID } from '../run-event-markers';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';
import {
  metricPanelInput as input,
  renderedTexts,
  renderMetricPanelSvg as renderSvg,
} from './fixtures/metric-panel-svg';

function lineSeries(option: ReturnType<typeof buildMetricPanelOption>): LineSeriesOption {
  const line = seriesOf(option).find((entry) => entry.id !== RUN_EVENT_SERIES_ID);
  if (!line) throw new Error('expected a metric series');
  return line as LineSeriesOption;
}

function annotationSeries(option: ReturnType<typeof buildMetricPanelOption>) {
  return seriesOf(option).find((entry) => entry.id === RUN_EVENT_SERIES_ID);
}

// A rule is a vertical path in the event colour; a leader is the slanted one that joins a
// slid label to the top of its rule.
function eventGeometry(svg: string) {
  const paths = [
    ...svg.matchAll(
      new RegExp(
        `<path d="M(-?[\\d.]+) (-?[\\d.]+)L(-?[\\d.]+) (-?[\\d.]+)"[^>]*stroke="${TEST_CHART_THEME.event}"`,
        'g'
      )
    ),
  ].map((match) => match.slice(1, 5).map(Number));
  const rules = paths
    .filter(([x1, , x2]) => x1 === x2)
    .map(([x, y1, , y2]) => ({ x, top: Math.min(y1, y2) }));
  const leaders = paths.filter(([x1, , x2]) => x1 !== x2).map(([from, , to]) => ({ from, to }));
  const labels = [
    ...svg.matchAll(
      new RegExp(
        `<text[^>]*x="(-?[\\d.]+)" y="(-?[\\d.]+)" fill="${TEST_CHART_THEME.event}"[^>]*>([^<]+)<`,
        'g'
      )
    ),
  ]
    .map((match) => {
      const left = Number(match[1]);
      return {
        text: match[3],
        baseline: Number(match[2]),
        left,
        right: left + eventLabelWidthPx(match[3], TEST_CHART_THEME.sans),
      };
    })
    .sort((a, b) => a.left - b.left);
  return { rules, leaders, labels };
}

type EventGeometry = ReturnType<typeof eventGeometry>;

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

  it('draws one thin solid event rule per event, on its own annotation series', () => {
    const option = buildMetricPanelOption(input());
    const annotation = annotationSeries(option);

    expect(annotation?.markLine?.data).toHaveLength(2);
    expect(annotation?.markLine?.lineStyle).toMatchObject({ type: 'solid', width: 1 });
    expect(annotation?.markLine?.lineStyle?.color).toBe(TEST_CHART_THEME.event);
  });

  it('writes every event label above the plot, where no curve is drawn', () => {
    const { rules, labels } = eventGeometry(
      renderSvg(buildMetricPanelOption(input({ xMode: 'clock' })))
    );

    expect(labels.map((label) => label.text)).toEqual(['Inoculation', 'Feed start']);
    for (const label of labels) expect(label.baseline).toBeLessThan(rules[0].top);
  });

  it('names the x axis after the event at hour 0 and leaves its rule unlabelled', () => {
    const svg = renderSvg(buildMetricPanelOption(input()));
    const { rules, labels } = eventGeometry(svg);

    expect(rules).toHaveLength(2);
    expect(labels.map((label) => label.text)).toEqual(['Feed start']);
    expect(renderedTexts(svg)).toContain('Hours from inoculation');
  });

  it('keeps the cohort axis title when a band only starts at hour 0', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          xDomain: [-10, 20],
          events: [],
          eventBands: [
            { label: 'Feed start', from: -6, to: 0, everyRun: true },
            { label: 'Antifoam', from: 0, to: 4, everyRun: true },
          ],
          xAxisName: 'Hours from feed start',
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual([
      'Feed start',
      'Antifoam',
    ]);
    expect(renderedTexts(svg)).toContain('Hours from feed start');
  });

  it.each([
    [true, 'Hours from induction', ['Harvest']],
    [false, 'Elapsed hours', ['Induction', 'Harvest']],
  ])(
    'names the cohort axis after a rule at hour 0 only when every run records it (%s)',
    (everyRun, title, labels) => {
      const svg = renderSvg(
        buildMetricPanelOption(
          input({
            events: [],
            eventBands: [
              { label: 'Induction', from: 0, to: 0, everyRun },
              { label: 'Harvest', from: 40, to: 44, everyRun: true },
            ],
            xAxisName: 'Elapsed hours',
          })
        )
      );

      expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual(labels);
      expect(renderedTexts(svg)).toContain(title);
    }
  );

  it('labels events that share hour 0 and leaves the axis title as it was', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [
            { hours: 0, label: 'Inoculation' },
            { hours: 0, label: 'Feed start' },
          ],
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual([
      'Inoculation · Feed start',
    ]);
    expect(renderedTexts(svg)).toContain('Elapsed hours');
  });

  it('names the events of one hour in one label on one rule', () => {
    const { rules, labels } = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 0, label: 'Inoculation' },
              { hours: 8.5, label: 'Feed start' },
              { hours: 8.5, label: 'Production start' },
              { hours: 48, label: 'Harvest' },
            ],
          })
        )
      )
    );

    expect(rules).toHaveLength(3);
    expect(labels.map((label) => label.text)).toEqual(['Feed start · Production start', 'Harvest']);
  });

  it('keeps the label of a phase that starts at hour 0', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [{ hours: 0, label: 'Inoculation' }],
          productionBand: null,
          phaseBands: [{ label: 'Batch', from: 0, to: 8 }],
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual(['Batch']);
    expect(renderedTexts(svg)).toContain('Hours from inoculation');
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

  it('puts a label right of its rule and a label at the domain end left of its own', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 7, label: 'Feed start' },
              { hours: 48, label: 'Harvest' },
            ],
          })
        )
      )
    );
    const { rules, labels } = geometry;

    expect(rules).toHaveLength(2);
    expect(labels.map((label) => label.text)).toEqual(['Feed start', 'Harvest']);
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

  it('turns two close labels away from each other on one line', () => {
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
    const { rules, labels } = geometry;

    expect(labels.map(({ text }) => text)).toEqual(['Feed', 'Media']);
    expect(labels[0].right).toBeLessThan(rules[0].x);
    expect(labels[1].left).toBeGreaterThan(rules[1].x);
    expect(new Set(labels.map((label) => label.baseline)).size).toBe(1);
    expect(geometry.leaders).toEqual([]);
    expectNoLabelOverlap(geometry);
  });

  it('slides a label clear of its neighbour and joins it to its rule', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 2, label: 'Feed start' },
              { hours: 9, label: 'Induction' },
            ],
          })
        )
      )
    );
    const { rules, labels, leaders } = geometry;

    expect(labels.map(({ text }) => text)).toEqual(['Feed start', 'Induction']);
    expect(new Set(labels.map((label) => label.baseline)).size).toBe(1);
    expectNoLabelOverlap(geometry);
    expect(leaders).toHaveLength(1);
    expect(leaders[0].from).toBeCloseTo(rules[1].x, 0);
    expect(leaders[0].to).toBeCloseTo(labels[1].left, 0);
  });

  it('leaves a label out rather than run its leader far under the label before it', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 2, label: 'Feed start' },
              { hours: 4, label: 'Induction' },
            ],
          })
        )
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed start']);
    expect(geometry.rules).toHaveLength(2);
    expect(geometry.leaders).toEqual([]);
  });

  it('places the labels again beside their rules when the panel is zoomed', () => {
    const events = ['Acid', 'Base', 'Feed', 'Salt', 'Trace', 'Vit'].map((label, i) => ({
      hours: 46 + i,
      label,
    }));
    const option = buildMetricPanelOption(
      input({ xDomain: [0, 96], productionBand: null, events })
    );
    const whole = eventGeometry(renderSvg(option));
    const zoomed = eventGeometry(renderSvg(option, PANEL_WIDTH, [45, 52]));

    expect(whole.labels.length).toBeLessThan(events.length);
    expect(zoomed.labels.map(({ text }) => text)).toEqual(events.map(({ label }) => label));
    expectInsidePlot(zoomed);
    expectNoLabelOverlap(zoomed);
  });

  it('fits the process events of a 48 h run on one line', () => {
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

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed start', 'Induction', 'Harvest']);
    expect(new Set(geometry.labels.map((label) => label.baseline)).size).toBe(1);
    expectNoLabelOverlap(geometry);
    expectInsidePlot(geometry);
  });

  it('keeps adjacent pairs inside the plot at both edges', () => {
    const render = (events: MetricPanelInput['events']) =>
      eventGeometry(
        renderSvg(buildMetricPanelOption(input({ xDomain: [0, 96], productionBand: null, events })))
      );
    const start = render([
      { hours: 1, label: 'Transfer' },
      { hours: 12, label: 'Feed' },
    ]);
    const end = render([
      { hours: 84, label: 'Feed' },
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

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed', 'Media']);
    expectInsidePlot(geometry, width);
    expectNoLabelOverlap(geometry);
  });

  it('turns several labels to make room for the last', () => {
    const width = 313;
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 48],
            productionBand: null,
            events: [
              { hours: 25, label: 'Feed start' },
              { hours: 36, label: 'Sample' },
              { hours: 43, label: 'Harvest' },
            ],
          })
        ),
        width
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed start', 'Sample', 'Harvest']);
    expectInsidePlot(geometry, width);
    expectNoLabelOverlap(geometry);
  });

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
});

describe('event kinds', () => {
  it('marks an incident hanging from the top of the plot, with no rule or label', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          xDomain: [0, 48],
          productionBand: null,
          events: [
            { hours: 12, label: 'Induction', kind: 'induction' },
            { hours: 20, label: 'Antifoam addition', kind: 'antifoam_addition' },
          ],
        })
      )
    );
    const geometry = eventGeometry(svg);
    const marks = [
      ...svg.matchAll(
        new RegExp(
          `<path d="M(-?[\\d.]+) (-?[\\d.]+)L(-?[\\d.]+) (-?[\\d.]+)L(-?[\\d.]+) (-?[\\d.]+)Z"[^>]*fill="${TEST_CHART_THEME.event}"`,
          'g'
        )
      ),
    ].map((match) => match.slice(1, 7).map(Number));

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Induction']);
    expect(geometry.rules).toHaveLength(1);
    expect(marks).toHaveLength(1);
    const [, baseY, , , tipX, tipY] = marks[0];
    expect(baseY).toBeCloseTo(geometry.rules[0].top, 0);
    expect(tipY).toBeGreaterThan(baseY);
    const plotWidth = PANEL_WIDTH - PANEL_Y_GUTTER_PX - PANEL_RIGHT_PX;
    expect(Math.abs(tipX - geometry.rules[0].x - ((20 - 12) / 48) * plotWidth)).toBeLessThan(1);
  });

  it('draws an incident mark over an assay point at the top of a log plot', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          points: [],
          assayPoints: [{ hours: 20, value: 9.6, quality: 'good', observation: 'S-1' }],
          yScale: 'log',
          yDomain: [1, 10],
          productionBand: null,
          events: [{ hours: 20, label: 'Foam out', kind: 'foam_out' }],
        })
      )
    );
    const mark = svg.search(
      new RegExp(
        `<path d="M[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+Z"[^>]*fill="${TEST_CHART_THEME.event}"`
      )
    );
    const point = svg.search(/<path d="M1 0A1 1 0 1 1 1 -0\.0001"/);

    expect(point).toBeGreaterThan(-1);
    expect(mark).toBeGreaterThan(point);
  });

  it('labels a milestone before an unrecognised event beside it', () => {
    const geometry = eventGeometry(
      renderSvg(
        buildMetricPanelOption(
          input({
            xDomain: [0, 96],
            productionBand: null,
            events: [
              { hours: 70, label: 'Media change', kind: 'unassigned' },
              { hours: 71.5, label: 'Feed start', kind: 'feed_start' },
            ],
          })
        ),
        200
      )
    );

    expect(geometry.labels.map(({ text }) => text)).toEqual(['Feed start']);
    expect(geometry.rules).toHaveLength(2);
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
