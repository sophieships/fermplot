import * as React from "react";
export interface ChipBarProps extends React.HTMLAttributes<HTMLDivElement> {
  /** MetricChip children. Flex-wrap, gap 6. At 375 the bar scrolls inside its own container — the page never scrolls horizontally. */
  children?: React.ReactNode;
  /** Renders the dashed "Add metric" button (dashed = opt-in/add; --border → --primary on hover, label --primary). Opens the metric picker. */
  onAdd?: () => void;
  addLabel?: string;
}
export declare function ChipBar(props: ChipBarProps): JSX.Element;
