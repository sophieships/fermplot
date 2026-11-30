import type { ChartTheme } from '@/lib/chart-theme';
import { formatMetricLabel } from '@/lib/units';
import type { AxisId, PlotLayout, PlotLayoutAxis } from '@/lib/validation/plot-layout.schema';

// Multi-axis layout ported from the legacy Dash app (`sophieships/fermplot-legacy`, `app/src/update_graph/`):
// Plotly figure fractions, translated to ECharts pixel margins in `axisLayout`.

interface Breakpoint {
  width: number;
  /** Plotly x-domain right edges: `[0]` for two or three axes, `[1]` for three or four. */
  domains: [number, number];
  position: number;
}

/** Verbatim copy of the legacy `WIDTH_BREAKPOINTS` (`app/src/update_graph/constants.py:8-30`). */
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

export const UNMEASURED_WIDTH_PX = 800;

export const MAX_MARKER_POINTS = 50;

// The grid holds only its tick labels (`outerBoundsContain: 'axisLabel'`), so without this
// reserve the axis names render off-canvas (y1 at x=-17, the outer right name past x=1200).
export const AXIS_NAME_ROOM_PX = 60;

// With no axis on the right the margin holds no axis name; the last x tick label is
// right-aligned to the plot edge, so the margin only spaces the plot from the canvas edge.
const RIGHT_EDGE_PX = 16;

export const MAX_TITLE_NAMES = 3;

/**
 * Colour by index in `data.variables` (all of them, not the drawn ones), so hiding one
 * leaves the others their colour. The chip bar and Overlay header use the same lookup.
 */
export function seriesColorFor(variableIndex: number, theme: ChartTheme): string {
  return theme.series[variableIndex % theme.series.length];
}

const MARKER_SYMBOLS = ['circle', 'rect', 'triangle', 'diamond', 'pin', 'arrow'] as const;

export interface AxisPlacement {
  position: 'left' | 'right';
  offset: number;
}

export interface AxisLayout {
  gridLeft: number;
  gridRight: number;
  positions: Record<AxisId, AxisPlacement>;
}

interface PlotlyDomain {
  domainRight: number;
  y3Position: number;
}

const FULL_WIDTH: PlotlyDomain = { domainRight: 1, y3Position: 1 };

/** Legacy `get_breakpoint_for_graph_width`: the first breakpoint the width falls short of. */
function breakpointForWidth(width: number): Breakpoint {
  return (
    WIDTH_BREAKPOINTS.find((bp) => width < bp.width) ??
    WIDTH_BREAKPOINTS[WIDTH_BREAKPOINTS.length - 1]
  );
}

/** Legacy `handle_no_graph_width`; full width where the legacy returned `None`. */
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

/** Legacy `handle_graph_width_within_breakpoints`. */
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

/** Grid margins and axis placement for the axes in use. */
export function axisLayout(width: number | null, usedAxes: readonly AxisId[]): AxisLayout {
  const { domainRight, y3Position } =
    width == null
      ? unmeasuredDomain(usedAxes)
      : measuredDomain(usedAxes, breakpointForWidth(width));
  const pixels = width ?? UNMEASURED_WIDTH_PX;
  // Capped so two reserves never exceed the width; ECharts does not clamp grid width.
  const room = Math.min(AXIS_NAME_ROOM_PX, pixels / 4);
  const plotWidth = pixels - 2 * room;
  const gutter = (1 - domainRight) * plotWidth;

  return {
    gridLeft: room,
    gridRight: usedAxes.some((id) => id !== 1) ? gutter + room : RIGHT_EDGE_PX,
    positions: {
      1: { position: 'left', offset: 0 },
      2: { position: 'right', offset: 0 },
      3: { position: 'right', offset: (y3Position - domainRight) * plotWidth },
      4: { position: 'right', offset: gutter },
    },
  };
}

/**
 * The axes the option draws, with `hidden` resolved. ECharts throws on an empty `yAxis`,
 * so hiding every variable keeps the stored axes.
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

/** Marker symbol for a series. `axisIndex` is the 0-based `yAxisIndex`, not the 1-based `AxisId`. */
export function markerSymbolFor(axisIndex: number, seriesIndexWithinAxis: number): string {
  return MARKER_SYMBOLS[(axisIndex + seriesIndexWithinAxis) % MARKER_SYMBOLS.length];
}

export function showMarkers(nonNullCount: number): boolean {
  return nonNullCount <= MAX_MARKER_POINTS;
}

/** Axis title: the unit alone, `Name (unit)` for a lone variable, else names elided after three. */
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
