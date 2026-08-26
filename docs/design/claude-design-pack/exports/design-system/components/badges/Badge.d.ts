import * as React from "react";
export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  /** Run status: draft (dashed) | pending | running | completed | failed | aborted | archived.
      Data quality (always glyph + label): good ✓ | suspect ! | bad ✕.
      Validation: info | warn | error | stale (dashed). */
  variant?: "draft" | "pending" | "running" | "completed" | "failed" | "aborted" | "archived" | "good" | "suspect" | "bad" | "info" | "warn" | "error" | "stale";
  /** Custom label; defaults to the capitalized variant name */
  children?: React.ReactNode;
}
export declare function Badge(props: BadgeProps): JSX.Element;
