import type { LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import type { ToolboxComponentOption } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { makeSample } from '@/__tests__/fixtures/run';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureAssayReadFields,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';

// Mocked: happy-dom cannot paint a canvas. The chart import is only for its echarts.use().
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="run-time-series-chart" />,
}));

import '../run-time-series-chart';
import type { KindedRunEventSummary, RunDataResponse } from '@/lib/api/endpoints/runs';
import type { ChartTheme } from '@/lib/chart-theme';
import { NO_VALUE } from '@/lib/format-measurement';
import type { Quality } from '@/lib/validation/common.schema';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import type { YAxisScale } from '../metric-panel-option';
import { RUN_CHART_HEIGHT_CLASS } from '../run-chart-height';
import {
  buildRunTimeSeriesOption,
  formatRunTooltip,
  type RunTimeSeriesOption,
} from '../run-time-series-option';
import type { RunAssayOverlay, RunTimeSeriesSeries } from '../run-time-series-options';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';
import {
  fourUnitRun,
  narrowBandRun,
  singleUnitRun,
  sixUnitRun,
  syntheticRuns,
} from './fixtures/synthetic-runs';

// SVG: happy-dom cannot paint a 2d context. echarts.use() is process-wide, so these
// assertions only hold while vitest gives this file its own module registry.
echarts.use([SVGRenderer]);

const RENDER_WIDTH = 1200;

/** A height read out of `RUN_CHART_HEIGHT_CLASS`, so this file cannot hold a stale copy. */
function heightFromClass(pattern: RegExp): number {
  const match = pattern.exec(RUN_CHART_HEIGHT_CLASS);
  if (!match) throw new Error(`no height matching ${pattern} in ${RUN_CHART_HEIGHT_CLASS}`);
  return Number(match[1]);
}

const RENDER_HEIGHT = heightFromClass(/(?:^|\s)md:h-\[(\d+)px\]/);

const PHONE_HEIGHT = heightFromClass(/(?:^|\s)h-\[(\d+)px\]/);

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
  vi.restoreAllMocks();
});

function optionFor(
  data: (typeof syntheticRuns)[number],
  overrides: {
    theme?: ChartTheme;
    width?: number | null;
    axisScales?: ReadonlyMap<AxisId, YAxisScale>;
    showLegend?: boolean;
    xDomain?: [number, number];
    seriesSlots?: ReadonlyMap<string, number>;
  } = {}
): RunTimeSeriesOption {
  return buildRunTimeSeriesOption(data, defaultAxisAssignment(data.variables), {
    theme: overrides.theme ?? TEST_CHART_THEME,
    width: overrides.width ?? null,
    axisScales: overrides.axisScales,
    showLegend: overrides.showLegend,
    xDomain: overrides.xDomain,
    seriesSlots: overrides.seriesSlots,
  });
}

function yAxes(option: RunTimeSeriesOption): Array<Record<string, unknown>> {
  return option.yAxis as Array<Record<string, unknown>>;
}

function lineSeries(option: RunTimeSeriesOption): RunTimeSeriesSeries[] {
  return option.series as RunTimeSeriesSeries[];
}

// ECharts reports each missing module once per process, so the first setOption is the
// only one that can observe it: every render here must go through this helper.
function renderExpectingNoMissingModules(
  option: RunTimeSeriesOption,
  width = RENDER_WIDTH,
  height = RENDER_HEIGHT
): HTMLElement {
  const errors: string[] = [];
  const spy = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    errors.push(args.join(' '));
  });

  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);

  try {
    const chart = echarts.init(container, undefined, {
      renderer: 'svg',
      width,
      height,
    });
    charts.push(chart);
    chart.setOption({ ...option, animation: false });
  } finally {
    spy.mockRestore();
  }

  expect(errors).toEqual([]);
  return container;
}

describe('buildRunTimeSeriesOption axes', () => {
  it.each([
    ['four distinct units', fourUnitRun, 4],
    ['a single unit', singleUnitRun, 1],
    ['six units capped at four axes', sixUnitRun, 4],
  ])('renders one axis per unit for %s', (_name, data, expected) => {
    expect(yAxes(optionFor(data))).toHaveLength(expected);
  });

  it('names each axis after the unit it carries', () => {
    expect(yAxes(optionFor(fourUnitRun)).map((axis) => axis.name)).toEqual([
      'Dissolved Oxygen (%)',
      'pH (pH)',
      'OD600 (AU)',
      'Temperature (°C)',
    ]);
  });

  it('falls back to variable names on the axis that absorbed the overflow', () => {
    expect(yAxes(optionFor(sixUnitRun))[3].name).toBe('Temperature, Glucose, Agitation');
  });

  it('points every series at the axis holding its unit', () => {
    expect(lineSeries(optionFor(fourUnitRun)).map((entry) => entry.yAxisIndex)).toEqual([
      0, 1, 2, 3,
    ]);
    expect(lineSeries(optionFor(sixUnitRun)).map((entry) => entry.yAxisIndex)).toEqual([
      0, 1, 2, 3, 3, 3,
    ]);
  });

  it('places the extra axes on the right, each further out than the last', () => {
    const axes = yAxes(optionFor(fourUnitRun, { width: 1200 }));

    expect(axes.map((axis) => axis.position)).toEqual(['left', 'right', 'right', 'right']);
    expect(axes.map((axis) => axis.offset)).toEqual([0, 0, expect.any(Number), expect.any(Number)]);
    expect(Number(axes[3].offset)).toBeGreaterThan(Number(axes[2].offset));
    expect(Number(axes[2].offset)).toBeGreaterThan(0);
  });

  it('rules the plot from the first axis only', () => {
    expect(yAxes(optionFor(fourUnitRun)).map((axis) => axis.splitLine)).toMatchObject([
      { show: true },
      { show: false },
      { show: false },
      { show: false },
    ]);
  });
});

