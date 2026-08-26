import * as React from "react";
export interface SheetProps {
  open?: boolean;
  onClose?: () => void;
  title: React.ReactNode;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  /** px, default 400 */
  width?: number;
  /** Render in-flow instead of fixed overlay (specimens) */
  inline?: boolean;
}
export declare function Sheet(props: SheetProps): JSX.Element;
