import * as React from "react";
export interface EmptyStateProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Tabler inline SVG, 24 grid, stroke 2. Defaults to chart-line. */ icon?: React.ReactNode;
  /** Heading, 14/500, sentence case. */ title?: React.ReactNode;
  /** EXACTLY one sentence, 14 muted — literal, states what's missing and what to do. */ children?: React.ReactNode;
  /** EXACTLY one action, a primary Button. */ action?: React.ReactNode;
}
export declare function EmptyState(props: EmptyStateProps): JSX.Element;