describe('buildRunTimeSeriesOption grid', () => {
  it('reserves a right gutter for the extra axes and none for a lone one', () => {
    const single = optionFor(singleUnitRun, { width: 1200 }).grid as {
      left: number;
      right: number;
    };
    const four = optionFor(fourUnitRun, { width: 1200 }).grid as { left: number; right: number };

    expect(single).toMatchObject({ left: 60, right: 16 });
    expect(four.left).toBe(single.left);
    expect(four.right).toBeGreaterThan(single.right);
  });

  it('shows the slider end labels only when a right axis leaves room for them', () => {
    const sliderOf = (option: ReturnType<typeof optionFor>) =>
      (option.dataZoom as { type: string; showDetail?: boolean }[]).find(
        (entry) => entry.type === 'slider'
      );

    expect(sliderOf(optionFor(singleUnitRun, { width: 358 }))?.showDetail).toBe(false);
    expect(sliderOf(optionFor(fourUnitRun, { width: 1200 }))?.showDetail).toBe(true);
  });

  it('leaves room for the extra axes before the container is measured', () => {
    const unmeasured = optionFor(fourUnitRun).grid as { right: number };
    const single = optionFor(singleUnitRun).grid as { left: number; right: number };

    expect(unmeasured.right).toBeGreaterThan(single.right);
  });
});

// ECharts draws a `nameLocation: 'middle'` y-axis name with a rotation matrix whose e/f
// is its position; the legend draws the same strings upright, without one.
function axisNameXs(container: HTMLElement): number[] {
  return [...container.querySelectorAll('text')]
    .map((text) => /^matrix\(0,-1,1,0,([-\d.]+),/.exec(text.getAttribute('transform') ?? ''))
    .filter((match): match is RegExpExecArray => match !== null)
    .map((match) => Number(match[1]));
}

interface MediaUnit {
  query?: { maxWidth?: number; minWidth?: number };
  option: Record<string, unknown> & { legend: Record<string, unknown> };
}

function mediaUnits(option: RunTimeSeriesOption): [MediaUnit, MediaUnit] {
  const media = option.media as MediaUnit[];
  expect(media).toHaveLength(2);
  return [media[0], media[1]];
}

function legendOf(chart: echarts.ECharts): Record<string, unknown> {
  const legend = (chart.getOption() as { legend: Record<string, unknown>[] }).legend[0];
  const { selected, ...rest } = legend;
  void selected;
  return rest;
}

function xAxisNameCenterY(container: HTMLElement): number {
  const node = [...container.querySelectorAll('text')].find(
    (text) => text.textContent === 'Time (h)'
  );
  if (!node) throw new Error('the x axis drew no name');
  const transform = node.getAttribute('transform') ?? '';
  const match = /translate\([-\d.]+ ([-\d.]+)\)/.exec(transform);
  if (!match) throw new Error(`the x axis name is not translated: ${transform}`);
  return Number(match[1]);
}

// 30px filler, 7px edge gap, 7px brush handle (`dataZoom/SliderZoomView.js:60-63,145-151`).
const SLIDER_TOP_FROM_BOTTOM_PX = 44;

const NAME_HALF_HEIGHT_PX = 6;

describe('buildRunTimeSeriesOption bottom band', () => {
  it.each([
    ['a phone-height canvas', PHONE_HEIGHT],
    ['a desktop-height canvas', RENDER_HEIGHT],
  ])('keeps the x-axis name clear of the zoom slider on %s', (_name, height) => {
    const container = renderExpectingNoMissingModules(
      optionFor(fourUnitRun, { width: 390 }),
      390,
      height
    );

    expect(xAxisNameCenterY(container) + NAME_HALF_HEIGHT_PX).toBeLessThan(
      height - SLIDER_TOP_FROM_BOTTOM_PX
    );
  });

  it('leaves the plot most of the phone canvas', () => {
    const { bottom, top } = optionFor(fourUnitRun, { width: 390 }).grid as {
      bottom: number;
      top: number;
    };

    expect(PHONE_HEIGHT - bottom - top).toBeGreaterThan(PHONE_HEIGHT / 2);
  });

  it('drops the slider band when the slider is not drawn', () => {
    const withoutSlider = buildRunTimeSeriesOption(
      fourUnitRun,
      defaultAxisAssignment(fourUnitRun.variables),
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH, drawsZoomSlider: false }
    ).grid as { bottom: number };
    const withSlider = optionFor(fourUnitRun, { width: RENDER_WIDTH }).grid as { bottom: number };

    expect(withoutSlider.bottom).toBeLessThan(withSlider.bottom);
  });
});

