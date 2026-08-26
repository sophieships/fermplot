import * as React from "react";
export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  /** JetBrains Mono at --text-mono 13px + tabular numerals — for hashes, lot numbers, numeric entry ONLY (run names stay in Geist) */
  mono?: boolean;
  /** Error border + error focus ring; sets aria-invalid */
  invalid?: boolean;
}
export declare function Input(props: InputProps): JSX.Element;
