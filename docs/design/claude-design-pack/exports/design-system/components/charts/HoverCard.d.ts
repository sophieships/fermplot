import * as React from "react";
export interface HoverCardRow {
  /** Metric name, sentence case, 12px. */ label: React.ReactNode;
  /** Value, mono 13 tabular. */ value: React.ReactNode;
  /** Unit after the value, muted 12. pH and RQ take none. */ unit?: React.ReactNode;
  /** Quality glyph column: ✓ / ! / ✕, mono 700 — glyph, never colour alone. */ quality?: "good" | "suspect" | "bad";
  slot?: number; swatch?: string;
}
export interface HoverCardProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Left: the shared t, mono 13/500 tabular ("t = 186.0 h") — NOT the run name. */ title: React.ReactNode;
  /** Right: the clock time at t, mono 12 muted. One card serves ALL panels. */ meta?: React.ReactNode;
  /** One row per series: swatch 12×3 · label · mono value + muted unit · quality glyph. Row height 21. */ rows?: HoverCardRow[];
  /** Legend/annotation line under a 1px --border, 12 muted: "✓ good · ! suspect — viability point flagged by range rule". */ footer?: React.ReactNode;
}
export declare function HoverCard(props: HoverCardProps): JSX.Element;
