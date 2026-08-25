import { LineChart } from 'echarts/charts';
import {
  AxisPointerComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it } from 'vitest';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import {
  type RunComparisonMetric,
  type RunComparisonResponse,
  RunComparisonResponseSchema,
} from '@/lib/validation/runs.schema';
import {
  buildComparisonChartOption,
  formatComparisonTooltip,
  metricLabel,
} from '../lib/comparison-chart-options';

// The same registration `comparison-charts.tsx` makes, except SVG for the
// renderer -- happy-dom cannot paint a 2d context. Registering here rather than
// importing that module keeps React and echarts-for-react out of this file.
echarts.use([
  AxisPointerComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  DataZoomComponent,
  LineChart,
  SVGRenderer,
]);

function metric(overrides: Partial<RunComparisonMetric> = {}): RunComparisonMetric {
  return {
    variable_name: 'AGITATION',
    variable_display_name: 'Agitation (RPM)',
    units: ['RPM'],
    run_ids: [],
    ...overrides,
  };
}

describe('metricLabel', () => {
  it('does not repeat a unit the CSV column name already carried', () => {
    // #537: the compare metric chips and the small-multiple panel subtitles both read
    // `Agitation (RPM) (RPM)`.
    expect(metricLabel(metric())).toBe('Agitation (RPM)');
  });

  it('still appends the unit to a name that does not carry it', () => {
    expect(metricLabel(metric({ variable_display_name: 'Agitation' }))).toBe('Agitation (RPM)');
  });

  it('lists every unit when runs disagree on the symbol', () => {
    // The name's `(RPM)` is one of this metric's own units, so the joined list replaces it
    // rather than being printed after it.
    expect(metricLabel(metric({ units: ['RPM', '1/min'] }))).toBe('Agitation (RPM, 1/min)');
  });

  it('leaves a unitless metric as its bare name', () => {
    expect(metricLabel(metric({ variable_display_name: 'pH', units: [] }))).toBe('pH');
  });
});

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
/** First sample of every absolute-mode fixture below, and the tooltip's expected header. */
const FIRST_SAMPLE_UTC = Date.UTC(2026, 4, 1, 6, 0, 0);

/**
 * A one-series comparison sampled every `stepHours` from `FIRST_SAMPLE_UTC`, parsed
 * through the response schema so the fixture cannot drift from what the API sends.
 */
function comparison(
  mode: 'absolute' | 'relative',
  { samples = 24, stepHours = 1 } = {}
): RunComparisonResponse {
  const points = Array.from({ length: samples }, (_, index) => ({
    time_hours: index * stepHours,
    ts_utc: new Date(FIRST_SAMPLE_UTC + index * stepHours * 3_600_000).toISOString(),
    value: 0.5 + index * 0.1,
    quality: 'good' as const,
  }));
  return RunComparisonResponseSchema.parse({
    request: { run_ids: [RUN_ID], alignment: mode, max_points_per_series: 1000 },
    alignment: {
      mode,
      x_field: mode === 'absolute' ? 'ts_utc' : 'time_hours',
      sparse: true,
      interpolation: 'none',
    },
    runs: [{ id: RUN_ID, name: 'Run A', status: 'completed', created_at: '2026-05-01T00:00:00Z' }],
    metrics: [
      {
        variable_name: 'OD600',
        variable_display_name: 'OD600',
        units: ['AU'],
        run_ids: [RUN_ID],
      },
    ],
    series: [
      {
        run_id: RUN_ID,
        variable_name: 'OD600',
        variable_display_name: 'OD600',
        unit: 'AU',
        points,
        point_count: points.length,
        downsampled: false,
      },
    ],
    missing_series: [],
    warnings: [],
  });
}

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
});

function renderChart(option: ReturnType<typeof buildComparisonChartOption>) {
  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);
  const chart = echarts.init(container, undefined, { renderer: 'svg', width: 1000, height: 400 });
  charts.push(chart);
  chart.setOption({ ...option, animation: false });
  return { chart, container };
}

/**
 * The tick labels of one axis, left to right (or top to bottom). zrender anchors
 * x-axis ticks and the axis name at their middle and y-axis ticks at their end,
 * so the axis name is the only text the x filter has to drop.
 */
