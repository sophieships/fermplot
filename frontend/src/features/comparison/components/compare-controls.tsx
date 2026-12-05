'use client';

import { IconChartLine, IconClock, IconLayoutGrid } from '@tabler/icons-react';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import type {
  ComparisonViewMode,
  UnitReconciliation,
} from '@/features/comparison/hooks/use-comparison-params';
import {
  COMPARE_ALIGNMENTS,
  type CompareAlignment,
  compareAlignmentOption,
} from '@/features/comparison/lib/compare-alignment';
import { type MetricPresetId, offeredPresets } from '@/features/runs/lib/metric-presets';

interface CompareControlsProps {
  showInvalidated: boolean;
  onShowInvalidatedChange: (value: boolean) => void;
  preset: MetricPresetId;
  onPresetChange: (preset: MetricPresetId) => void;
  alignment: CompareAlignment;
  onAlignmentChange: (alignment: CompareAlignment) => void;
  units: UnitReconciliation;
  onUnitsChange: (units: UnitReconciliation) => void;
  viewMode: ComparisonViewMode;
  onViewModeChange: (mode: ComparisonViewMode) => void;
}

export function CompareControls({
  showInvalidated,
  onShowInvalidatedChange,
  preset,
  onPresetChange,
  alignment,
  onAlignmentChange,
  units,
  onUnitsChange,
  viewMode,
  onViewModeChange,
}: CompareControlsProps) {
  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-2.5 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-0.5"
      data-testid="compare-controls"
    >
      <ToggleGroup
        type="single"
        value={preset}
        // Radix reports "" when the pressed item is toggled off; Custom is derived from the chips
        // and cannot be chosen.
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

      <Select
        value={alignment}
        onValueChange={(value) => onAlignmentChange(value as CompareAlignment)}
      >
        <SelectTrigger
          className="h-[30px] gap-1.75 px-2 text-xs font-medium data-[size=default]:h-[30px]"
          aria-label="Time alignment"
          data-testid="alignment-select"
        >
          <IconClock aria-hidden="true" className="size-3.5 text-muted-foreground" />
          <SelectValue>{compareAlignmentOption(alignment).label}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          {COMPARE_ALIGNMENTS.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      <span className="flex items-center gap-1.5">
        <span className="text-xs text-muted-foreground">Mixed units</span>
        <ToggleGroup
          type="single"
          value={units}
          onValueChange={(value) => value && onUnitsChange(value as UnitReconciliation)}
          variant="segmented"
          aria-label="Mixed units"
        >
          <ToggleGroupItem value="strict">Exclude</ToggleGroupItem>
          <ToggleGroupItem value="warn">Split panels</ToggleGroupItem>
        </ToggleGroup>
      </span>

      <label className="inline-flex shrink-0 items-center gap-1.5 text-xs">
        <input
          type="checkbox"
          checked={showInvalidated}
          onChange={(event) => onShowInvalidatedChange(event.target.checked)}
          className="accent-primary"
        />
        Include invalidated data
      </label>
      <span className="flex-1" />

      <ToggleGroup
        type="single"
        value={viewMode}
        onValueChange={(value) => value && onViewModeChange(value as ComparisonViewMode)}
        variant="segmented"
        aria-label="Layout"
      >
        <ToggleGroupItem value="grid">
          <IconLayoutGrid aria-hidden="true" className="size-3.5" />
          Grid
        </ToggleGroupItem>
        <ToggleGroupItem value="overlay">
          <IconChartLine aria-hidden="true" className="size-3.5" />
          Overlay
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
