import { formatMetricLabel } from '@/lib/units';
import type { AxisId, PlotLayout, PlotLayoutAxis } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

/**
 * Multi-axis layout maths ported from the legacy Dash app
 * (`archive/fermplot/app/src/update_graph/`). Plotly positions axes with
 * fractions of the figure; ECharts uses pixel margins plus per-axis offsets, so
 * the domain table below is kept verbatim and translated at the end.
 *
 * Pure on purpose: no ECharts import, so the numbers can be asserted directly.
 */

interface Breakpoint {
  width: number;
  /**
   * The two shrunken x-domain right edges, verbatim from `constants.py`, which
   * names the field only `domains`: `[0]` is used for two or three axes, `[1]`
   * for three or four. The descriptive names below are this port's.
   */
  domains: [number, number];
  /** Figure-fraction position of y3. */
  position: number;
}

/** Verbatim copy of `WIDTH_BREAKPOINTS` (`update_graph/constants.py:8-30`). */
export const WIDTH_BREAKPOINTS: readonly Breakpoint[] = [
  { width: 100, domains: [0.79, 0.58], position: 0.79 },
  { width: 200, domains: [0.8, 0.6], position: 0.8 },
  { width: 300, domains: [0.74, 0.56], position: 0.74 },
  { width: 400, domains: [0.76, 0.58], position: 0.76 },
  { width: 500, domains: [0.78, 0.62], position: 0.78 },
  { width: 600, domains: [0.8, 0.64], position: 0.8 },
  { width: 700, domains: [0.82, 0.66], position: 0.82 },
  { width: 800, domains: [0.84, 0.68], position: 0.84 },
  { width: 900, domains: [0.86, 0.72], position: 0.86 },
  { width: 1000, domains: [0.88, 0.76], position: 0.88 },
  { width: 1100, domains: [0.89, 0.78], position: 0.89 },
  { width: 1200, domains: [0.9, 0.8], position: 0.9 },
  { width: 1300, domains: [0.91, 0.82], position: 0.91 },
  { width: 1500, domains: [0.92, 0.84], position: 0.92 },
  { width: 1700, domains: [0.93, 0.86], position: 0.93 },
  { width: 2100, domains: [0.94, 0.88], position: 0.94 },
  { width: 2500, domains: [0.95, 0.9], position: 0.95 },
  { width: 3300, domains: [0.96, 0.92], position: 0.96 },
  { width: 4449, domains: [0.97, 0.94], position: 0.97 },
  { width: 4500, domains: [0.97, 0.94], position: 0.97 },
  { width: 5200, domains: [0.97, 0.94], position: 0.97 },
];

/**
 * Stand-in width when the container has not been measured. Only the pixel
 * conversion uses it -- the domain fractions still come from the legacy
 * no-width branch -- so the margins land in the right ballpark for a desktop
 * container.
 *
 * For a multi-axis layout this covers the first paint and the ResizeObserver
 * replaces it on the next frame. A layout with one drawn axis never measures at
 * all (see `run-time-series-chart.tsx`), so this is permanent there -- unless
 * the user hid their way down to one axis after it had measured, which keeps
 * the last width and can still engage the reserve cap below.
 */
export const UNMEASURED_WIDTH_PX = 800;

/** Legacy `add_trace_with_mode.py:5-6`: `lines+markers` while the series stays sparse. */
export const MAX_MARKER_POINTS = 50;

/**
 * Pixels reserved on each side of the plot for a Y axis *name*.
 *
 * A deliberate divergence, not a reproduction. The legacy reserved nothing:
 * `margin.autoexpand` only lets legends, colorbars, sliders and the like push
 * the margins, and the per-axis `automargin` that would have grown them for
 * tick labels and titles defaults to off and is never set (`update_graph.py:87`
 * is the only live margin line -- `constants.py:42` defines another that
 * nothing imports), so its y-titles ran off the paper. ECharts is no more
 * generous -- `containLabel` subtracts the tick-label rect alone
 * (`Grid.js:148` -> `estimateLabelUnionRect` in `lib/coord/axisHelper.js`) --
 * so applying the fractions to the full width put y1's name at x=-17 for every
 * axis count, and the outermost right-hand name at x=1230 with two units and
 * x=1205 with three, on a 1200px canvas. Applying them to the width left after
 * this reserve is what puts the names back on it.
 */