function tickLabels(container: HTMLElement, axis: 'x' | 'y', axisName?: string): string[] {
  return [...container.querySelectorAll('text')]
    .filter((node) => node.getAttribute('text-anchor') === (axis === 'x' ? 'middle' : 'end'))
    .map((node) => ({
      text: node.textContent ?? '',
      at: Number(
        /translate\(([-\d.]+) ([-\d.]+)\)/.exec(node.getAttribute('transform') ?? '')?.[
          axis === 'x' ? 1 : 2
        ] ?? 0
      ),
    }))
    .filter((label) => label.text !== axisName)
    .sort((a, b) => a.at - b.at)
    .map((label) => label.text);
}

function xTicks(
  mode: 'absolute' | 'relative',
  span: { samples?: number; stepHours?: number } = {}
) {
  const option = buildComparisonChartOption(comparison(mode, span), TEST_CHART_THEME);
  const { container } = renderChart(option);
  const axisName = (option.xAxis as { name: string }).name;
  return tickLabels(container, 'x', axisName);
}

describe('buildComparisonChartOption absolute-mode x axis', () => {
  it('labels an intraday range with UTC clock times, not epoch milliseconds', () => {
    // #548: the numeric tick formatter ran on the time axis too, so every tick
    // read `1.79e+12`. The samples start at 06:00 UTC, which is the previous
    // day locally wherever this test runs.
    const ticks = xTicks('absolute');

    expect(ticks.some((tick) => tick.includes('e+'))).toBe(false);
    expect(ticks).toContain('08:00');
    expect(ticks).toContain('20:00');
  });

  it('names the month on a range wide enough for day-level ticks', () => {
    // ECharts' own day-level default is the bare day number, which reads as a
    // number on an axis named `Timestamp (UTC)`.
    expect(xTicks('absolute', { samples: 40, stepHours: 6 })).toContain('May 3');
  });

  it('falls back to months and years across a multi-year corpus', () => {
    const ticks = xTicks('absolute', { samples: 60, stepHours: 24 * 12 });

    expect(ticks).toContain('2027');
    expect(ticks.some((tick) => /^[A-Z][a-z]{2}$/.test(tick))).toBe(true);
  });

  it('leaves relative-mode ticks numeric', () => {
    expect(xTicks('relative')).toEqual(['0', '5', '10', '15', '20', '25']);
  });

  it('leaves the value axis numeric in absolute mode', () => {
    const { container } = renderChart(
      buildComparisonChartOption(comparison('absolute'), TEST_CHART_THEME)
    );

    // Numeric, and scaled to the data: the axis no longer reaches down to a zero
    // no sample is anywhere near (rule 2 of `lib/chart-rules.ts`).
    expect(tickLabels(container, 'y')).toEqual(['3', '2.5', '2', '1.5', '1', '0.5']);
  });

  it('heads the tooltip with the sample UTC timestamp', () => {
    // The tooltip and the axis-pointer label read the time scale directly rather
    // than through the tick formatter, so UTC there rides on `useUTC` (#548).
    const { chart, container } = renderChart(
      buildComparisonChartOption(comparison('absolute'), TEST_CHART_THEME)
    );
    chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: 0 });

    const tooltips = [...container.querySelectorAll('div')].map((node) => node.textContent ?? '');
    expect(tooltips.some((text) => text.startsWith('2026-05-01 06:00:00'))).toBe(true);
  });
});

describe('formatComparisonTooltip', () => {
  const units = new Map([['Run A - OD600 (AU)', 'AU']]);

  it('heads a relative comparison with the elapsed time and units every value', () => {
    const html = formatComparisonTooltip(
      [
        {
          axisValue: 18.46,
          marker: '<span></span>',
          seriesName: 'Run A - OD600 (AU)',
          value: [18.46, 0.123456],
        },
      ],
      units,
      false
    );

    expect(html).toContain('t = 18.5 h');
    expect(html).toContain('0.1235 AU');
  });

  // #548: the timestamp is ECharts' own, formatted under `useUTC`; reformatting
  // the epoch here would put the viewer's local zone on a UTC axis.
  it("keeps ECharts' UTC label as the header in absolute mode", () => {
    const html = formatComparisonTooltip(
      [
        {
          axisValue: 1_777_000_000_000,
          axisValueLabel: '2026-05-01 06:00:00',
          seriesName: 'Run A - OD600 (AU)',
          value: [1_777_000_000_000, 0.5],
        },
      ],
      units,
      true
    );

    expect(html.startsWith('2026-05-01 06:00:00')).toBe(true);
  });

  it('escapes a series name built from run and metric names', () => {
    const html = formatComparisonTooltip(
      [{ axisValue: 0, seriesName: '<img src=x>', value: [0, 1] }],
      units,
      false
    );

    expect(html).not.toContain('<img');
  });
});
