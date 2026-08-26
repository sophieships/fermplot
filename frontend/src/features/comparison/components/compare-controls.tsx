'use client';

import { IconChartLine, IconClock, IconInfoCircle, IconLayoutGrid } from '@tabler/icons-react';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type {
  ComparisonViewMode,
  UnitReconciliation,
} from '@/features/comparison/hooks/use-comparison-params';
import {
  COMPARE_ALIGNMENTS,
  type CompareAlignment,
  compareAlignmentOption,
} from '@/features/comparison/lib/compare-alignment';
import { METRIC_PRESETS, type MetricPresetId } from '@/features/runs/lib/metric-presets';

/**
 * Segmented control geometry, from the design: 30 outer, 24 inner, 2 padding, r 6 / 4.
 *
 * The same two class lists `data-tab-controls.tsx` uses, restated rather than imported so
 * one surface cannot silently restyle the other's controls.
 */
const SEGMENTED_CLASS = 'h-[30px] gap-0.5 rounded-md border bg-card p-0.5';
const SEGMENTED_ITEM_CLASS = [
  'h-6 min-w-0 flex-none rounded-[4px] px-2 text-xs font-medium',
  'first:rounded-l-[4px] last:rounded-r-[4px]',
  'text-muted-foreground hover:text-foreground',
  'data-[state=on]:bg-accent data-[state=on]:text-accent-foreground',
].join(' ');

interface CompareControlsProps {
  preset: MetricPresetId;
  onPresetChange: (preset: MetricPresetId) => void;
  alignment: CompareAlignment;
  onAlignmentChange: (alignment: CompareAlignment) => void;
  units: UnitReconciliation;
  onUnitsChange: (units: UnitReconciliation) => void;
  viewMode: ComparisonViewMode;
  onViewModeChange: (mode: ComparisonViewMode) => void;
}

/**
 * What the cohort is showing, and how it is read.
 *
 * Preset on the left because it is the question ("which metrics"); alignment, units and
 * layout on the right because they are the framing ("read against what"). Alignment is a
 * Select and not a segmented control: its three options are sentences, not labels, and the
 * choice is the one on this screen a reader most needs told rather than guessed.
 */
export function CompareControls({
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
    // At 375 the row scrolls in its own container rather than wrapping — the same
    // treatment the metric chip row gets, and for the same reason: four wrapped controls
    // push the first panel off the screen on the width where it is hardest to see.
    <div
      className="flex min-w-0 flex-wrap items-center gap-2.5 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-0.5"
      data-testid="compare-controls"
    >
      <ToggleGroup
        type="single"
        value={preset}
        // Radix reports "" when the pressed item is toggled off; a preset is always on.
        // Custom is dropped here as well as disabled below: it is a reading of the chips,
        // and "select Custom" has no meaning that could be honoured.
        onValueChange={(value) =>
          value && value !== 'custom' && onPresetChange(value as MetricPresetId)
        }
        className={SEGMENTED_CLASS}
        aria-label="Metric preset"
      >
        {METRIC_PRESETS.map((entry) => {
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

      <Select
        value={alignment}
        onValueChange={(value) => onAlignmentChange(value as CompareAlignment)}
      >
        <SelectTrigger
          className="h-[30px] gap-[7px] px-2 text-xs font-medium data-[size=default]:h-[30px]"
          aria-label="Time alignment"
          data-testid="alignment-select"
        >
          <IconClock aria-hidden="true" className="size-3.5 text-muted-foreground" />
          {/* Explicit, because Radix renders the selected *item's* children into the
              trigger — and each item carries its one-line explanation, which belongs in
              the list and not in a 30px control. */}
          <SelectValue>{compareAlignmentOption(alignment).label}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          {COMPARE_ALIGNMENTS.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              <span className="flex flex-col gap-px">
                <span>{option.label}</span>
                <span className="text-xs text-muted-foreground">{option.description}</span>
              </span>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      <span className="flex items-center gap-1.5">
        <span className="text-xs text-muted-foreground">Units</span>
        <ToggleGroup
          type="single"
          value={units}
          onValueChange={(value) => value && onUnitsChange(value as UnitReconciliation)}
          className={SEGMENTED_CLASS}
          aria-label="Unit reconciliation"
        >
          <ToggleGroupItem value="strict" className={SEGMENTED_ITEM_CLASS}>
            Strict
          </ToggleGroupItem>
          <ToggleGroupItem value="warn" className={SEGMENTED_ITEM_CLASS}>
            Warn
          </ToggleGroupItem>
        </ToggleGroup>
        <Tooltip>
          <TooltipTrigger
            type="button"
            aria-label="What unit reconciliation does"
            className="inline-flex size-5 items-center justify-center rounded-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          >
            <IconInfoCircle aria-hidden="true" className="size-3.5" />
          </TooltipTrigger>
          <TooltipContent className="max-w-[300px] text-pretty">
            <b className="font-medium">Strict</b> plots only runs whose stored unit matches the
            panel; excluded runs are named in that panel’s footnote and in the summary table.{' '}
            <b className="font-medium">Warn</b> plots every run as stored and marks the ones that
            disagree. Stored values are never converted or rewritten.
          </TooltipContent>
        </Tooltip>
      </span>

      <span className="flex-1" />

      <ToggleGroup
        type="single"
        value={viewMode}
        onValueChange={(value) => value && onViewModeChange(value as ComparisonViewMode)}
        className={SEGMENTED_CLASS}
        aria-label="Layout"
      >
        <ToggleGroupItem value="grid" className={SEGMENTED_ITEM_CLASS}>
          <IconLayoutGrid aria-hidden="true" className="size-3.5" />
          Grid
        </ToggleGroupItem>
        <ToggleGroupItem value="overlay" className={SEGMENTED_ITEM_CLASS}>
          <IconChartLine aria-hidden="true" className="size-3.5" />
          Overlay
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
