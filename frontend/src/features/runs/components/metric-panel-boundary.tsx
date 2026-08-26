'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { ErrorBoundary } from '@/components/error-boundary';
import { Button } from '@/components/ui/button';

interface MetricPanelBoundaryProps {
  /** Named in the failure, because "a panel failed" does not say which reading is missing. */
  metricName: string;
  /** Called with what this panel is holding, so the grid counts the failures in one banner. */
  onErrorChange: (error: Error | null) => void;
  children: React.ReactNode;
}

/**
 * One panel's failure, kept to one panel.
 *
 * The grid's whole value is that eleven readings survive the twelfth going wrong, so the
 * boundary is per panel and not around the grid: a single boundary above it would answer a
 * broken pH panel by blanking the run.
 *
 * The failed panel keeps its frame and its exact height, so the grid does not reflow around
 * the hole — the reader's other panels stay where they were while they read them.
 */
export function MetricPanelBoundary({
  metricName,
  onErrorChange,
  children,
}: MetricPanelBoundaryProps) {
  return (
    <ErrorBoundary
      onError={onErrorChange}
      fallback={({ error, reset }) => (
        <FailedPanel metricName={metricName} error={error} reset={reset} />
      )}
    >
      {children}
    </ErrorBoundary>
  );
}

/**
 * Deliberately effect-free.
 *
 * The `fallback` prop above is written inline, so it is a new component type on every
 * render of the grid — including the render the failure itself causes. An effect here
 * would run on each of those, and reporting from it would re-render the grid, which would
 * remount this, which would report again.
 */
function FailedPanel({
  metricName,
  error,
  reset,
}: {
  metricName: string;
  error: Error;
  reset: () => void;
}) {
  return (
    <section
      aria-label={`${metricName} — did not load`}
      className="rounded-lg border bg-card px-3 py-2.5"
      data-testid="metric-panel-failed"
      data-metric={metricName}
    >
      <header className="flex h-6 items-center gap-1.5">
        <span className="truncate text-sm font-medium">{metricName}</span>
      </header>
      <div
        className="mt-1 flex flex-col items-center justify-center gap-1.5 rounded-md border border-dashed px-3 text-center"
        style={{ height: PANEL_CHART_HEIGHT_PX }}
      >
        <IconAlertTriangle aria-hidden="true" className="size-5 text-error" />
        <p className="text-sm font-medium">{metricName} did not load</p>
        <p className="text-xs text-muted-foreground">{error.message}</p>
        <Button variant="secondary" size="sm" className="mt-0.5" onClick={reset}>
          <IconRefresh aria-hidden="true" />
          Retry panel
        </Button>
      </div>
      <p className="mt-1.5 h-4 text-xs text-muted-foreground">no data rendered</p>
    </section>
  );
}
