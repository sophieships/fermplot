import * as React from "react";
export interface ChartSeries { points: [number, number][]; label?: string; slot?: number; color?: string; }
export interface ChartFrameProps extends Omit<React.SVGAttributes<SVGSVGElement>, "width" | "height" | "cursor"> {
  /** Plot area width in px (313 at 1440 / 392 at 1024 / 283 at 375). Total svg = gutter + width. */
  width?: number;
  /** Plot area height. Always 150 in the run-detail grid. */
  height?: number;
  /** Y-axis gutter, 34. */ gutter?: number;
  /** X-axis band below the plot, 18. */ axisBand?: number;
  xDomain?: [number, number]; yDomain?: [number, number];
  xTicks?: { v: number; label?: string }[]; yTicks?: { v: number; label?: string }[];
  /** Online series, 1.5px stroke. Colour comes from slot (--chart-1…8) BY PLOT ORDER in this chart, never run identity. */
  series?: ChartSeries[];
  /** Offline assay points: good = r2.6 filled, suspect = r3.2 hollow. */
  markers?: { x: number; y: number; quality?: "good" | "suspect"; slot?: number; color?: string }[];
  /** Event rules: 1px --event with a 12px label rotated 90°. */
  events?: { x: number; label?: string }[];
  /** Phase bands: --event at 4%. Mark production only; the batch phase stays --card. */
  phases?: { from: number; to: number; label?: string }[];
  /** Linked cursor: 1px --primary rule, r3 --primary dots ringed --card, mono t-chip (42×15) on the axis band. Label is whole hours + h ("186 h"); x tick labels within 34px of the cursor are hidden. */
  cursor?: { x: number; label?: string; dots?: { y: number }[] };
  /** Direct labels at line ends. Default false — a single-series panel is labelled by its title; direct labels (or a legend) are mandatory on MULTI-series frames (chart-4 is 3.2:1 on white). */
  directLabels?: boolean;
}
export declare function ChartFrame(props: ChartFrameProps): JSX.Element;