describe('buildRunTimeSeriesOption legend on a narrow canvas', () => {
  it('elides the labels below the cutoff and leaves them whole above it', () => {
    const [narrow, wide] = mediaUnits(optionFor(fourUnitRun));

    expect(narrow.query).toEqual({ maxWidth: 600 });
    expect(narrow.option.legend).toMatchObject({
      textStyle: { width: 120, overflow: 'truncate' },
      tooltip: { show: true },
    });
    expect(wide.query).toBeUndefined();
    expect(wide.option.legend).toMatchObject({
      textStyle: { width: undefined, overflow: 'none' },
      tooltip: { show: false },
    });
  });

  // The `+ 0.5` row is the one a `minWidth: cutoff + 1` unit would miss: ECharts then
  // applies nothing and the narrow truncation stays.
  it.each([
    ['a wide canvas', 1200],
    ['a canvas half a pixel past the cutoff', 600.5],
  ])(
    'leaves a chart widened to %s with the legend it would have been built with',
    (_name, width) => {
      renderExpectingNoMissingModules(optionFor(fourUnitRun, { width: 390 }), 390, PHONE_HEIGHT);
      const resized = charts[charts.length - 1];
      resized.setOption(optionFor(fourUnitRun, { width: 390, theme: TEST_DARK_CHART_THEME }), true);
      expect(legendOf(resized)).toMatchObject({
        textStyle: { color: TEST_DARK_CHART_THEME.foreground },
      });
      resized.resize({ width, height: RENDER_HEIGHT });

      renderExpectingNoMissingModules(
        optionFor(fourUnitRun, { width, theme: TEST_DARK_CHART_THEME }),
        width
      );
      const born = charts[charts.length - 1];

      expect(legendOf(resized)).toEqual(legendOf(born));
    }
  );
});

describe('buildRunTimeSeriesOption axis names stay on the canvas', () => {
  it.each([2, 3, 4])('keeps every axis name inside a 1200px canvas with %i axes', (axisCount) => {
    const data = { ...fourUnitRun, variables: fourUnitRun.variables.slice(0, axisCount) };
    const container = renderExpectingNoMissingModules(optionFor(data, { width: RENDER_WIDTH }));

    const xs = axisNameXs(container);
    expect(xs).toHaveLength(axisCount);
    for (const x of xs) {
      expect(x).toBeGreaterThan(0);
      expect(x).toBeLessThan(RENDER_WIDTH);
    }
  });
});

describe('buildRunTimeSeriesOption single-axis names stay on the canvas', () => {
  it.each([320, 560, 800, 1200])('keeps the axis name inside a %ipx canvas', (width) => {
    const container = renderExpectingNoMissingModules(optionFor(singleUnitRun, { width }), width);

    const [x, ...rest] = axisNameXs(container);
    expect(rest).toEqual([]);
    expect(x).toBeGreaterThan(0);
    expect(x).toBeLessThan(width);
  });
});

describe('buildRunTimeSeriesOption rendering', () => {
  it('renders the capped four-axis chart with six unit groups', () => {
    const container = renderExpectingNoMissingModules(optionFor(sixUnitRun, { width: 1200 }));

    expect(axisNameXs(container)).toHaveLength(4);
    expect(container.querySelectorAll('path').length).toBeGreaterThan(0);
  });

  it('leaves image saving to the export menu', () => {
    const toolbox = optionFor(fourUnitRun).toolbox as ToolboxComponentOption;

    expect(toolbox.feature).toEqual({
      dataZoom: { yAxisIndex: 'none' },
      restore: {},
    });
  });

  it('takes its axis colours from the theme it is handed', () => {
    const dark = optionFor(fourUnitRun, { theme: TEST_DARK_CHART_THEME });
    expect(lineSeries(dark).map((entry) => entry.itemStyle.color)).toEqual(
      TEST_DARK_CHART_THEME.series.slice(0, 4)
    );

    expect(yAxes(dark).map((axis) => axis.axisLabel)).toMatchObject(
      Array.from({ length: 4 }, () => ({ color: TEST_DARK_CHART_THEME.axis }))
    );
    expect(yAxes(optionFor(fourUnitRun)).map((axis) => axis.axisLabel)).toMatchObject(
      Array.from({ length: 4 }, () => ({ color: TEST_CHART_THEME.axis }))
    );
  });
});

