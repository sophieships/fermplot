import type { ToolboxComponentOption } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { afterEach, describe, expect, it, vi } from 'vitest';

// The chart component is imported below only for the echarts.use() call it makes
// at module load, which is what these options are checked against. Standing in
// for the React wrapper keeps that import off happy-dom's unpaintable canvas.
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="run-time-series-chart" />,
}));

import '../run-time-series-chart';
import type { ChartTheme } from '@/lib/chart-theme';
import { NO_VALUE } from '@/lib/format-measurement';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import { RUN_CHART_HEIGHT_CLASS } from '../run-chart-height';
import { axisLayout } from '../run-time-series-layout';
import {
  BOTTOM_BAND_PX,
  buildRunTimeSeriesOption,
  formatRunTooltip,
  type RunTimeSeriesOption,
  X_AXIS_BAND_PX,
} from '../run-time-series-option';
import type { RunTimeSeriesSeries } from '../run-time-series-options';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';
import {
  fourUnitRun,
  narrowBandRun,
  singleUnitRun,
  sixUnitRun,
  syntheticRuns,
} from './fixtures/synthetic-runs';

// SVG rather than canvas because happy-dom cannot paint a 2d context. As in
// src/components/dashboard/__tests__/usage-chart.test.tsx, this only proves
// anything while vitest gives the file its own module registry -- echarts.use()
// is process-wide, and other chart modules register supersets of this one.
echarts.use([SVGRenderer]);

/** Default width for the SVG renders here, so name positions can be compared to it. */
const RENDER_WIDTH = 1200;

/**
 * The two canvas heights the chart is actually given, read out of the class pair
 * it is sized by rather than copied from it -- the point of that shared constant
 * is that nothing keeps a stale copy, and the geometry below is only worth
 * anything at the heights the chart really uses.
 */
function heightFromClass(pattern: RegExp): number {
  const match = pattern.exec(RUN_CHART_HEIGHT_CLASS);
  if (!match) throw new Error(`no height matching ${pattern} in ${RUN_CHART_HEIGHT_CLASS}`);
  return Number(match[1]);
}

/** The height above `md`, and the default for the SVG renders here. */
const RENDER_HEIGHT = heightFromClass(/(?:^|\s)h-\[(\d+)px\]/);

/** The height below `md`. */
const PHONE_HEIGHT = heightFromClass(/(?:^|\s)md:h-\[(\d+)px\]/);

const charts: echarts.ECharts[] = [];
const containers: HTMLElement[] = [];

afterEach(() => {
  for (const chart of charts.splice(0)) chart.dispose();
  for (const container of containers.splice(0)) container.remove();
  vi.restoreAllMocks();
});

function optionFor(
  data: (typeof syntheticRuns)[number],
  overrides: { theme?: ChartTheme; width?: number | null } = {}
): RunTimeSeriesOption {
  return buildRunTimeSeriesOption(data, defaultAxisAssignment(data.variables), {
    theme: overrides.theme ?? TEST_CHART_THEME,
    width: overrides.width ?? null,
  });
}

function yAxes(option: RunTimeSeriesOption): Array<Record<string, unknown>> {
  return option.yAxis as Array<Record<string, unknown>>;
}

function lineSeries(option: RunTimeSeriesOption): RunTimeSeriesSeries[] {
  return option.series as RunTimeSeriesSeries[];
}

