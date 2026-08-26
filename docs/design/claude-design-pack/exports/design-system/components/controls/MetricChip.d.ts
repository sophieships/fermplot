import * as React from "react";
export interface MetricChipProps extends Omit<React.HTMLAttributes<HTMLSpanElement>, "children"> {
  /** Metric name, sentence case, 12/500. */ label: React.ReactNode;
  /** Unit in mono 12 muted, beside the label — same unit-in-title rule as panels; omit for pH and RQ. */ unit?: React.ReactNode;
  /** Series slot 1–8 → --chart-N swatch (12×3). Assigned by plot order, never run identity. */ slot?: number;
  /** Explicit swatch colour; overrides slot. */ swatch?: string;
  /** Renders the 18×18 remove button (Tabler x, icon 12). */ onRemove?: () => void;
  removeLabel?: string;
}
export declare function MetricChip(props: MetricChipProps): JSX.Element;