describe('buildRunTimeSeriesOption hidden variables', () => {
  it('drops an axis whose every variable is hidden', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const option = buildRunTimeSeriesOption(
      fourUnitRun,
      { ...layout, hidden: ['pH'] },
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );

    expect(yAxes(option).map((axis) => axis.name)).toEqual([
      'Dissolved Oxygen (%)',
      'OD600 (AU)',
      'Temperature (°C)',
    ]);
    expect(lineSeries(option).map((entry) => entry.yAxisIndex)).toEqual([0, 1, 2]);
  });

  // Needs a second axis, or the single-axis branch serves the neutral colour.
  it('colours an axis after the first variable still drawn on it', () => {
    const sharedAxis: RunDataResponse = {
      ...fourUnitRun,
      variables: [
        fourUnitRun.variables[0],
        {
          ...fourUnitRun.variables[0],
          series_id: 'CO2',
          variable_name: 'CO2',
          variable_display_name: 'Off-gas CO2',
        },
        fourUnitRun.variables[1],
      ],
    };
    const layout = defaultAxisAssignment(sharedAxis.variables);
    const option = buildRunTimeSeriesOption(
      sharedAxis,
      { ...layout, hidden: ['DO'] },
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );

    expect(yAxes(option)[0].axisLine).toMatchObject({
      lineStyle: { color: TEST_CHART_THEME.series[1] },
    });
    expect(yAxes(option)[0].name).toBe('Off-gas CO2 (%)');
  });

  it('re-anchors the first surviving axis on the left', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const option = buildRunTimeSeriesOption(
      fourUnitRun,
      { ...layout, hidden: ['DO'] },
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );
    const threeUnitRun = { ...fourUnitRun, variables: fourUnitRun.variables.slice(1) };
    const drawnAsThree = optionFor(threeUnitRun, { width: RENDER_WIDTH });

    expect(yAxes(option).map((axis) => axis.position)).toEqual(['left', 'right', 'right']);
    expect(yAxes(option).map((axis) => axis.offset)).toEqual(
      yAxes(drawnAsThree).map((axis) => axis.offset)
    );
  });

  it('keeps the stored axes when every variable is hidden', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const option = buildRunTimeSeriesOption(
      fourUnitRun,
      { ...layout, hidden: fourUnitRun.variables.map((variable) => variable.variable_name) },
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );

    expect(yAxes(option)).toHaveLength(4);
    expect(lineSeries(option)).toEqual([]);
    expect(() => renderExpectingNoMissingModules(option)).not.toThrow();
  });
});