export const AXIS_NAME_ROOM_PX = 60;

/**
 * Legacy `get_y_title` (`graph_styling.py:53-56`) printed at most three entries
 * before appending ", ...". Same number, different unit of counting: the legacy
 * counted name/unit *groups* after `group_by_name_and_units` had collapsed
 * `X_1`/`X_2` into one, whereas this counts variables.
 */
export const MAX_TITLE_NAMES = 3;

/** Unit-group key for variables the backend delivers without a unit. */
export const NO_UNIT_KEY = '—';

/**
 * The legacy had four y-axis pickers, and only that cap of four carries over --
 * it assigned variables to them by hand, where this assigns one axis per unit.
 */
export const MAX_AXES = 4;

/**
 * Series colours, one per variable in `data.variables` order and cycled past
 * the tenth; the dark palette is the same list, one step lighter. They live in
 * this pure module rather than beside the option builder because the plot
 * builder (`features/runs/components/plot-builder.tsx`) paints a swatch per
 * axis and has to land on the same colour the curve does. The option builder
 * indexes these arrays by hand rather than through {@link seriesColorFor}, so
 * the two indexings have to move together.
 */
export const SERIES_COLORS = [
  '#2563eb',
  '#22c55e',
  '#f59e42',
  '#a855f7',
  '#ec4899',
  '#14b8a6',
  '#f43f5e',
  '#8b5cf6',
  '#06b6d4',
  '#84cc16',
];

export const SERIES_COLORS_DARK = [
  '#60a5fa',
  '#34d399',
  '#fbbf24',
  '#c084fc',
  '#f472b6',
  '#2dd4bf',
  '#fb7185',
  '#a78bfa',
  '#22d3ee',
  '#a3e635',
];

/** The colour a variable's curve is drawn in, keyed by its index in `data.variables`. */
export function seriesColorFor(variableIndex: number, isDark: boolean): string {
  const palette = isDark ? SERIES_COLORS_DARK : SERIES_COLORS;
  return palette[variableIndex % palette.length];
}

const MARKER_SYMBOLS = ['circle', 'rect', 'triangle', 'diamond', 'pin', 'arrow'] as const;

export interface AxisPlacement {
  position: 'left' | 'right';
  /** Pixels outward from the grid edge the axis is anchored to. */
  offset: number;
}

export interface AxisLayout {
  gridLeft: number;
  gridRight: number;
  positions: Record<AxisId, AxisPlacement>;
}

interface PlotlyDomain {
  /** Right edge of the x domain as a figure fraction; the left edge is always 0. */
  domainRight: number;
  y3Position: number;
}

const FULL_WIDTH: PlotlyDomain = { domainRight: 1, y3Position: 1 };

/**
 * `get_breakpoint_for_graph_width`: first breakpoint the width falls short of.
 *
 * One deliberate divergence: the legacy bucketed on the raw `window_width`
 * while sizing the figure to `window_width - GRAPH_PADDING`
 * (`update_graph.py:24,81`). A container-measured chart has no such padding to
 * subtract, so the same measurement feeds both here.
 */
function breakpointForWidth(width: number): Breakpoint {
  return (
    WIDTH_BREAKPOINTS.find((bp) => width < bp.width) ??
    WIDTH_BREAKPOINTS[WIDTH_BREAKPOINTS.length - 1]
  );
}