/**
 * ECharts reports each missing module once per process and never resets, so the
 * first setOption in this file is the only one that can observe the diagnostic.
 * Every render here must go through this helper or that first one goes unchecked.
 */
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

  it('places the extra axes on the right at the ported offsets', () => {
    const option = optionFor(fourUnitRun, { width: 1200 });
    const expected = axisLayout(1200, [1, 2, 3, 4]);

    expect(yAxes(option).map((axis) => axis.position)).toEqual(['left', 'right', 'right', 'right']);
    expect(yAxes(option).map((axis) => axis.offset)).toEqual([
      0,
      0,
      expected.positions[3].offset,
      expected.positions[4].offset,
    ]);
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
  // A single axis carries a name too, so it gets the engine's margins rather
  // than the old percentages -- but no gutter beyond the name reserve, which is
  // what leaves its plot area essentially where it was.
  it('gives a single axis the name reserve and no gutter', () => {
    const expected = axisLayout(1200, [1]);

    expect(optionFor(singleUnitRun, { width: 1200 }).grid).toMatchObject({
      left: expected.gridLeft,
      right: expected.gridRight,
    });
    expect(expected.gridLeft).toBe(expected.gridRight);
  });

  it('reserves the ported gutter once a second axis needs room', () => {
    const expected = axisLayout(1200, [1, 2, 3, 4]);

    expect(optionFor(fourUnitRun, { width: 1200 }).grid).toMatchObject({
      left: expected.gridLeft,
      right: expected.gridRight,
    });
  });

  it('uses the no-width fallback until the container is measured', () => {
    const expected = axisLayout(null, [1, 2, 3, 4]);

    expect(optionFor(fourUnitRun).grid).toMatchObject({ right: expected.gridRight });
  });
});

/**
 * Global x of every rotated Y-axis name in the rendered SVG.
 *
 * ECharts draws a `nameLocation: 'middle'` Y-axis name with a quarter-turn
 * matrix whose e/f components are its position on the canvas; the legend draws
 * the same strings upright, so the matrix is also what tells the two apart.
 */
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

/** The narrow unit and the query-less default that has to undo it. */
function mediaUnits(option: RunTimeSeriesOption): [MediaUnit, MediaUnit] {
  const media = option.media as MediaUnit[];
  expect(media).toHaveLength(2);
  return [media[0], media[1]];
}

/** Every key path in an option fragment, e.g. `legend.textStyle.width`. */
function keyPaths(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return [prefix];
  const entries = Object.entries(value);
  // An empty object is a leaf here, not nothing: flat-mapping it away would let
  // one unit declare `legend: { tooltip: {} }` against the other's nothing and
  // still compare equal.
  if (entries.length === 0) return [prefix];
  return entries.flatMap(([key, nested]) => keyPaths(nested, prefix ? `${prefix}.${key}` : key));
}

/** The legend as ECharts holds it after every media unit has been merged in. */
function legendOf(chart: echarts.ECharts): Record<string, unknown> {
  const legend = (chart.getOption() as { legend: Record<string, unknown>[] }).legend[0];
  // Which series the user has clicked off is state, not layout, and the two
  // charts compared here have not been clicked.
  const { selected, ...rest } = legend;
  void selected;
  return rest;
}

/** Vertical centre of the x-axis name, in px from the canvas top. */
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

/**
 * Distance from the canvas bottom to the top of a horizontal zoom slider: 30px
 * of filler, a 7px edge gap and a 7px brush handle
 * (`echarts/lib/component/dataZoom/SliderZoomView.js:60-63,145-151`).
 */
const SLIDER_TOP_FROM_BOTTOM_PX = 44;

/** Half the x-axis name's glyph box, so the assertion is about its lowest pixel. */
const NAME_HALF_HEIGHT_PX = 6;