describe('buildRunTimeSeriesOption flagged points', () => {
  const flaggedRun: RunDataResponse = {
    ...fourUnitRun,
    quality_filter: ['good', 'suspect', 'bad'],
    variables: fourUnitRun.variables.map((variable) =>
      variable.variable_name === 'pH'
        ? { ...variable, qualities: ['good', 'suspect', 'good', 'bad'] as const }
        : variable
    ),
  };

  function scatterSeries(option: RunTimeSeriesOption): ScatterSeriesOption[] {
    return (option.series as (LineSeriesOption | ScatterSeriesOption)[]).filter(
      (entry): entry is ScatterSeriesOption => entry.type === 'scatter'
    );
  }

  // Dropping the flagged series from the option leaves the curves untouched, so a default
  // read's `suspect` and a diagnostic read's `bad` draw as ordinary points.
  it('draws suspect and invalidated apart, on the variable’s own axis', () => {
    const option = buildRunTimeSeriesOption(
      flaggedRun,
      defaultAxisAssignment(flaggedRun.variables),
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );
    const flagged = scatterSeries(option);

    expect(flagged.map((entry) => entry.data)).toEqual([[[1, 6.9]], [[3, 6.8]]]);
    expect(flagged[0].symbol).not.toBe(flagged[1].symbol);
    expect(flagged.map((entry) => entry.yAxisIndex)).toEqual([1, 1]);
    expect(flagged.map((entry) => entry.tooltip?.show)).toEqual([false, false]);
    const legendNames = (option.legend as { data: string[] }).data;
    expect(legendNames).not.toContain(flagged[0].name);
    expect(legendNames).not.toContain(flagged[1].name);
  });

  function assayOverlay(points: readonly [number, number, Quality][]): RunAssayOverlay {
    return {
      samples: points.map(([hours], index) =>
        makeSample({
          id: `sample-${index}`,
          run_id: fourUnitRun.run_id,
          sample_code: `S-${index}`,
          sample_time_hours: hours,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        })
      ),
      results: points.map(([, value, quality], index) => ({
        ...fixtureAssayReadFields,
        acquisition_id: FIXTURE_ACQUISITION_ID,
        acquisition_source_segment_id: null,
        observation_origin: fixtureOrigin(),
        descriptor: fixtureDescriptor(fourUnitRun.run_id, { unit_symbol: 'pH' }),
        id: `result-${index}`,
        sample_id: `sample-${index}`,
        run_id: fourUnitRun.run_id,
        measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
        metric_code: 'pH',
        metric_display_name: 'pH',
        unit_symbol: 'pH',
        value_numeric: value,
        canonical_status: 'converted' as const,
        canonical_value_numeric: value,
        quality,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      })),
    };
  }

  // The overlay's assay scatter drew every result filled, so a `suspect` or `bad` assay value
  // was handed over as ordinary data while the curve beside it carried its quality.
  it('marks a flagged assay result apart from the filled ones', () => {
    const overlay = assayOverlay([
      [0, 7.1, 'good'],
      [1, 6.9, 'suspect'],
      [2, 6.7, 'bad'],
    ]);
    const group = assaySeriesForSnapshot(overlay.results, overlay.samples).series[0];
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    layout.axes[1].variables.push(group.key);
    const option = buildRunTimeSeriesOption(fourUnitRun, layout, {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      overlay,
    });
    const scatters = scatterSeries(option);
    const filled = scatters.filter((entry) => entry.itemStyle?.color !== 'transparent');
    const hollow = scatters.filter((entry) => entry.itemStyle?.color === 'transparent');

    expect(filled).toHaveLength(1);
    expect(filled[0].data).toEqual([[0, 7.1]]);
    expect(hollow.map((entry) => entry.data)).toEqual([[[1, 6.9]], [[2, 6.7]]]);
    expect(hollow[0].symbol).not.toBe(hollow[1].symbol);
    expect(hollow.map((entry) => entry.yAxisIndex)).toEqual([1, 1]);
    expect(hollow.map((entry) => entry.tooltip?.show)).toEqual([true, true]);
    const legendNames = (option.legend as { data: string[] }).data;
    expect(legendNames).toContain(filled[0].name);
    expect(legendNames).not.toContain(hollow[0].name);
    expect(legendNames).not.toContain(hollow[1].name);
  });

  it('draws a censored assay result at its bound on an open triangle and signs it in the tooltip', () => {
    const overlay = assayOverlay([
      [0, 7.1, 'good'],
      [1, 6.2, 'good'],
    ]);
    overlay.results = [overlay.results[0], { ...overlay.results[1], censoring: 'left' }];
    const group = assaySeriesForSnapshot(overlay.results, overlay.samples).series[0];
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    layout.axes[1].variables.push(group.key);
    const option = buildRunTimeSeriesOption(fourUnitRun, layout, {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      overlay,
    });
    const scatters = scatterSeries(option);
    const filled = scatters.filter((entry) => entry.itemStyle?.color !== 'transparent');
    const [bound] = scatters.filter((entry) => entry.itemStyle?.color === 'transparent');
    const { formatter } = option.tooltip as { formatter: (params: unknown) => string };
    const tooltip = document.createElement('div');
    tooltip.innerHTML = formatter([
      { axisValue: 1, seriesId: bound.id, seriesName: 'pH', value: [1, 6.2], dataIndex: 0 },
    ]);

    expect(filled.map((entry) => entry.data)).toEqual([[[0, 7.1]]]);
    expect(bound).toMatchObject({ data: [[1, 6.2]], symbol: 'triangle', yAxisIndex: 1 });
    expect(tooltip.textContent).toContain('pH · S-1: < 6.2 pH');
  });

  it('names the sample of the hovered point when two share a time and value', () => {
    const overlay = assayOverlay([
      [24, 7, 'good'],
      [24, 7, 'suspect'],
    ]);
    const group = assaySeriesForSnapshot(overlay.results, overlay.samples).series[0];
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    layout.axes[1].variables.push(group.key);
    const option = buildRunTimeSeriesOption(fourUnitRun, layout, {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      overlay,
    });
    const hollow = scatterSeries(option).find((entry) => entry.itemStyle?.color === 'transparent')!;
    const { formatter } = option.tooltip as { formatter: (params: unknown) => string };

    const html = formatter([
      { axisValue: 24, seriesId: hollow.id, seriesName: 'pH', value: [24, 7], dataIndex: 0 },
    ]);

    expect(html).toContain('pH · S-1: 7 pH');
  });

  describe('on a log axis, after a zero it cannot draw (#2353)', () => {
    const overlay = assayOverlay([
      [1.5, 0, 'good'],
      [2.5, 6.2, 'good'],
    ]);
    const reported = [
      ['g/L', 0],
      ['mg/L', 6200],
    ] as const;
    overlay.results = overlay.results.map((result, index) => ({
      ...result,
      descriptor: fixtureDescriptor(fourUnitRun.run_id, { unit_symbol: 'g/L' }),
      metric_display_name: 'Titer',
      unit_symbol: reported[index][0],
      value_numeric: reported[index][1],
      canonical_status: 'converted' as const,
      canonical_value_numeric: result.value_numeric,
    }));
    const group = assaySeriesForSnapshot(overlay.results, overlay.samples).series[0];
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    layout.axes[1].variables.push(group.key);

    function tooltipAt(hours: number, axisScales?: ReadonlyMap<AxisId, YAxisScale>): string {
      const option = buildRunTimeSeriesOption(fourUnitRun, layout, {
        theme: TEST_CHART_THEME,
        width: RENDER_WIDTH,
        overlay,
        axisScales,
      });
      const chart = echarts.getInstanceByDom(renderExpectingNoMissingModules(option))!;
      const [x, y] = chart.convertToPixel({ seriesId: group.key }, [hours, 6.2]);
      chart.dispatchAction({ type: 'showTip', x, y });
      return chart.getDom().lastElementChild?.textContent ?? '';
    }

    const log = new Map<AxisId, YAxisScale>([[2, 'log']]);

    it('names the hovered point’s own sample and reported value, as the linear axis does', () => {
      const linear = tooltipAt(2.5);

      expect(linear).toContain('S-1: 6.2 g/L (reported 6200 mg/L)');
      expect(tooltipAt(2.5, log)).toBe(linear);
    });

    it('leaves the dropped point out of the tooltip, as it is left out of the plot', () => {
      for (const hours of [1.5, 2, 2.5]) {
        expect(tooltipAt(hours, log)).not.toMatch(/S-0|not drawn/);
      }
    });
  });
});

