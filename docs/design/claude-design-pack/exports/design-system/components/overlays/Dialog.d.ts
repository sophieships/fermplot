import * as React from "react";
export interface DialogProps {
  open?: boolean;
  onClose?: () => void;
  title: React.ReactNode;
  children?: React.ReactNode;
  /** Action row, right-aligned — destructive/primary action last */
  footer?: React.ReactNode;
  /** px, default 440 */
  width?: number;
  /** Render in-flow instead of fixed overlay (specimens) */
  inline?: boolean;
}
export declare function Dialog(props: DialogProps): JSX.Element;
