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
import { RUN_EVENT_SERIES_ID } from '../run-event-markers';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  PANEL_CHART_HEIGHT_PX,
  PANEL_PLOT_HEIGHT_PX,
  PANEL_X_AXIS_BAND_PX,
  PANEL_Y_GUTTER_PX,
  panelSlotColor,
  panelXAxisLabel,
} from '../metric-panel-option';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';

// SVG rather than canvas because happy-dom cannot paint a 2d context. As elsewhere in this
// folder, this only proves anything while vitest gives the file its own module registry --
// echarts.use() is process-wide.
echarts.use([SVGRenderer]);

const PANEL_WIDTH = 313;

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
      { hours: 0, label: 'inoculation' },
      { hours: 8, label: 'feed_start' },
    ],
    productionBand: { from: 12, to: 48 },
    xDomain: [0, 48],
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
function renderSvg(option: ReturnType<typeof buildMetricPanelOption>): string {
  const container = document.createElement('div');
  const chart = echarts.init(container, undefined, {
    renderer: 'svg',
    width: PANEL_WIDTH,
    height: PANEL_CHART_HEIGHT_PX,
  });
  try {
    chart.setOption(option);
    return container.innerHTML;
  } finally {
    chart.dispose();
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

    expect(markArea?.data).toEqual([[{ xAxis: 12 }, { xAxis: 48 }]]);
    // `--event` at 4%, as rgba: the canvas renderer cannot parse `color-mix()`.
    expect(markArea?.itemStyle?.color).toBe('rgba(219, 112, 40, 0.04)');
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