// The band below the plot holds the x-axis labels, the axis name and the zoom
// slider, and the slider is pinned to the canvas bottom while the name is pushed
// down by the band. A percentage band shrank with the canvas: at the 300px this
// chart uses on a phone, `'15%'` drew "Time (h)" 15px inside the slider's frame,
// illegible on top of the zoom control. Only the rendered geometry shows it --
// the option looks the same at both heights.
describe('buildRunTimeSeriesOption bottom band', () => {
  // Both rows render at 390px wide: the clearance is width-invariant -- both the
  // slider and the name are anchored to the canvas bottom -- so the height is the
  // only variable worth crossing.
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

  // Bounded from above as well, because clearing the slider is trivially
  // satisfiable by reserving the whole canvas: a band of 200 passes the row above
  // on a phone and leaves a 50px plot.
  it('leaves the plot most of the phone canvas', () => {
    const { bottom, top } = optionFor(fourUnitRun, { width: 390 }).grid as {
      bottom: number;
      top: number;
    };

    expect(PHONE_HEIGHT - bottom - top).toBeGreaterThan(PHONE_HEIGHT / 2);
  });

  // The export is a figure, not a control: it draws no slider, so it does not pay
  // for one. `export-run-chart.test.ts` pins the rendered consequence.
  it('drops the slider band when the slider is not drawn', () => {
    const grid = buildRunTimeSeriesOption(
      fourUnitRun,
      defaultAxisAssignment(fourUnitRun.variables),
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH, drawsZoomSlider: false }
    ).grid as { bottom: number };

    expect(grid.bottom).toBe(X_AXIS_BAND_PX);
    expect(X_AXIS_BAND_PX).toBeLessThan(BOTTOM_BAND_PX);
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
    // No query: this one is the media default, applied whenever the narrow
    // query does not match, which is what puts the whole labels back.
    expect(wide.query).toBeUndefined();
    expect(wide.option.legend).toMatchObject({
      textStyle: { width: undefined, overflow: 'none' },
      tooltip: { show: false },
    });
  });

  // A media unit is merged when its query starts matching and is not re-applied
  // by a later setOption, so anything the theme decides has to stay out of them:
  // a colour set here survived a toggle to light in the dark theme's foreground
  // until the page was reloaded.
  it('leaves colour to the legend itself, which every rebuild replaces', () => {
    const option = optionFor(fourUnitRun);
    const [narrow, wide] = mediaUnits(option);

    expect(keyPaths(narrow.option).some((path) => path.endsWith('color'))).toBe(false);
    expect(keyPaths(wide.option).some((path) => path.endsWith('color'))).toBe(false);
    expect(option.legend).toMatchObject({ textStyle: { color: TEST_CHART_THEME.foreground } });
  });

  // ECharts merges a matching media unit into the current option and never
  // unmerges it, so a key only the narrow unit sets stays set after the canvas
  // widens. Compared over the whole unit and to any depth, not over `legend` and
  // one level: `tooltip.confine` was set narrow-only and survived a comparison
  // that stopped a level short, and the next such key may not be in `legend` at
  // all.
  it('gives the default every key path the narrow unit sets', () => {
    const [narrow, wide] = mediaUnits(optionFor(fourUnitRun));

    expect(keyPaths(narrow.option).sort()).toEqual(keyPaths(wide.option).sort());
  });

  // The key-path comparison above is a proxy; this is the thing itself. ECharts
  // applies the units, so only a real chart can show a narrow override surviving
  // a widen.
  //
  // `NARROW_LEGEND_MAX_WIDTH_PX + 0.5` is the row that earns the query-less
  // default. A second unit queried `minWidth: cutoff + 1` reverses a widen to
  // 1200 just as well, and matches nothing at 600.5 -- where ECharts finds no
  // default, applies nothing, and the truncation from the narrow unit simply
  // stays. Fractional canvas widths are ordinary: browser zoom, a fractional
  // `devicePixelRatio`, a dragged split.
  it.each([
    ['a wide canvas', 1200],
    ['a canvas half a pixel past the cutoff', 600.5],
  ])('leaves a chart widened to %s with the legend it would have been built with', (_name, width) => {
    renderExpectingNoMissingModules(optionFor(fourUnitRun, { width: 390 }), 390, PHONE_HEIGHT);
    const resized = charts[charts.length - 1];
    resized.resize({ width, height: RENDER_HEIGHT });

    renderExpectingNoMissingModules(optionFor(fourUnitRun, { width }), width);
    const born = charts[charts.length - 1];

    expect(legendOf(resized)).toEqual(legendOf(born));
  });
});

// The ported domains are figure fractions and neither Plotly nor ECharts
// reserves room for an axis name, so before AXIS_NAME_ROOM_PX these rendered at
// x=-17 (y1, at every axis count) and, on a 1200px canvas, at x=1230 for a
// two-unit run and x=1205 for a three-unit one. Nothing in the option shows
// that; only the rendered geometry does.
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