/** `handle_no_graph_width`. Legacy returned `None` outside 1-4 axes; full width is the safe stand-in. */
function unmeasuredDomain(usedAxes: readonly AxisId[]): PlotlyDomain {
  const has = (id: AxisId) => usedAxes.includes(id);

  switch (usedAxes.length) {
    case 1:
      return FULL_WIDTH;
    case 2:
      return has(1) || has(2) ? FULL_WIDTH : { domainRight: 0.925, y3Position: 0.925 };
    case 3:
      if (has(1) && has(2)) return { domainRight: 0.925, y3Position: 1 };
      if (has(1)) return { domainRight: 0.925, y3Position: 0.925 };
      return { domainRight: 0.85, y3Position: 0.925 };
    case 4:
      return { domainRight: 0.85, y3Position: 0.925 };
    default:
      return FULL_WIDTH;
  }
}

/**
 * `handle_graph_width_within_breakpoints`. The legacy
 * `handle_graph_width_exceeds_breakpoints` branch is not ported separately: it
 * called this same function with the last breakpoint, which is exactly what
 * `breakpointForWidth` already returns once the width exceeds the table.
 */
function measuredDomain(usedAxes: readonly AxisId[], bp: Breakpoint): PlotlyDomain {
  const has = (id: AxisId) => usedAxes.includes(id);

  switch (usedAxes.length) {
    case 1:
      return FULL_WIDTH;
    case 2:
      if (has(1)) return FULL_WIDTH;
      if (has(2) && has(3)) return { domainRight: bp.domains[0], y3Position: 1 };
      return { domainRight: bp.domains[0], y3Position: bp.domains[0] };
    case 3:
      if (has(1) && has(2)) return { domainRight: bp.domains[0], y3Position: 1 };
      if (has(1)) return { domainRight: bp.domains[0], y3Position: bp.domains[0] };
      return { domainRight: bp.domains[1], y3Position: bp.position };
    case 4:
      return { domainRight: bp.domains[1], y3Position: bp.position };
    default:
      return FULL_WIDTH;
  }
}

/**
 * Grid margins and axis placement for the axes in use.
 *
 * The Plotly domain `[0, d]` becomes a `(1 - d)` share of the width left after
 * {@link AXIS_NAME_ROOM_PX} is reserved at each edge. That share is the gutter
 * y3 and y4 are offset into: y2 stays at the plot edge, y3 lands on the legacy
 * `position`, y4 on the inner edge of the right-hand name reserve.
 */
export function axisLayout(width: number | null, usedAxes: readonly AxisId[]): AxisLayout {
  const { domainRight, y3Position } =
    width == null
      ? unmeasuredDomain(usedAxes)
      : measuredDomain(usedAxes, breakpointForWidth(width));
  const pixels = width ?? UNMEASURED_WIDTH_PX;
  // Capped at a quarter of the width the caller passed, so two reserves can
  // never exceed it. That is the floor, not a guarantee of a usable plot: with
  // containLabel ECharts subtracts each axis's tick labels on top, unclamped,
  // so a four-axis run still runs out of room somewhere under 300px. The plot
  // builder narrows that by drawing fewer axes, not different margins here. Note
  // the cap is inert on the unmeasured path, where `pixels` is a constant.
  const room = Math.min(AXIS_NAME_ROOM_PX, pixels / 4);
  const plotWidth = pixels - 2 * room;
  const gutter = (1 - domainRight) * plotWidth;

  return {
    // The legacy x domain always started at 0; containLabel then adds the
    // tick-label inset, and the reserve leaves room for y1's name outside that.
    gridLeft: room,
    gridRight: gutter + room,
    positions: {
      1: { position: 'left', offset: 0 },
      2: { position: 'right', offset: 0 },
      3: { position: 'right', offset: (y3Position - domainRight) * plotWidth },
      4: { position: 'right', offset: gutter },
    },
  };
}

/** Groups variables by unit in first-seen order; a missing unit keys as {@link NO_UNIT_KEY}. */
export function groupVariablesByUnit(
  variables: readonly RunDataVariable[]
): Map<string, RunDataVariable[]> {
  const groups = new Map<string, RunDataVariable[]>();

  for (const variable of variables) {
    const key = variable.unit ?? NO_UNIT_KEY;
    const group = groups.get(key);
    if (group) group.push(variable);
    else groups.set(key, [variable]);
  }

  return groups;
}

