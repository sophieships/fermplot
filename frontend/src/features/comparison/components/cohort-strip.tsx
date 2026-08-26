'use client';

import { IconAlertTriangle, IconPlus, IconX } from '@tabler/icons-react';
import { runSlotIsDashed } from '@/features/comparison/lib/run-color-slots';

/** One run in the cohort, as the strip and the sheets show it. */
export interface CohortRun {
  id: string;
  name: string;
  slot: number;
  /** Set when this run's series failed to load: its chip goes dashed with an error glyph. */
  failed?: boolean;
}

interface CohortStripProps {
  runs: readonly CohortRun[];
  cap: number;
  slotColor: (slot: number) => string;
  onRemove: (runId: string) => void;
  /** Opens the Add-runs sheet. Rendered as the strip's own dashed control. */
  onAddRuns: () => void;
}

/**
 * The cohort, and the legend, and the way to change it — one 26px row (#569).
 *
 * What it replaces is a fixed 360px run rail beside the charts. At 1440 that rail costs
 * the grid a whole panel column and at 1024 it costs the grid entirely, for a control used
 * in bursts — build the cohort, then read the charts for minutes — but priced
 * continuously. Inverting it works because the run list has to be on screen anyway: colour
 * means the run here, so *something* has to say which run is which, and a legend that is
 * also the cohort is one object instead of two.
 *
 * The cap is stated in the strip rather than enforced by a disabled control, because "6 of
 * 12" answers the question before the reader asks it.
 */
export function CohortStrip({ runs, cap, slotColor, onRemove, onAddRuns }: CohortStripProps) {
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
      <AddRunsButton onClick={onAddRuns} />
      <span className="text-xs whitespace-nowrap text-muted-foreground">
        <span className="font-mono tabular-nums">{runs.length}</span> of{' '}
        <span className="font-mono tabular-nums">{cap}</span> {runs.length === 1 ? 'run' : 'runs'} ·
        colour is the run
      </span>
    </div>
  );
}

/** The dashed "add" affordance, shared by the strip and the 375 cohort sheet. */
export function AddRunsButton({ onClick, className }: { onClick: () => void; className?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      // Dashed, per the design's rule that a dashed border means "add".
      className={`inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border border-dashed border-border bg-transparent px-2 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none ${className ?? ''}`}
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
          // A dashed run reuses a colour, so its swatch has to show the dash too: a solid
          // 12×3 block would be the same swatch as the run three slots earlier.
          background: dashed
            ? `repeating-linear-gradient(90deg, ${color} 0 4px, transparent 4px 7px)`
            : color,
        }}
      />
      <span className="max-w-56 truncate">{run.name}</span>
      {/* Stated, not implied: a dash is not readable off a 12×3 swatch at a glance. */}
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
