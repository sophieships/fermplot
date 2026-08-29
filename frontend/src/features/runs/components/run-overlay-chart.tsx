'use client';

import dynamic from 'next/dynamic';
import type { ChartWindow } from '@/components/charts/chart-window';
import { RUN_CHART_HEIGHT_CLASS } from '@/components/charts/run-chart-height';
import { Skeleton } from '@/components/ui/skeleton';
import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import { overlayAxisGroup } from '@/features/runs/lib/run-panel-data';
import { formatUnitSymbol } from '@/lib/units';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type {
  RunDataResponse,
  RunDataVariable,
  RunEventSummary,
} from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';

// ECharts is 219 kB of the /runs/[id] first load; Overlay is the exception mode, so its
// chart is fetched only when a reader asks for it.
const RunTimeSeriesChart = dynamic(
  () => import('@/components/charts/run-time-series-chart').then((m) => m.RunTimeSeriesChart),
  { ssr: false, loading: () => <Skeleton className={`${RUN_CHART_HEIGHT_CLASS} w-full`} /> }
);

interface RunOverlayChartProps {
  data: RunDataResponse;
  /** The plotted metrics, in chip order — which is also colour order. */
  variables: readonly RunDataVariable[];
  assayResults: AssayResultRead[];
  samples: SampleRead[];
  events?: readonly RunEventSummary[];
  runStartTsUtc?: string | null;
  slotColor: (slot: number) => string;
  onZoomChange?: (window: ChartWindow | null) => void;
}

/** Left, then right. A third scale in the gutter is what the panel grid replaced. */
const AXIS_SIDES = ['left', 'right'] as const;

/**
 * Two curves against each other, and nothing more.
 *
 * Overlay exists for the one reading a panel grid cannot give — "did this rise while that
 * fell" — and its value collapses the moment a third scale is stacked into the right-hand
 * gutter, which is what the single chart this replaced did with four. So it plots one axis
 * group: the first two units in chip order, both named in the header with the side they
 * are on, and everything else named in the footnote rather than squeezed in.
 */
export function RunOverlayChart({
  data,
  variables,
  assayResults,
  samples,
  events,
  runStartTsUtc,
  slotColor,
  onZoomChange,
}: RunOverlayChartProps) {
  const { axes, leftBehind } = overlayAxisGroup(variables);
  // Every selected variable stays in `data.variables`, in chip order, because that index
  // *is* the colour slot (`seriesColorFor`). Handing the chart `axes.flat()` instead --
  // the same variables grouped by unit -- renumbered them, so OD 600 wore its chip's green
  // on the chip bar and Dry Cell Weight's pink on the curve. The axis group is expressed
  // in the layout, which references variables by name and does not need them reordered,
  // and the ones it could not take are hidden rather than dropped.
  const plottedData: RunDataResponse = { ...data, variables: [...variables] };
  const layout: PlotLayout = {
    axes: axes.map((group, index) => ({
      id: (index + 1) as 1 | 2,
      unit: group[0]?.unit ?? null,
      variables: group.map((variable) => variable.variable_name),
    })),
    hidden: leftBehind.map((variable) => variable.variable_name),
  };

  return (
    <section
      className="rounded-lg border bg-card px-3 py-2.5"
      aria-label="Overlay — one axis group"
      data-testid="run-overlay-chart"
    >
      <header className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
        <span className="text-sm font-medium">Overlay — one axis group</span>
        <span className="flex-1" />
        {axes.map((group, index) => (
          <span key={AXIS_SIDES[index]} className="flex items-center gap-1.5 text-xs">
            <span
              aria-hidden="true"
              className="h-[3px] w-3 rounded-[2px]"
              style={{ backgroundColor: slotColor(variables.indexOf(group[0])) }}
            />
            {group
              .map((variable) =>
                metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null)
              )
              .join(', ')}
            {group[0]?.unit && (
              <span className="font-mono text-muted-foreground">
                {formatUnitSymbol(group[0].unit)}
              </span>
            )}
            <span className="text-muted-foreground">{AXIS_SIDES[index]}</span>
          </span>
        ))}
      </header>
      <RunTimeSeriesChart
        data={plottedData}
        layout={layout}
        assayResults={assayResults}
        samples={samples}
        events={events}
        runStartTsUtc={runStartTsUtc}
        onZoomChange={onZoomChange}
      />
      <p className="mt-1.5 text-xs text-muted-foreground">
        Overlay plots one axis group — two y-axes maximum.
        {leftBehind.length > 0 && (
          <>
            {' '}
            {leftBehind
              .map((variable) =>
                metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null)
              )
              .join(', ')}{' '}
            {leftBehind.length === 1 ? 'stays' : 'stay'} in Panels view.
          </>
        )}
      </p>
    </section>
  );
}
