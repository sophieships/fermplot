import * as React from "react";
export interface TabItem { value: string; label: React.ReactNode; /** optional mono count, e.g. run totals */ count?: number; }
export interface TabsProps extends React.HTMLAttributes<HTMLDivElement> {
  items: TabItem[];
  /** Controlled active value */
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
}
export declare function Tabs(props: TabsProps): JSX.Element;
