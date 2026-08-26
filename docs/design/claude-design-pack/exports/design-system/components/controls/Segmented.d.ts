import * as React from "react";
export interface SegmentedItem { value: string; label: React.ReactNode; icon?: React.ReactNode; }
export interface SegmentedProps extends Omit<React.HTMLAttributes<HTMLDivElement>, "defaultValue" | "onChange"> {
  /** 2–4 mutually exclusive options. h30 outer / 24 inner, pad 2, r6/4; --card on --border, selected --accent. */
  items: SegmentedItem[];
  value?: string; defaultValue?: string;
  onValueChange?: (value: string) => void;
  /** aria-label for the group ("Preset", "X axis", "Layout"). */ label?: string;
}
export declare function Segmented(props: SegmentedProps): JSX.Element;