/** One axis per unit in first-seen order; units past the fourth fold into axis 4. */
export function defaultAxisAssignment(variables: readonly RunDataVariable[]): PlotLayout {
  const axes: PlotLayoutAxis[] = [];

  for (const [key, group] of groupVariablesByUnit(variables)) {
    const names = group.map((variable) => variable.variable_name);

    if (axes.length < MAX_AXES) {
      axes.push({
        id: (axes.length + 1) as AxisId,
        unit: key === NO_UNIT_KEY ? null : key,
        variables: names,
      });
      continue;
    }

    const overflow = axes[MAX_AXES - 1];
    overflow.variables.push(...names);
    overflow.mixed = true;
  }

  return { axes, hidden: [] };
}

/**
 * The axes an option built from this layout actually draws.
 *
 * `hidden` is resolved away and an axis left with nothing is dropped: it would
 * otherwise still be titled, coloured and paid for in gutter while drawing
 * nothing. Hiding every variable would leave no axis at all, which ECharts
 * throws on, so that case keeps the stored axes -- an empty plot that still has
 * its scales beats a crash.
 *
 * Shared so the option builder and the chart's width measuring agree on how
 * many axes there are; a stored layout can hide the difference. The axes keep
 * the ids they were stored under -- `run-time-series-option.ts` renumbers by
 * drawn position, which is what `hidden` can shift.
 */
export function drawnAxes(layout: PlotLayout): PlotLayoutAxis[] {
  const hidden = new Set(layout.hidden);
  const drawn = layout.axes
    .map((axis) => ({
      ...axis,
      variables: axis.variables.filter((name) => !hidden.has(name)),
    }))
    .filter((axis) => axis.variables.length > 0);

  return drawn.length > 0 ? drawn : layout.axes;
}

/**
 * Marker symbol for a series.
 *
 * The legacy app reset its symbol counter per axis
 * (`update_graph.py:29,58,63`), which gave every axis a circle for its first
 * series. Offsetting the cycle by the axis keeps the per-axis reset while
 * letting two axes' first series be told apart.
 *
 * `axisIndex` is the 0-based position in the rendered axis array -- the same
 * number ECharts calls `yAxisIndex` -- not the 1-based {@link AxisId}.
 */
export function markerSymbolFor(axisIndex: number, seriesIndexWithinAxis: number): string {
  return MARKER_SYMBOLS[(axisIndex + seriesIndexWithinAxis) % MARKER_SYMBOLS.length];
}

/** Legacy `add_trace_with_mode`: `lines+markers` while the non-null count stays small. */
export function showMarkers(nonNullCount: number): boolean {
  return nonNullCount <= MAX_MARKER_POINTS;
}

/**
 * Axis title.
 *
 * The elision follows legacy `get_y_title`; the naming rule does not. The
 * legacy always printed `Name unit` per group and never named an axis by its
 * unit alone, which only makes sense now that an axis holds exactly one unit.
 *
 * A single-unit axis is named by its unit alone -- every series on it already
 * carries its own name in the legend -- except when it holds exactly one
 * variable, where `Name (unit)` reads better. A mixed or unitless axis falls
 * back to the variable names, elided after three.
 *
 * `displayNames` maps `variable_name` to its display name; the layout stores
 * identities, and the title should read the way the legend does.
 */
export function axisTitle(
  axis: PlotLayoutAxis,
  displayNames?: ReadonlyMap<string, string>
): string {
  const label = (name: string) => displayNames?.get(name) ?? name;

  if (axis.unit && !axis.mixed) {
    return axis.variables.length === 1
      ? formatMetricLabel(label(axis.variables[0]), axis.unit)
      : axis.unit;
  }

  const shown = axis.variables.slice(0, MAX_TITLE_NAMES).map(label).join(', ');
  return axis.variables.length > MAX_TITLE_NAMES ? `${shown}, …` : shown;
}
