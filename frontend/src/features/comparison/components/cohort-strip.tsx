'use client';

import { IconAlertTriangle, IconPlus, IconX } from '@tabler/icons-react';
import { useId } from 'react';
import { runSlotIsDashed } from '@/features/comparison/lib/run-color-slots';
import { pluralize } from '@/lib/count-label';

export interface CohortRun {
  id: string;
  name: string;
  slot: number;
  failed?: boolean;
}

interface CohortStripProps {
  runs: readonly CohortRun[];
  cap: number;
  slotColor: (slot: number) => string;
  onRemove: (runId: string) => void;
  onAddRuns: () => void;
}

export function CohortStrip({ runs, cap, slotColor, onRemove, onAddRuns }: CohortStripProps) {
  const countId = useId();
  const full = runs.length >= cap;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5" data-testid="cohort-strip">
      {runs.map((run) => (
        <CohortChip
          key={run.id}
          run={run}
          color={slotColor(run.slot)}
          onRemove={() => onRemove(run.id)}
        />
      ))}
      <AddRunsButton onClick={onAddRuns} disabled={full} describedBy={full ? countId : undefined} />
      <span id={countId} className="text-xs whitespace-nowrap text-muted-foreground">
        {runs.length === cap ? (
          <>
            Maximum <span className="font-mono tabular-nums">{cap}</span> runs
          </>
        ) : (
          <>
            <span className="font-mono tabular-nums">{runs.length}</span> of{' '}
            <span className="font-mono tabular-nums">{cap}</span> {pluralize(runs.length, 'run')}
          </>
        )}
      </span>
    </div>
  );
}

function AddRunsButton({
  onClick,
  disabled,
  describedBy,
}: {
  onClick: () => void;
  disabled: boolean;
  describedBy: string | undefined;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-describedby={describedBy}
      className="inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border border-dashed border-border bg-transparent px-2 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:text-muted-foreground disabled:opacity-60"
      data-testid="add-runs-button"
    >
      <IconPlus aria-hidden="true" className="size-3.5" />
      Add runs
    </button>
  );
}

function CohortChip({
  run,
  color,
  onRemove,
}: {
  run: CohortRun;
  color: string;
  onRemove: () => void;
}) {
  const dashed = runSlotIsDashed(run.slot);
  return (
    <span
      className={`inline-flex h-[26px] shrink-0 items-center gap-[7px] rounded-sm border bg-card pr-1 pl-2 text-xs font-medium whitespace-nowrap ${
        run.failed ? 'border-dashed text-muted-foreground' : ''
      }`}
      data-testid="cohort-chip"
      data-run-id={run.id}
      data-failed={run.failed ? 'true' : undefined}
    >
      <span
        aria-hidden="true"
        className="h-[3px] w-3 shrink-0 rounded-[2px]"
        style={{
          // A dashed run reuses a colour, so its swatch shows the dash too.
          background: dashed
            ? `repeating-linear-gradient(90deg, ${color} 0 4px, transparent 4px 7px)`
            : color,
        }}
      />
      <span className="max-w-56 truncate">{run.name}</span>
      {dashed && <span className="font-normal text-muted-foreground">dashed</span>}
      {run.failed && (
        <span className="inline-flex text-error">
          <IconAlertTriangle aria-hidden="true" className="size-3.5" />
          <span className="sr-only">did not load</span>
        </span>
      )}
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove ${run.name} from the cohort`}
        className="inline-flex size-[18px] items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      >
        <IconX aria-hidden="true" className="size-3" />
      </button>
    </span>
  );
}
