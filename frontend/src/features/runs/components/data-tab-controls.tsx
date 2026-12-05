'use client';

import { IconChartLine, IconLayoutGrid } from '@tabler/icons-react';
import type { RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import type { RunPlotLayoutMode } from '@/features/runs/hooks/use-run-plot-params';
import {
  MAX_PLOTTED_METRICS,
  type MetricPresetId,
  offeredPresets,
} from '@/features/runs/lib/metric-presets';

interface DataTabControlsProps {
  preset: MetricPresetId;
  onPresetChange: (preset: MetricPresetId) => void;
  metricCount: number;
  showAll: boolean;
  onShowAllChange: (showAll: boolean) => void;
  showInvalidated: boolean;
  onShowInvalidatedChange: (showInvalidated: boolean) => void;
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
        // Radix reports "" when the pressed item is toggled off. Custom is dropped: selecting it
        // fell through `defaultSelection` and replaced the chips.
        onValueChange={(value) =>
          value && value !== 'custom' && onPresetChange(value as MetricPresetId)
        }
        variant="segmented"
        aria-label="Metric preset"
      >
        {offeredPresets(preset).map((entry) => (
          <ToggleGroupItem key={entry.id} value={entry.id}>
            {entry.label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>

      <div className="flex items-center gap-2">
        <Checkbox
          id="show-all-metrics"
          checked={showAll}
          onCheckedChange={(checked) => onShowAllChange(checked === true)}
        />
        <Label htmlFor="show-all-metrics" variant="option" size="sm">
          {metricCount > MAX_PLOTTED_METRICS ? (
            <>
              Show first <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span> of{' '}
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
          onCheckedChange={(checked) => onShowInvalidatedChange(checked === true)}
        />
        <Label
          htmlFor="show-invalidated-points"
          variant="option"
          size="sm"
          title="Curation marked these points invalid. They are excluded from the plot, the table and every calculation unless this is on."
        >
          Show invalidated points
        </Label>
      </div>

      <span className="flex-1" />

      <ToggleGroup
        type="single"
        value={xMode}
        onValueChange={(value) => value && onXModeChange(value as RunTimeAxisMode)}
        variant="segmented"
        aria-label="X axis"
      >
        <ToggleGroupItem value="relative">Elapsed h</ToggleGroupItem>
        <ToggleGroupItem
          value="clock"
          disabled={!clockAvailable}
          title={clockAvailable ? undefined : 'This run has no absolute origin to convert against.'}
        >
          Clock time
        </ToggleGroupItem>
      </ToggleGroup>

      <ToggleGroup
        type="single"
        value={layoutMode}
        onValueChange={(value) => value && onLayoutModeChange(value as RunPlotLayoutMode)}
        variant="segmented"
        aria-label="Layout"
      >
        <ToggleGroupItem value="panels">
          <IconLayoutGrid aria-hidden="true" className="size-3.5" />
          Panels
        </ToggleGroupItem>
        <ToggleGroupItem value="overlay">
          <IconChartLine aria-hidden="true" className="size-3.5" />
          Overlay
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
