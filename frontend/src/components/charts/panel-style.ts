// Read by routes that load ECharts on demand, so this module must not import it.

export const EVENT_LABEL_SIZE_PX = 11;
const EVENT_LABEL_LINE_PX = EVENT_LABEL_SIZE_PX + 2;
// Between the plot's top edge and the labels' baseline: the leader of a moved label runs here.
export const EVENT_LABEL_LIFT_PX = 6;
/** The band above the plot the labels are drawn in. */
export const EVENT_LABEL_STRIP_PX = EVENT_LABEL_LIFT_PX + EVENT_LABEL_LINE_PX;

const PANEL_PLOT_HEIGHT_PX = 150;
// Tick labels, then the axis title under them.
export const PANEL_X_AXIS_BAND_PX = 36;
// The event labels and the y-axis unit sit above the plot, clear of the curves.
export const PANEL_TOP_PX = EVENT_LABEL_STRIP_PX + 2;

/** Canvas height; skeleton and failed panels reserve the same box. */
export const PANEL_CHART_HEIGHT_PX = PANEL_TOP_PX + PANEL_PLOT_HEIGHT_PX + PANEL_X_AXIS_BAND_PX;

export const SERIES_LINE_WIDTH_PX = 1.5;

/** Solid, dashed, dotted and dash-dot, in pixels at `SERIES_LINE_WIDTH_PX`. */
export const SERIES_LINE_DASHES: readonly (readonly number[] | null)[] = [
  null,
  [6, 3],
  [1.5, 2.5],
  [8, 3, 1.5, 3],
];

export function seriesLineDash(dash: number | undefined): number[] | null {
  const index = dash ?? 0;
  const pattern = SERIES_LINE_DASHES[index];
  if (pattern === undefined) return [2 + (index % 6) * 1.5, 3, 2 + Math.floor(index / 6) * 1.5, 3];
  return pattern ? [...pattern] : null;
}
