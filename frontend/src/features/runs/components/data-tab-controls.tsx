'use client';

import { IconChartLine, IconLayoutGrid } from '@tabler/icons-react';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import type { RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import type { RunPlotLayoutMode } from '@/features/runs/hooks/use-run-plot-params';
import {
  MAX_PLOTTED_METRICS,
  METRIC_PRESETS,
  type MetricPresetId,
} from '@/features/runs/lib/metric-presets';

/**
 * Segmented control geometry, from the design: 30 outer, 24 inner, 2 padding, r 6 / 4.
 *
 * `first:`/`last:` are re-stated because `ToggleGroupItem` squares its inner corners for
 * the joined look this control does not have — its items are separate chips inside a
 * padded track.
 */
const SEGMENTED_CLASS = 'h-[30px] gap-0.5 rounded-md border bg-card p-0.5';
const SEGMENTED_ITEM_CLASS = [
  'h-6 min-w-0 flex-none rounded-[4px] px-2 text-xs font-medium',
  'first:rounded-l-[4px] last:rounded-r-[4px]',
  'text-muted-foreground hover:text-foreground',
  'data-[state=on]:bg-accent data-[state=on]:text-accent-foreground',
].join(' ');

interface DataTabControlsProps {
  preset: MetricPresetId;
  onPresetChange: (preset: MetricPresetId) => void;
  /** How many metrics this run carries, for the "Show all" label. */
  metricCount: number;
  showAll: boolean;
  onShowAllChange: (showAll: boolean) => void;
  xMode: RunTimeAxisMode;
  onXModeChange: (mode: RunTimeAxisMode) => void;
  /** Clock time needs an origin; a run of elapsed hours alone has none. */
  clockAvailable: boolean;
  layoutMode: RunPlotLayoutMode;
  onLayoutModeChange: (mode: RunPlotLayoutMode) => void;
}

/**
 * What the grid is showing, and how.
 *
 * Presets on the left because they are the question ("which metrics"), the axis and layout
 * switches on the right because they are the framing ("read against what"). "Show all" is
 * a checkbox and starts off: plotting 17 metrics is a thing a reader may ask for and never
 * a thing this tab should decide for them.
 */
export function DataTabControls({
  preset,
  onPresetChange,
  metricCount,
  showAll,
  onShowAllChange,
  xMode,
  onXModeChange,
  clockAvailable,
  layoutMode,
  onLayoutModeChange,
}: DataTabControlsProps) {
  return (
    <div className="flex flex-wrap items-center gap-3" data-testid="data-tab-controls">
      <ToggleGroup
        type="single"
        value={preset}
        // Radix reports "" when the pressed item is toggled off; a preset is always on.
        // Custom is dropped here as well as disabled below: it is a reading of the chips,
        // and "select Custom" has no meaning that could be honoured. It used to fall
        // through `defaultSelection` to the fallback and replace the reader's chips with
        // the run's first four metrics.
        onValueChange={(value) =>
          value && value !== 'custom' && onPresetChange(value as MetricPresetId)
        }
        className={SEGMENTED_CLASS}
        aria-label="Metric preset"
      >
        {METRIC_PRESETS.map((entry) => {
          // Shown always, so a hand-picked selection still reads as selected; reachable
          // only by hand-picking, which is the only thing that produces it.
          const reportsOnly = entry.id === 'custom' && preset !== 'custom';
          return (
            <ToggleGroupItem
              key={entry.id}
              value={entry.id}
              className={SEGMENTED_ITEM_CLASS}
              disabled={reportsOnly}
              title={
                reportsOnly
                  ? 'Custom is what the chips read as once they no longer match a preset.'
                  : undefined
              }
            >
              {entry.label}
            </ToggleGroupItem>
          );
        })}
      </ToggleGroup>

      <div className="flex items-center gap-2">
        <Checkbox
          id="show-all-metrics"
          checked={showAll}
          onCheckedChange={(checked) => onShowAllChange(checked === true)}
        />
        {/* The label may not claim what the grid will not do: past the cap the box plots
            the first twelve, so past the cap it says so. */}
        <Label htmlFor="show-all-metrics" className="text-xs font-normal">
          {metricCount > MAX_PLOTTED_METRICS ? (
            <>
              Show first{' '}
              <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span> of{' '}
              <span className="font-mono tabular-nums">{metricCount}</span> metrics
            </>
          ) : (
            <>
              Show all <span className="font-mono tabular-nums">{metricCount}</span> metrics
            </>
          )}
        </Label>
      </div>

      <span className="flex-1" />

      <ToggleGroup
        type="single"
        value={xMode}
        onValueChange={(value) => value && onXModeChange(value as RunTimeAxisMode)}
        className={SEGMENTED_CLASS}
        aria-label="X axis"
      >
        <ToggleGroupItem value="relative" className={SEGMENTED_ITEM_CLASS}>
          Elapsed h
        </ToggleGroupItem>
        <ToggleGroupItem
          value="clock"
          className={SEGMENTED_ITEM_CLASS}
          disabled={!clockAvailable}
          title={
            clockAvailable ? undefined : 'This run has no start timestamp to convert against.'
          }
        >
          Clock time
        </ToggleGroupItem>
      </ToggleGroup>

      <ToggleGroup
        type="single"
        value={layoutMode}
        onValueChange={(value) => value && onLayoutModeChange(value as RunPlotLayoutMode)}
        className={SEGMENTED_CLASS}
        aria-label="Layout"
      >
        <ToggleGroupItem value="panels" className={SEGMENTED_ITEM_CLASS}>
          <IconLayoutGrid aria-hidden="true" className="size-3.5" />
          Panels
        </ToggleGroupItem>
        <ToggleGroupItem value="overlay" className={SEGMENTED_ITEM_CLASS}>
          <IconChartLine aria-hidden="true" className="size-3.5" />
          Overlay
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