// The single-axis branch kept the old '3%' margin, which was fine until the
// axis gained a name: measured, that name clipped from about 800px down and sat
// fully off-canvas below about 560px. A one-unit run is the common case, and
// the chart's container is a full-width tab panel.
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
  it.each(
    syntheticRuns.map((run) => [run.run_name, run] as const)
  )('sets the option ECharts is given for %s', (_name, data) => {
    const container = renderExpectingNoMissingModules(optionFor(data, { width: 1200 }));

    expect(container.querySelectorAll('path').length).toBeGreaterThan(0);
  });

  // #466: the data tab's Export menu is the only export path for the run chart. The toolbox's
  // own save button wrote a canvas PNG at the on-screen size and theme, which is
  // a different figure from the one the menu produces.
  it('leaves image saving to the export menu', () => {
    const toolbox = optionFor(fourUnitRun).toolbox as ToolboxComponentOption;

    expect(toolbox.feature).toEqual({
      dataZoom: { yAxisIndex: 'none' },
      restore: {},
    });
  });

  // The builder is pure in the theme, which is what lets the toggle recolour a
  // mounted chart: nothing here reads the document.
  it('takes its axis colours from the theme it is handed', () => {
    const dark = optionFor(fourUnitRun, { theme: TEST_DARK_CHART_THEME });

    expect(yAxes(dark).map((axis) => axis.axisLabel)).toMatchObject(
      Array.from({ length: 4 }, () => ({ color: TEST_DARK_CHART_THEME.axis }))
    );
    expect(yAxes(optionFor(fourUnitRun)).map((axis) => axis.axisLabel)).toMatchObject(
      Array.from({ length: 4 }, () => ({ color: TEST_CHART_THEME.axis }))
    );
  });
});

