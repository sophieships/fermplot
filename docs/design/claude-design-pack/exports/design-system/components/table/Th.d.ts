import * as React from "react";
export interface ThProps extends React.ThHTMLAttributes<HTMLTableCellElement> {
  /** Unit lives in the HEADER, in JetBrains Mono 12px — e.g. "10⁶ cells/mL", "g/L", "%" (pH has none) — never repeated per cell */
  unit?: string;
  /** Right-align (pair with numeric Td column) */
  numeric?: boolean;
}
export declare function Th(props: ThProps): JSX.Element;
