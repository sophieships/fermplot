'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { ErrorBoundary } from '@/components/error-boundary';
import { Button } from '@/components/ui/button';
import { formatUnitSymbol } from '@/lib/units';

interface MetricPanelBoundaryProps {
  metricName: string;
  slotColor: string;
  unit: string | null;
  onErrorChange: (error: Error | null) => void;
  children: React.ReactNode;
}

// Per panel, not around the grid: one boundary above it would answer a broken pH panel by
// blanking the run. The failed panel keeps its exact height so the grid does not reflow.
export function MetricPanelBoundary({
  metricName,
  slotColor,
  unit,
  onErrorChange,
  children,
}: MetricPanelBoundaryProps) {
  return (
    <ErrorBoundary
      onError={onErrorChange}
      fallback={({ error, reset }) => (
        <FailedPanel
          metricName={metricName}
          slotColor={slotColor}
          unit={unit}
          error={error}
          reset={reset}
        />
      )}
    >
      {children}
    </ErrorBoundary>
  );
}

// Effect-free: `fallback` is written inline, so it is a new component type on every grid
// render. An effect that reported from here would re-render the grid, remount this, and
// report again.
function FailedPanel({
  metricName,
  slotColor,
  unit,
  error,
  reset,
}: {
  metricName: string;
  slotColor: string;
  unit: string | null;
  error: Error;
  reset: () => void;
}) {
  const unitSymbol = formatUnitSymbol(unit);
  return (
    <section
      aria-label={`${metricName} — did not load`}
      className="rounded-lg border bg-card px-3 py-2.5"
      data-testid="metric-panel-failed"
      data-metric={metricName}
    >
      <header className="flex h-6 items-center gap-1.5">
        <span
          aria-hidden="true"
          className="h-[3px] w-3 shrink-0 rounded-[2px]"
          style={{ backgroundColor: slotColor }}
        />
        <span className="truncate text-sm font-medium">{metricName}</span>
        {unitSymbol && (
          <span className="shrink-0 font-mono text-xs text-muted-foreground">{unitSymbol}</span>
        )}
      </header>
      <div
        className="mt-1 flex flex-col items-center justify-center gap-1.5 rounded-md border border-dashed px-3 text-center"
        style={{ height: PANEL_CHART_HEIGHT_PX }}
      >
        <IconAlertTriangle aria-hidden="true" className="size-5 text-error" />
        <p className="text-sm font-medium">{metricName} did not load</p>
        <p className="text-xs text-muted-foreground" title={error.message}>
          The chart could not be drawn. Retry, or reload the page.
        </p>
        <Button variant="secondary" size="sm" className="mt-0.5" onClick={reset}>
          <IconRefresh aria-hidden="true" />
          Retry panel
        </Button>
      </div>
      <p className="mt-1.5 h-4 text-xs text-muted-foreground">no data rendered</p>
    </section>
  );
}
