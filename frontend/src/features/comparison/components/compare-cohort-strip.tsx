import { useState } from 'react';
import { comparisonRunLimit } from '@/lib/validation/runs.schema';
import type { ComparisonParamsApi } from '../hooks/use-comparison-params';
import type { RunHighlight } from '../hooks/use-run-highlight';
import type { CohortTreatment } from '../lib/compare-treatments';
import { CohortMobileSheet } from './cohort-mobile-sheet';
import { type CohortRun, CohortStrip } from './cohort-strip';
import { TreatmentStrip } from './treatment-strip';

interface CompareCohortStripProps {
  cohort: readonly CohortRun[];
  treatments: readonly CohortTreatment[];
  params: ComparisonParamsApi;
  slotColor: (slot: number) => string;
  highlight: RunHighlight;
  onAddRuns: () => void;
}

export function CompareCohortStrip({
  cohort,
  treatments,
  params,
  slotColor,
  highlight,
  onAddRuns,
}: CompareCohortStripProps) {
  const [open, setOpen] = useState(false);
  if (treatments.length > 0) {
    return (
      <TreatmentStrip
        treatments={treatments}
        spread={params.spread}
        runCount={cohort.length}
        viewMode={params.viewMode}
        slotColor={slotColor}
        highlight={highlight}
        onRemove={(ids) => params.setRuns(params.selectedRunIds.filter((id) => !ids.includes(id)))}
        onAddRuns={onAddRuns}
      />
    );
  }
  const cap = comparisonRunLimit(params.group);
  return (
    <>
      <div className="max-sm:hidden">
        <CohortStrip
          runs={cohort}
          cap={cap}
          viewMode={params.viewMode}
          slotColor={slotColor}
          highlightRunId={highlight.runId}
          pinnedRunId={highlight.pinnedRunId}
          onHover={highlight.hover}
          onFocus={highlight.focus}
          onTogglePin={highlight.togglePin}
          onRemove={params.removeRun}
          onAddRuns={onAddRuns}
        />
      </div>
      <div className="sm:hidden">
        <CohortMobileSheet
          runs={cohort}
          cap={cap}
          slotColor={slotColor}
          open={open}
          onOpenChange={setOpen}
          pinnedRunId={highlight.pinnedRunId}
          onTogglePin={highlight.togglePin}
          onRemove={params.removeRun}
          onAddRuns={() => {
            setOpen(false);
            onAddRuns();
          }}
        />
      </div>
    </>
  );
}
