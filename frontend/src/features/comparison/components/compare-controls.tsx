import { IconChartLine, IconClock, IconLayoutGrid } from '@tabler/icons-react';
import { useId } from 'react';
import { MetricPresetControl } from '@/components/charts/metric-preset-control';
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
  type CompareAlignment,
  compareAlignmentChoices,
  compareAlignmentOption,
  eventAlignmentId,
  occurrenceChoices,
  parseCompareAlignment,
  parseEventOccurrence,
} from '@/features/comparison/lib/compare-alignment';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import type { MetricPresetId } from '@/lib/metric-presets';
import { humanizeCode } from '@/lib/status';
import {
  type ComparisonGroup,
  MAX_COMPARISON_RUNS,
  RUN_COMPARISON_LIMIT_MESSAGE,
} from '@/lib/validation/runs.schema';
import type { EventOccurrence } from '@/lib/validation/series.schema';
import {
  parseTreatmentSpread,
  type TreatmentSpread,
  treatmentSpreadOptions,
} from '../lib/treatment-statistics';

interface CompareControlsProps {
  showInvalidated: boolean;
  onShowInvalidatedChange: (value: boolean) => void;
  preset: MetricPresetId;
  availableCodes: readonly string[];
  onPresetChange: (preset: MetricPresetId) => void;
  alignment: CompareAlignment;
  appliedKind: string | null;
  occurrence?: EventOccurrence;
  events: RunComparisonResponse['events'];
  onAlignmentChange: (alignment: CompareAlignment, occurrence?: EventOccurrence) => void;
  units: UnitReconciliation;
  onUnitsChange: (units: UnitReconciliation) => void;
  viewMode: ComparisonViewMode;
  onViewModeChange: (mode: ComparisonViewMode) => void;
  group: ComparisonGroup;
  runCount: number;
  onGroupChange: (group: ComparisonGroup) => void;
  spread: TreatmentSpread;
  onSpreadChange: (spread: TreatmentSpread) => void;
  showMembers: boolean;
  onShowMembersChange: (visible: boolean) => void;
}

export function CompareControls({
  showInvalidated,
  onShowInvalidatedChange,
  preset,
  availableCodes,
  onPresetChange,
  alignment,
  appliedKind,
  occurrence,
  events,
  onAlignmentChange,
  units,
  onUnitsChange,
  viewMode,
  onViewModeChange,
  group,
  runCount,
  onGroupChange,
  spread,
  onSpreadChange,
  showMembers,
  onShowMembersChange,
}: CompareControlsProps) {
  const groupReasonId = useId();
  const limitReasonId = useId();
  const perRunDisabled = runCount > MAX_COMPARISON_RUNS;
  const groupReason =
    alignment === 'clock' ? 'By treatment requires elapsed time or event alignment.' : null;
  const activeKind =
    alignment === 'auto' ? appliedKind : compareAlignmentOption(alignment).eventAnchor;
  const { data: kinds = [] } = useRunFactCatalog('eventKinds', Object.keys(events).length > 0);
  const currentLabel = kinds.find(({ code }) => code === activeKind)?.label;
  const occurrences = occurrenceChoices(activeKind, events);
  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-2.5 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-0.5"
      data-testid="compare-controls"
    >
      <MetricPresetControl
        preset={preset}
        availableCodes={availableCodes}
        onPresetChange={onPresetChange}
      />

      <Select
        value={alignment}
        onValueChange={(value) => onAlignmentChange(parseCompareAlignment(value))}
      >
        <SelectTrigger
          size="compact"
          aria-label="Time alignment"
          aria-describedby={perRunDisabled ? limitReasonId : undefined}
          data-testid="alignment-select"
        >
          <IconClock aria-hidden="true" className="size-3.5 text-muted-foreground" />
          <SelectValue>{compareAlignmentOption(alignment, currentLabel).label}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          {compareAlignmentChoices(alignment, events, kinds).map((option) => (
            <SelectItem
              key={option.id}
              value={option.id}
              disabled={option.id === 'clock' && perRunDisabled}
            >
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      {activeKind !== null && occurrences.length > 0 && (
        <Select
          value={String(occurrence ?? 'first')}
          onValueChange={(value) =>
            onAlignmentChange(eventAlignmentId(activeKind), parseEventOccurrence(value))
          }
        >
          <SelectTrigger size="compact" aria-label="Event occurrence">
            <SelectValue placeholder="Occurrence" />
          </SelectTrigger>
          <SelectContent>
            {occurrences.map((option) => (
              <SelectItem key={option} value={String(option)}>
                {typeof option === 'number' ? `Occurrence ${option}` : humanizeCode(option)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}

      <span className="flex shrink-0 items-center gap-1.5 max-sm:order-first max-sm:max-w-72 max-sm:flex-wrap">
        <span className="text-xs text-muted-foreground">Lines</span>
        <ToggleGroup
          type="single"
          value={group}
          onValueChange={(value) => value && onGroupChange(value as ComparisonGroup)}
          variant="segmented"
          aria-label="Lines"
          aria-describedby={groupReason ? groupReasonId : undefined}
        >
          <ToggleGroupItem
            value="run"
            disabled={perRunDisabled}
            aria-describedby={perRunDisabled ? limitReasonId : undefined}
          >
            Per run
          </ToggleGroupItem>
          <ToggleGroupItem value="treatment" disabled={groupReason !== null}>
            By treatment
          </ToggleGroupItem>
        </ToggleGroup>
        {groupReason && (
          <span id={groupReasonId} className="text-xs text-muted-foreground max-sm:basis-full">
            {groupReason}
          </span>
        )}
        {perRunDisabled && (
          <span id={limitReasonId} className="text-xs text-muted-foreground max-sm:basis-full">
            {RUN_COMPARISON_LIMIT_MESSAGE}
          </span>
        )}
      </span>

      {group === 'treatment' && (
        <span className="flex shrink-0 items-center gap-1.5">
          <span className="text-xs text-muted-foreground">Spread</span>
          <ToggleGroup
            type="single"
            value={spread}
            onValueChange={(value) => value && onSpreadChange(parseTreatmentSpread(value))}
            variant="segmented"
            aria-label="Spread"
          >
            {treatmentSpreadOptions.map(([value, label]) => (
              <ToggleGroupItem key={value} value={value}>
                {label}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
          <label className="ml-1 inline-flex items-center gap-1.5 text-xs">
            <input
              type="checkbox"
              checked={showMembers}
              onChange={(event) => onShowMembersChange(event.target.checked)}
              className="accent-primary"
            />
            Individual runs
          </label>
        </span>
      )}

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
