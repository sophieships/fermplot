import * as React from "react";
export interface MetricPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Metric name, sentence case, 14/500. The panel title is the ONLY place the metric is named. */
  title: React.ReactNode;
  /** Unit in mono 12 next to the title — units live here, never per tick or per point. pH and RQ take no unit. */
  unit?: React.ReactNode;
  /** Series swatch (12×3, r2) — pass the slot colour, e.g. "var(--chart-1)". */
  swatch?: string;
  /** Renders the 24×24 per-panel menu button (Export PNG, View as table). */
  onMenu?: () => void;
  menuLabel?: string;
  /** Per-panel disclosure, 12 muted: "showing 800 of 5,214 points · extrema preserved" or "offline, no downsampling". */
  footnote?: React.ReactNode;
  /** Failed state: the panel keeps its frame, states the cause here, offers Retry. Cross-panel failures get a banner ABOVE the grid instead. */
  error?: React.ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  /** The chart (a ChartFrame). Panel height stays 245 so skeleton → data never reflows. */
  children?: React.ReactNode;
}
export declare function MetricPanel(props: MetricPanelProps): JSX.Element;
