import * as React from "react";
export interface SkeletonProps extends React.HTMLAttributes<HTMLSpanElement> {
  width?: number | string; height?: number | string;
  /** Plot-area block: --muted at 62% instead of solid --muted. */ plot?: boolean;
}
/** Static block, --muted, r4. NO pulse, no shimmer — the system allows 120ms colour transitions only. */
export declare function Skeleton(props: SkeletonProps): JSX.Element;
export interface SkeletonPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Height of the plot placeholder (plot 150 + axis band 18 = 168 default) so the panel totals the same 245 as a loaded MetricPanel. */
  plotHeight?: number;
}
/** A MetricPanel-shaped skeleton: same frame, same padding, same header height, same total height — data arriving never reflows the grid. */
export declare function SkeletonPanel(props: SkeletonPanelProps): JSX.Element;