describe('buildRunTimeSeriesOption hidden variables', () => {
  // The series builder has always filtered `hidden`; an axis left behind would
  // draw nothing and still claim gutter. (Filtering the `yAxis` list alone --
  // rather than the layout both halves read -- is what would mis-index.)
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

  // Needs two variables on one axis *and* a second axis, or the single-axis
  // branch serves the neutral colour and the assertion proves nothing.
  it('colours an axis after the first variable still drawn on it', () => {
    const sharedAxis: RunDataResponse = {
      ...fourUnitRun,
      variables: [
        fourUnitRun.variables[0],
        {
          ...fourUnitRun.variables[0],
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

    // Colours stay indexed off data.variables, so CO2 keeps the second colour
    // rather than inheriting the hidden DO's first one.
    expect(yAxes(option)[0].axisLine).toMatchObject({
      lineStyle: { color: TEST_CHART_THEME.series[1] },
    });
    expect(yAxes(option)[0].name).toBe('Off-gas CO2 (%)');
  });

  // Losing axis 1 must not leave every survivor on the right: placement follows
  // the drawn order, not the id the axis was stored under.
  it('re-anchors the first surviving axis on the left', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const option = buildRunTimeSeriesOption(
      fourUnitRun,
      { ...layout, hidden: ['DO'] },
      { theme: TEST_CHART_THEME, width: RENDER_WIDTH }
    );

    expect(yAxes(option).map((axis) => axis.position)).toEqual(['left', 'right', 'right']);
    expect(yAxes(option).map((axis) => axis.offset)).toEqual(
      [1, 2, 3].map((id) => axisLayout(RENDER_WIDTH, [1, 2, 3]).positions[id as 1 | 2 | 3].offset)
    );
  });

  // Filtering introduced the only way to reach an empty axis array, which
  // ECharts throws on rather than rendering.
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

describe('buildRunTimeSeriesOption axis colours', () => {
  // colorByVariable is indexed off data.variables and must stay in lockstep
  // with the series builder's colors[i % colors.length]; asserting both sides
  // against each other is what makes a drift between them visible.
  it('takes each axis line colour from the first series drawn on it', () => {
    const option = optionFor(fourUnitRun, { width: RENDER_WIDTH });
    const seriesColors = lineSeries(option).map((entry) => entry.itemStyle.color);

    expect(seriesColors).toEqual(TEST_CHART_THEME.series.slice(0, 4));
    expect(yAxes(option).map((axis) => axis.axisLine)).toMatchObject(
      seriesColors.map((color) => ({ lineStyle: { color } }))
    );
  });

  // With one axis there is nothing to tell apart, so the axis keeps the neutral
  // theme colour it had before this branch.
  it('leaves a single axis the neutral theme colour', () => {
    expect(yAxes(optionFor(singleUnitRun))[0].axisLine).toMatchObject({
      lineStyle: { color: TEST_CHART_THEME.axis },
    });
  });
});

// AC1's second half. What must not move for a one-unit run, and the two things
// that deliberately do: the axis gains a name, and series under the legacy
// 50-point cutoff gain markers where the old code hardcoded showSymbol: false.
describe('buildRunTimeSeriesOption single-unit runs', () => {
  it('keeps one left-hand axis at no offset', () => {
    const [axis, ...rest] = yAxes(optionFor(singleUnitRun, { width: RENDER_WIDTH }));

    expect(rest).toEqual([]);
    expect(axis).toMatchObject({ position: 'left', offset: 0, splitLine: { show: true } });
  });

  it('names the axis and marks only the series under the cutoff', () => {
    const option = optionFor(singleUnitRun, { width: RENDER_WIDTH });

    expect(yAxes(option)[0].name).toBe('%');
    expect(lineSeries(option).map((entry) => entry.showSymbol)).toEqual([false, true]);
    expect(lineSeries(option).map((entry) => entry.symbol)).toEqual(['circle', 'rect']);
  });
});

/**
 * The numbers on the left-hand value axis of a rendered chart.
 *
 * ECharts right-aligns a left-hand axis's tick labels and centres the x axis's,
 * so `text-anchor` is what separates the two on a single-axis chart.
 */
function leftAxisTickLabels(container: HTMLElement): number[] {
  return [...container.querySelectorAll('text')]
    .filter((text) => text.getAttribute('text-anchor') === 'end')
    .map((text) => Number(text.textContent))
    .filter((value) => Number.isFinite(value));
}

// Rule 2. `type: 'value'` with no `scale` anchors the axis at zero, so a curve
// living between 0.2 and 0.9 was drawn as a near-flat line across the top of the
// plot -- every sample inside the extent, and none of them readable. Only the
// rendered ticks show it; the option looks the same either way.
describe('buildRunTimeSeriesOption value extents', () => {
  it('scales the axis to the data rather than to zero', () => {
    const container = renderExpectingNoMissingModules(optionFor(narrowBandRun, { width: 1200 }));
    const ticks = leftAxisTickLabels(container);

    expect(ticks.length).toBeGreaterThan(0);
    expect(Math.min(...ticks)).toBeLessThanOrEqual(0.2);
    expect(Math.max(...ticks)).toBeGreaterThanOrEqual(0.9);
    // The zero anchor this replaces: it would have put a 0 tick on the axis.
    expect(ticks).not.toContain(0);
  });

  it('marks every value axis as scaled', () => {
    const option = optionFor(fourUnitRun, { width: 1200 });

    for (const axis of yAxes(option)) expect(axis).toMatchObject({ scale: true });
    expect(option.xAxis).toMatchObject({ scale: true });
  });
});

// Rule 1. A monotone spline through decimated process data invents readings
// between the samples, and an ease-in shows values the run never had.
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
  const units = new Map([['Dissolved Oxygen (%)', '%']]);

  it('heads the tooltip with the elapsed time and gives every value its unit', () => {
    const html = formatRunTooltip(
      [
        {
          axisValue: 18.46,
          marker: '<span></span>',
          seriesName: 'Dissolved Oxygen (%)',
          value: [18.46, 18.420000000000002],
        },
      ],
      units
    );

    expect(html).toContain('t = 18.5 h');
    expect(html).toContain('18.42 %');
    expect(html).not.toContain('18.420000000000002');
  });

  it('prints a series it has no unit for without one', () => {
    const html = formatRunTooltip(
      [{ axisValue: 1, seriesName: 'Dissolved Oxygen (assay)', value: [1, 42] }],
      units
    );

    expect(html).toContain('Dissolved Oxygen (assay): 42');
  });

  it('prints a gap in the record as the no-value dash', () => {
    const html = formatRunTooltip(
      [{ axisValue: 2, seriesName: 'Dissolved Oxygen (%)', value: [2, null] }],
      units
    );

    expect(html).toContain(`Dissolved Oxygen (%): ${NO_VALUE}`);
  });

  // A series is named after a metric's display name, which is workspace data.
  it('escapes a series name', () => {
    const html = formatRunTooltip(
      [{ axisValue: 0, seriesName: '<img src=x onerror=alert(1)>', value: [0, 1] }],
      units
    );

    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;img');
  });
});

/** Every dashed path drawn in the event colour, i.e. rule 6's verticals. */
function eventPaths(container: HTMLElement): SVGPathElement[] {
  return [...container.querySelectorAll('path')].filter(
    (path) =>
      path.getAttribute('stroke') === TEST_CHART_THEME.event &&
      path.getAttribute('stroke-dasharray') !== null
  );
}

/**
 * The numeric text in the SVG, which on this chart is exactly the axis tick
 * labels -- axis names, legend entries and event labels are all words.
 */
function tickLabels(container: HTMLElement): string[] {
  return [...container.querySelectorAll('text')]
    .map((text) => text.textContent ?? '')
    .filter((text) => /^-?\d+(?:\.\d+)?$/.test(text));
}

const FOUR_EVENTS: RunEventSummary[] = ['inoculation', 'feed_start', 'induction', 'harvest'].map(
  (event_type, index) => ({
    id: `e${index}`,
    event_type,
    // fourUnitRun spans t = 0..3 h, so one event lands on each hour.
    event_ts_utc: `2026-01-01T0${index}:00:00Z`,
    time_source: 'synthetic' as const,
    created_at: '2026-01-01T00:00:00Z',
  })
);

/** What those types read as on the chart: the marker humanises the wire code. */
const FOUR_EVENT_LABELS = ['Inoculation', 'Feed start', 'Induction', 'Harvest'];

// The markLine component has to be registered where the chart is mounted or
// ECharts drops the markers with a console note and draws the rest.
describe('buildRunTimeSeriesOption event markers render', () => {
  function optionWithEvents(events: RunEventSummary[]): RunTimeSeriesOption {
    return buildRunTimeSeriesOption(fourUnitRun, defaultAxisAssignment(fourUnitRun.variables), {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      events,
      runStartTsUtc: '2026-01-01T00:00:00Z',
    });
  }

  it('draws a labelled marker for an event inside the plotted span', () => {
    const container = renderExpectingNoMissingModules(optionWithEvents([FOUR_EVENTS[2]]));

    expect(container.textContent).toContain('Induction');
    // Rule 6's colour, drawn as a dash pattern rather than a solid rule.
    expect(eventPaths(container).length).toBeGreaterThan(0);
  });

  it('draws one vertical per event, labelled with its type as a word', () => {
    const container = renderExpectingNoMissingModules(optionWithEvents(FOUR_EVENTS));

    expect(eventPaths(container)).toHaveLength(FOUR_EVENTS.length);
    for (const label of FOUR_EVENT_LABELS) expect(container.textContent).toContain(label);
  });

  // The defect this replaced: the markLine hung on `series[0]`, and the ECharts
  // legend hides a series without rebuilding the option, so muting the first
  // variable took every event marker with it. Its own series is unaffected --
  // and the legend cannot switch it off, because it has no entry there.
  it('keeps the markers when the first variable is hidden from the legend', () => {
    const option = optionWithEvents(FOUR_EVENTS);
    const firstName = (option.legend as { data: string[] }).data[0];
    const container = renderExpectingNoMissingModules({
      ...option,
      legend: { ...(option.legend as object), selected: { [firstName]: false } },
    } as RunTimeSeriesOption);

    expect(eventPaths(container)).toHaveLength(FOUR_EVENTS.length);
    for (const label of FOUR_EVENT_LABELS) expect(container.textContent).toContain(label);
  });

  // The annotation series is bound to y axis 0 so its markLine has a cartesian
  // system to resolve against. It carries no data, and an empty series must not
  // drag that axis' extent -- rule 2 is about what the axis contains.
  it('leaves every axis extent exactly where it was without the events', () => {
    const withEvents = renderExpectingNoMissingModules(optionWithEvents(FOUR_EVENTS));
    const without = renderExpectingNoMissingModules(
      optionFor(fourUnitRun, { width: RENDER_WIDTH })
    );

    expect(tickLabels(withEvents)).toEqual(tickLabels(without));
  });
});
