import * as React from "react";
export interface TdProps extends React.TdHTMLAttributes<HTMLTableCellElement> {
  /** Right-aligned with tabular numerals — REQUIRED on every numeric column */
  numeric?: boolean;
  /** JetBrains Mono at --text-mono 13px — for hashes and lot numbers ONLY; run names are sans (use strong) */
  mono?: boolean;
  /** Geist 500 — for run names (never mono) */
  strong?: boolean;
  /** Muted foreground for secondary values */
  muted?: boolean;
}
export declare function Td(props: TdProps): JSX.Element;
