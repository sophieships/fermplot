import * as React from "react";
export interface CheckboxProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "type"> {
  /** Visible label rendered to the right of the box */
  label?: React.ReactNode;
}
export declare function Checkbox(props: CheckboxProps): JSX.Element;
