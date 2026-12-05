'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useCallback, useState } from 'react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { ErrorBoundary } from '@/components/error-boundary';
import { Button } from '@/components/ui/button';
import { countLabel, pluralize } from '@/lib/count-label';
import { formatUnitSymbol } from '@/lib/units';

interface MetricPanelBoundaryProps {
  metricName: string;
  slotColor: string;
  unit: string | null;
  onErrorChange: (error: Error | null) => void;
  children: React.ReactNode;
}

export function usePanelFailures(panels: readonly { code: string }[]) {
  // One token per metric code: a grid-wide token would remount every healthy panel and drop
  // the reader's zoom and cursor to retry the one that broke.
  const [retryTokens, setRetryTokens] = useState<ReadonlyMap<string, number>>(new Map());
  const [failed, setFailed] = useState<ReadonlySet<string>>(new Set());

  const markFailed = useCallback((code: string, isFailed: boolean) => {
    setFailed((current) => {
      if (current.has(code) === isFailed) return current;
      const next = new Set(current);
      if (isFailed) next.add(code);
      else next.delete(code);
      return next;
    });
  }, []);

  // Only panels still on screen: removing a chip must not leave its failure in the count.
  const failedCount = panels.filter((panel) => failed.has(panel.code)).length;

  const retryFailed = useCallback(() => {
    setRetryTokens((current) => {
      const next = new Map(current);
      for (const code of failed) next.set(code, (next.get(code) ?? 0) + 1);
      return next;
    });
  }, [failed]);

  // The token is in the key so a retry remounts the boundary: a boundary that has caught
  // keeps its state until it is replaced, and replacing it gives the panel a fresh chart.
  const boundaryKey = (code: string) => `${code}-${retryTokens.get(code) ?? 0}`;

  return { failedCount, markFailed, retryFailed, boundaryKey };
}

export function PanelFailureBanner({
  failedCount,
  panelCount,
  onRetry,
}: {
  failedCount: number;
  panelCount: number;
  onRetry: () => void;
}) {
  if (failedCount === 0) return null;
  return (
    <div
      className="mb-4 flex items-center gap-2 rounded-md border border-error/40 bg-error-bg px-2.5 py-2 text-sm text-error"
      data-testid="panel-failure-banner"
    >
      <IconAlertTriangle aria-hidden="true" className="size-4 shrink-0" />
      <span>
        <b className="font-medium">
          {failedCount} of {countLabel(panelCount, 'panel')} failed to draw.
        </b>{' '}
        The rest are current.
      </span>
      <span className="flex-1" />
      <Button variant="ghost" size="sm" className="text-error" onClick={onRetry}>
        <IconRefresh aria-hidden="true" />
        Retry {pluralize(failedCount, 'failed panel')}
      </Button>
    </div>
  );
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
      // eslint-disable-next-line no-restricted-syntax -- a render error boundary for one chart panel, not a query.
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
        {/* eslint-disable-next-line no-restricted-syntax -- a render error boundary for one chart panel, not a query. */}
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
