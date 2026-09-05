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

// `first:`/`last:` are re-stated because `ToggleGroupItem` squares its inner corners.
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
  metricCount: number;
  showAll: boolean;
  onShowAllChange: (showAll: boolean) => void;
  showInvalidated: boolean;
  onShowInvalidatedChange: (showInvalidated: boolean) => void;
  invalidatedAvailable: boolean;
  xMode: RunTimeAxisMode;
  onXModeChange: (mode: RunTimeAxisMode) => void;
  clockAvailable: boolean;
  layoutMode: RunPlotLayoutMode;
  onLayoutModeChange: (mode: RunPlotLayoutMode) => void;
}

export function DataTabControls({
  preset,
  onPresetChange,
  metricCount,
  showAll,
  onShowAllChange,
  showInvalidated,
  onShowInvalidatedChange,
  invalidatedAvailable,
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
        // Radix reports "" when the pressed item is toggled off. Custom is dropped here as well as
        // disabled below: selecting it fell through `defaultSelection` and replaced the chips.
        onValueChange={(value) =>
          value && value !== 'custom' && onPresetChange(value as MetricPresetId)
        }
        className={SEGMENTED_CLASS}
        aria-label="Metric preset"
      >
        {METRIC_PRESETS.map((entry) => {
          // Custom is always rendered and is disabled unless it is the current preset.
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

      <div className="flex items-center gap-2">
        <Checkbox
          id="show-invalidated-points"
          checked={showInvalidated}
          disabled={!invalidatedAvailable}
          onCheckedChange={(checked) => onShowInvalidatedChange(checked === true)}
        />
        <Label
          htmlFor="show-invalidated-points"
          className="text-xs font-normal"
          title={
            invalidatedAvailable
              ? 'Curation marked these points invalid. They are excluded from the plot, the table and every calculation unless this is on.'
              : 'The overlay chart cannot mark an invalidated point, so it always shows the default reading.'
          }
        >
          Show invalidated points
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
            clockAvailable ? undefined : 'This run has no absolute origin to convert against.'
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