describe('buildRunTimeSeriesOption series names', () => {
  const secondProbe = {
    ...fourUnitRun.variables[0],
    series_id: 'DO-2',
    acquisition_id: '223e4567-e89b-42d3-a456-426614174001',
    descriptor: fixtureDescriptor(undefined, {
      unit_symbol: '%',
      acquisition: {
        ...fixtureDescriptor().acquisition,
        id: '223e4567-e89b-42d3-a456-426614174001',
      },
    }),
    values: [90, 60, 40, 20],
  };
  const twoProbes: RunDataResponse = {
    ...fourUnitRun,
    variables: [fourUnitRun.variables[0], secondProbe],
  };

  it('numbers two unlabelled acquisitions of one metric in the legend', () => {
    const option = optionFor(twoProbes);

    expect((option.legend as { data: string[] }).data).toEqual([
      'Dissolved Oxygen (%) · acquisition 1',
      'Dissolved Oxygen (%) · acquisition 2',
    ]);
  });

  it('gives each acquisition its own unit in the tooltip', () => {
    const option = optionFor(twoProbes);
    const { formatter } = option.tooltip as { formatter: (params: unknown) => string };

    const html = formatter([
      {
        axisValue: 1,
        seriesId: 'DO-2',
        seriesName: 'Dissolved Oxygen (%) · acquisition 2',
        value: [1, 60],
      },
    ]);
    expect(html).toContain('Dissolved Oxygen (%) · acquisition 2: 60 %');
  });
});

describe('buildRunTimeSeriesOption axis colours', () => {
  it('takes each axis line colour from the first series drawn on it', () => {
    const option = optionFor(fourUnitRun, { width: RENDER_WIDTH });
    const seriesColors = lineSeries(option).map((entry) => entry.itemStyle.color);

    expect(seriesColors).toEqual(TEST_CHART_THEME.series.slice(0, 4));
    expect(yAxes(option).map((axis) => axis.axisLine)).toMatchObject(
      seriesColors.map((color) => ({ lineStyle: { color } }))
    );
  });

  it('colours each series by the slot the chips and panels use, when given (#1266)', () => {
    const ids = fourUnitRun.variables.map((variable) => variable.series_id);
    const option = optionFor(fourUnitRun, {
      width: RENDER_WIDTH,
      seriesSlots: new Map([
        [ids[0], 3],
        [ids[1], 0],
        [ids[2], 1],
        [ids[3], 2],
      ]),
    });

    expect(lineSeries(option).map((entry) => entry.itemStyle.color)).toEqual([
      TEST_CHART_THEME.series[3],
      TEST_CHART_THEME.series[0],
      TEST_CHART_THEME.series[1],
      TEST_CHART_THEME.series[2],
    ]);
  });

  it('leaves a single axis the neutral theme colour', () => {
    expect(yAxes(optionFor(singleUnitRun))[0].axisLine).toMatchObject({
      lineStyle: { color: TEST_CHART_THEME.axis },
    });
  });
});

describe('buildRunTimeSeriesOption single-unit runs', () => {
  it('keeps one left-hand axis at no offset', () => {
    const [axis, ...rest] = yAxes(optionFor(singleUnitRun, { width: RENDER_WIDTH }));

    expect(rest).toEqual([]);
    expect(axis).toMatchObject({ position: 'left', offset: 0, splitLine: { show: true } });
  });

  it('names the axis and marks only the series under the cutoff', () => {
    const option = optionFor(singleUnitRun, { width: RENDER_WIDTH });

    expect(yAxes(option)[0].name).toBe('%');
    expect(lineSeries(option).map((entry) => entry.yAxisIndex)).toEqual([0, 0]);
    expect(lineSeries(option).map((entry) => entry.showSymbol)).toEqual([false, true]);
    expect(lineSeries(option).map((entry) => entry.symbol)).toEqual(['circle', 'rect']);
  });
});

// ECharts right-aligns a left-hand axis's tick labels and centres the x axis's, so
// `text-anchor` separates them.
function leftAxisTickLabels(container: HTMLElement): number[] {
  return [...container.querySelectorAll('text')]
    .filter((text) => text.getAttribute('text-anchor') === 'end')
    .map((text) => Number(text.textContent))
    .filter((value) => Number.isFinite(value));
}

function renderedTexts(container: HTMLElement): string[] {
  return [...container.querySelectorAll('text')].map((text) => text.textContent ?? '');
}

describe('buildRunTimeSeriesOption caller controls (#586)', () => {
  it('names every series in a legend by default, and in none when the caller names them', () => {
    const withLegend = optionFor(fourUnitRun, { width: RENDER_WIDTH });
    const names = (withLegend.legend as { data: string[] }).data;
    const shown = renderedTexts(renderExpectingNoMissingModules(withLegend));
    const hidden = renderedTexts(
      renderExpectingNoMissingModules(
        optionFor(fourUnitRun, { width: RENDER_WIDTH, showLegend: false })
      )
    );

    expect(names).toHaveLength(4);
    for (const name of names) {
      const count = (texts: string[]) => texts.filter((text) => text === name).length;
      expect(count(shown)).toBe(count(hidden) + 1);
    }
  });

  it('ends the x axis at the hour the caller gives, not at the next round number', () => {
    const fitted = renderedTexts(renderExpectingNoMissingModules(optionFor(singleUnitRun)));
    const fixed = renderedTexts(
      renderExpectingNoMissingModules(optionFor(singleUnitRun, { xDomain: [0, 64] }))
    );

    expect(fitted).not.toContain('64');
    expect(fixed).toContain('64');
    expect(fixed).not.toContain('70');
  });
});

