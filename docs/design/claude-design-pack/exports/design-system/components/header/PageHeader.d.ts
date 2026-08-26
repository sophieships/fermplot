import * as React from "react";
export interface PageHeaderProps extends React.HTMLAttributes<HTMLElement> {
  /** The run name, 30/600 Geist −0.015em — NEVER mono. At 375 it breaks at the underscore rather than shrinking. */
  title: React.ReactNode;
  /** Status chip beside the title — pass a <Badge variant="…"/>. */
  status?: React.ReactNode;
  /** Fact row, 12 muted, joined by · separators at 55%. Items are strings or {label, mono} — program, scale and organism codes set mono: true (mono 13 tabular). 7px under the title. */
  facts?: (React.ReactNode | { label: React.ReactNode; mono?: boolean })[];
  /** Started / Ended / Duration: dt 12 muted, dd mono 13 tabular; column gap 26. 13px under the facts. */
  meta?: { label: React.ReactNode; value: React.ReactNode }[];
  /** Right-aligned actions: md (32) buttons. Compare = primary, Export bundle = secondary, overflow = ghost. No orange here. */
  actions?: React.ReactNode;
}
export declare function PageHeader(props: PageHeaderProps): JSX.Element;
