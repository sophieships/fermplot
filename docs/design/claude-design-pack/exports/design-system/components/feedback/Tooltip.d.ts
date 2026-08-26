import * as React from "react";
export interface TooltipProps extends React.HTMLAttributes<HTMLSpanElement> {
  /** Tooltip content — keep to provenance facts: value, unit, timestamp, source */
  label: React.ReactNode;
  side?: "top" | "bottom" | "left" | "right";
  /** Force visible (specimens/demos) */
  open?: boolean;
  children: React.ReactNode;
}
export declare function Tooltip(props: TooltipProps): JSX.Element;