describe('buildRunTimeSeriesOption value extents', () => {
  it.each([
    [24.6, 25.1],
    [24.6137, 25.0921],
  ])('renders clean ticks covering the minimum temperature span for %s–%s °C', (low, high) => {
    const data = {
      ...fourUnitRun,
      variables: [{ ...fourUnitRun.variables[3], values: [low, 24.9, null, high] }],
    };
    const labels = renderedTexts(renderExpectingNoMissingModules(optionFor(data)));
    expect(labels).toEqual(expect.arrayContaining(['23.5', '26']));
  });

  it('scales the axis to the data rather than to zero', () => {
    const container = renderExpectingNoMissingModules(optionFor(narrowBandRun, { width: 1200 }));
    const ticks = leftAxisTickLabels(container);

    expect(ticks.length).toBeGreaterThan(0);
    expect(Math.min(...ticks)).toBeLessThanOrEqual(0.2);
    expect(Math.max(...ticks)).toBeGreaterThanOrEqual(0.9);
    expect(ticks).not.toContain(0);
  });

  it('marks every value axis as scaled', () => {
    const option = optionFor(fourUnitRun, { width: 1200 });

    for (const axis of yAxes(option)) expect(axis).toMatchObject({ scale: true });
    expect(option.xAxis).toMatchObject({ scale: true });
  });
});

describe('buildRunTimeSeriesOption honesty', () => {
  it('never smooths a series, never bridges a null and never animates', () => {
    const option = optionFor(fourUnitRun, { width: 1200 });

    expect(option.animation).toBe(false);
    for (const series of lineSeries(option)) {
      expect(series.smooth).toBe(false);
      expect(series.connectNulls).toBe(false);
    }
  });
});

describe('formatRunTooltip', () => {
  it('shows canonical assay units and reported provenance', () => {
    const html = formatRunTooltip(
      { axisValue: 1, seriesId: 'assay:titer', seriesName: 'Titer', value: [1, 1], dataIndex: 0 },
      new Map([['assay:titer', 'g/L']]),
      new Map([
        [
          'assay:titer',
          [
            {
              hours: 1,
              value: 1,
              quality: 'good',
              unit: 'g/L',
              reported: { value: 1000, unit: 'mg/L' },
            },
          ],
        ],
      ])
    );
    expect(html).toContain('1 g/L');
    expect(html).toContain('reported 1000 mg/L');
  });

  it('names the sample a manual entry was measured on (#1265)', () => {
    const html = formatRunTooltip(
      {
        axisValue: 24,
        seriesId: 'assay:glucose',
        seriesName: 'Glucose',
        value: [24, 0.12],
        dataIndex: 0,
      },
      new Map([['assay:glucose', 'g/L']]),
      new Map([
        ['assay:glucose', [{ hours: 24, value: 0.12, quality: 'good', observation: 'S-24' }]],
      ])
    );

    expect(html).toContain('Glucose · S-24: 0.12 g/L');
  });

  const units = new Map([['DO', '%']]);

  it('heads the tooltip with the elapsed time and gives every value its unit', () => {
    const html = formatRunTooltip(
      [
        {
          axisValue: 18.46,
          marker: '<span></span>',
          seriesId: 'DO',
          seriesName: 'Dissolved Oxygen (%)',
          value: [18.46, 18.420000000000002],
        },
      ],
      units
    );

    expect(html).toContain('18.5 h');
    expect(html).toContain('18.42 %');
    expect(html).not.toContain('18.420000000000002');
  });

  it('prints a series it has no unit for without one', () => {
    const html = formatRunTooltip(
      [{ axisValue: 1, seriesId: 'assay:DO', seriesName: 'Dissolved Oxygen', value: [1, 42] }],
      units
    );

    expect(html).toContain('Dissolved Oxygen: 42');
  });

  it('prints a gap in the record as the no-value dash', () => {
    const html = formatRunTooltip(
      [
        {
          axisValue: 2,
          seriesId: 'DO',
          seriesName: 'Dissolved Oxygen (%)',
          value: [2, null],
        },
      ],
      units
    );

    expect(html).toContain(`Dissolved Oxygen (%): ${NO_VALUE}`);
  });

  it('escapes a series name', () => {
    const html = formatRunTooltip(
      [{ axisValue: 0, seriesName: '<img src=x onerror=alert(1)>', value: [0, 1] }],
      units
    );

    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;img');
  });
});

function eventPaths(container: HTMLElement): SVGPathElement[] {
  return [...container.querySelectorAll('path')].filter(
    (path) => path.getAttribute('stroke') === TEST_CHART_THEME.event
  );
}

function tickLabels(container: HTMLElement): string[] {
  return [...container.querySelectorAll('text')]
    .map((text) => text.textContent ?? '')
    .filter((text) => /^-?\d+(?:\.\d+)?$/.test(text));
}

