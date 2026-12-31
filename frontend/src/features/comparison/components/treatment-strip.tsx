import { useId } from 'react';
import { MAX_TREATMENT_RUNS } from '@/lib/validation/runs.schema';
import type { ComparisonViewMode } from '../hooks/use-comparison-params';
import type { RunHighlight } from '../hooks/use-run-highlight';
import type { CohortTreatment } from '../lib/compare-treatments';
import { type TreatmentSpread, treatmentBandLabels } from '../lib/treatment-statistics';
import { AddRunsButton, CohortChip } from './cohort-strip';

interface TreatmentStripProps {
  treatments: readonly CohortTreatment[];
  spread: TreatmentSpread;
  runCount: number;
  viewMode: ComparisonViewMode;
  slotColor: (slot: number) => string;
  highlight: RunHighlight;
  /** Both are absent on a saved comparison, whose runs cannot change. */
  onRemove?: (runIds: readonly string[]) => void;
  onAddRuns?: () => void;
}

export function TreatmentStrip({
  treatments,
  spread,
  runCount,
  viewMode,
  slotColor,
  highlight,
  onRemove,
  onAddRuns,
}: TreatmentStripProps) {
  const countId = useId();
  const full = onAddRuns !== undefined && runCount >= MAX_TREATMENT_RUNS;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5" data-testid="treatment-strip">
      <span className="mr-1 text-xs text-muted-foreground">
        {treatments.length > 0 && treatments.every((group) => group.runIds.length === 1)
          ? 'One run per treatment · Spread unavailable'
          : treatmentBandLabels[spread]}
      </span>
      {treatments.map((treatment) => (
        <CohortChip
          key={treatment.id}
          run={{ ...treatment, count: treatment.runIds.length }}
          color={slotColor(treatment.slot)}
          viewMode={viewMode}
          highlighted={highlight.runId === treatment.id}
          faded={highlight.runId !== null && highlight.runId !== treatment.id}
          pinned={highlight.pinnedRunId === treatment.id}
          onHover={(on) => highlight.hover(on ? treatment.id : null)}
          onFocus={(on) => highlight.focus(on ? treatment.id : null)}
          onTogglePin={() => highlight.togglePin(treatment.id)}
          onRemove={onRemove && (() => onRemove(treatment.runIds))}
        />
      ))}
      {onAddRuns && (
        <AddRunsButton
          onClick={onAddRuns}
          disabled={full}
          describedBy={full ? countId : undefined}
        />
      )}
      {full && (
        <span id={countId} className="text-xs text-muted-foreground">
          Maximum {MAX_TREATMENT_RUNS} runs
        </span>
      )}
    </div>
  );
}
