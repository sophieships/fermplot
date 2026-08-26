'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { ErrorBoundary } from '@/components/error-boundary';
import { Button } from '@/components/ui/button';
import { formatUnitSymbol } from '@/lib/units';

interface MetricPanelBoundaryProps {
  /** Named in the failure, because "a panel failed" does not say which reading is missing. */
  metricName: string;
  /** This panel's colour slot, resolved. The failed header wears the same swatch. */
  slotColor: string;
  /** The metric's unit symbol, or null for a dimensionless one. */
  unit: string | null;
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
      {/* The same header row a loaded panel draws — swatch, title, unit. Only the body
          changes when a panel fails: the chip that names this metric wears this colour,
          and dropping the swatch made the reader hunt for which reading went missing. */}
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
        {/* The exception's own words are a message to whoever wrote the chart, not to the
            scientist reading the run: "Cannot read properties of undefined (reading
            'clearRect')" tells them nothing they can act on, and reads as data loss when
            it is a rendering fault. The raw text stays on the element's title and in the
            console -- `ErrorBoundary` logs every error it catches. */}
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