const FOUR_EVENTS: KindedRunEventSummary[] = [
  'inoculation',
  'feed_start',
  'induction',
  'harvest',
].map((event_type, index) => ({
  id: `e${index}`,
  event_type,
  event_kind: event_type,
  event_ts_utc: `2026-01-01T0${index}:00:00Z`,
  description: null,
  created_by: null,
  time_source: 'synthetic' as const,
  created_at: '2026-01-01T00:00:00Z',
}));

// Inoculation is at hour 0: the x axis names it and its rule carries no label.
const FOUR_EVENT_LABELS = ['Feed start', 'Induction', 'Harvest'];

// Without MarkLineComponent registered, ECharts drops the markers with a console note.
describe('buildRunTimeSeriesOption event markers render', () => {
  function optionWithEvents(events: KindedRunEventSummary[]): RunTimeSeriesOption {
    return buildRunTimeSeriesOption(fourUnitRun, defaultAxisAssignment(fourUnitRun.variables), {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      events,
    });
  }

  it('draws a labelled marker for an event inside the plotted span', () => {
    const container = renderExpectingNoMissingModules(optionWithEvents([FOUR_EVENTS[2]]));

    expect(container.textContent).toContain('Induction');
    expect(eventPaths(container).length).toBeGreaterThan(0);
  });

  it('draws one vertical per event but the one the axis is named after, labelled as a word', () => {
    const container = renderExpectingNoMissingModules(optionWithEvents(FOUR_EVENTS));

    expect(eventPaths(container)).toHaveLength(FOUR_EVENT_LABELS.length);
    for (const label of FOUR_EVENT_LABELS) expect(container.textContent).toContain(label);
    expect(container.textContent).toContain('Hours from inoculation');
  });

  it('keeps the markers when the first variable is hidden from the legend', () => {
    const option = optionWithEvents(FOUR_EVENTS);
    const firstName = (option.legend as { data: string[] }).data[0];
    const container = renderExpectingNoMissingModules({
      ...option,
      legend: { ...(option.legend as object), selected: { [firstName]: false } },
    } as RunTimeSeriesOption);

    expect(eventPaths(container)).toHaveLength(FOUR_EVENT_LABELS.length);
    for (const label of FOUR_EVENT_LABELS) expect(container.textContent).toContain(label);
  });

  it('leaves every axis extent exactly where it was without the events', () => {
    const withEvents = renderExpectingNoMissingModules(optionWithEvents(FOUR_EVENTS));
    const without = renderExpectingNoMissingModules(
      optionFor(fourUnitRun, { width: RENDER_WIDTH })
    );

    expect(tickLabels(withEvents)).toEqual(tickLabels(without));
  });
});

describe('buildRunTimeSeriesOption — a logarithmic axis (#803)', () => {
  const PH_SERIES = 'pH (pH)';
  const LOG_AXIS_2 = new Map<AxisId, YAxisScale>([[2, 'log']]);

  function twoAxisRun(phValues: (number | null)[]): RunDataResponse {
    return {
      ...fourUnitRun,
      variables: [fourUnitRun.variables[0], { ...fourUnitRun.variables[1], values: phValues }],
    };
  }

  const mixedRun = twoAxisRun([7, 0, -1, 6.8]);

  it('logs only the axis it was asked for, and leaves the other a value axis', () => {
    const axes = yAxes(optionFor(mixedRun, { axisScales: LOG_AXIS_2 }));

    expect(axes[0]).toMatchObject({ type: 'value', scale: true });
    expect(axes[1]).toMatchObject({ type: 'log', logBase: 10 });
  });

  it('takes the nonpositive points off the log axis and nothing off the other', () => {
    const series = lineSeries(optionFor(mixedRun, { axisScales: LOG_AXIS_2 }));
    const linear = series.find((entry) => entry.name.startsWith('Dissolved Oxygen'));
    const logged = series.find((entry) => entry.name.startsWith('pH'));

    expect(linear?.data).toEqual([
      [0, 98],
      [1, 71],
      [2, 42],
      [3, 30],
    ]);
    expect(logged?.data).toEqual([
      [0, 7],
      [1, null],
      [2, null],
      [3, 6.8],
    ]);
  });

  it('names the omitted reading in the tooltip instead of the no-value dash', () => {
    const option = optionFor(mixedRun, { axisScales: LOG_AXIS_2 });
    const { formatter } = option.tooltip as { formatter: (params: unknown) => string };

    const html = formatter([
      { axisValue: 1, seriesId: 'pH', seriesName: PH_SERIES, value: [1, null] },
    ]);
    expect(html).toContain('0 pH · not drawn on log axis');
    expect(html).not.toContain(`${PH_SERIES}: ${NO_VALUE}`);
  });

  it('renders an all-nonpositive log axis on a safe extent, with no console error', () => {
    const option = optionFor(twoAxisRun([0, -1, -2, 0]), { axisScales: LOG_AXIS_2 });

    expect(yAxes(option)[1]).toMatchObject({ type: 'log', min: 1, max: 10 });
    renderExpectingNoMissingModules(option);
  });
});
