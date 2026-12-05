'use client';

import { IconAlertTriangle, IconPlus, IconX } from '@tabler/icons-react';
import { useId } from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { pluralize } from '@/lib/count-label';
import type { ComparisonViewMode } from '../hooks/use-comparison-params';
import { overlayRunLineWidth } from '../lib/run-color-slots';

export interface CohortRun {
  id: string;
  name: string;
  slot: number;
  dash: number;
  condition: string | null;
  failed?: boolean;
  noAnchor?: boolean;
}

/** The runs under their condition in palette order; one unnamed group when none has one. */
export function cohortConditionGroups(
  runs: readonly CohortRun[]
): { condition: string | null; runs: CohortRun[] }[] {
  const ordered = runs.some((run) => run.condition !== null)
    ? [...runs].sort((left, right) => left.slot - right.slot || left.dash - right.dash)
    : runs;
  const groups = new Map<string | null, CohortRun[]>();
  for (const run of ordered) groups.set(run.condition, [...(groups.get(run.condition) ?? []), run]);
  return [...groups].map(([condition, members]) => ({ condition, runs: members }));
}

interface CohortStripProps {
  runs: readonly CohortRun[];
  cap: number;
  viewMode: ComparisonViewMode;
  slotColor: (slot: number) => string;
  /** The run the charts single out: the hovered or focused chip, else the pinned one. */
  highlightRunId: string | null;
  pinnedRunId: string | null;
  onHover: (runId: string | null) => void;
  onFocus: (runId: string | null) => void;
  onTogglePin: (runId: string) => void;
  onRemove: (runId: string) => void;
  onAddRuns: () => void;
}

export function CohortStrip({
  runs,
  cap,
  viewMode,
  slotColor,
  highlightRunId,
  pinnedRunId,
  onHover,
  onFocus,
  onTogglePin,
  onRemove,
  onAddRuns,
}: CohortStripProps) {
  const countId = useId();
  const full = runs.length >= cap;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5" data-testid="cohort-strip">
      {cohortConditionGroups(runs).map((group) => {
        const chips = group.runs.map((run) => (
          <CohortChip
            key={run.id}
            run={run}
            color={slotColor(run.slot)}
            viewMode={viewMode}
            highlighted={highlightRunId === run.id}
            faded={highlightRunId !== null && highlightRunId !== run.id}
            pinned={pinnedRunId === run.id}
            onHover={(on) => onHover(on ? run.id : null)}
            onFocus={(on) => onFocus(on ? run.id : null)}
            onTogglePin={() => onTogglePin(run.id)}
            onRemove={() => onRemove(run.id)}
          />
        ));
        return group.condition === null ? (
          chips
        ) : (
          <div
            key={group.condition}
            role="group"
            aria-label={group.condition}
            className="flex min-w-0 flex-wrap items-center gap-1.5 pr-2"
            data-testid="cohort-condition"
          >
            <span aria-hidden="true" className="text-xs whitespace-nowrap text-muted-foreground">
              {group.condition}
            </span>
            {chips}
          </div>
        );
      })}
      <AddRunsButton onClick={onAddRuns} disabled={full} describedBy={full ? countId : undefined} />
      <span id={countId} className="text-xs whitespace-nowrap text-muted-foreground">
        {full ? (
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
  viewMode,
  highlighted,
  faded,
  pinned,
  onHover,
  onFocus,
  onTogglePin,
  onRemove,
}: {
  run: CohortRun;
  color: string;
  viewMode: ComparisonViewMode;
  highlighted: boolean;
  faded: boolean;
  pinned: boolean;
  onHover: (on: boolean) => void;
  onFocus: (on: boolean) => void;
  onTogglePin: () => void;
  onRemove: () => void;
}) {
  const anchorDescriptionId = useId();
  return (
    <span
      className={`inline-flex h-[26px] shrink-0 items-center gap-1 rounded-sm border bg-card pr-1 text-xs font-medium whitespace-nowrap transition-opacity ${
        run.failed ? 'border-dashed text-muted-foreground' : ''
      } ${highlighted ? 'border-foreground/60' : ''} ${faded ? 'opacity-50' : ''}`}
      data-testid="cohort-chip"
      data-run-id={run.id}
      data-failed={run.failed ? 'true' : undefined}
      data-highlighted={highlighted ? 'true' : undefined}
    >
      <button
        type="button"
        aria-pressed={pinned}
        aria-label={`Highlight ${run.name} in every chart`}
        aria-describedby={run.noAnchor ? anchorDescriptionId : undefined}
        onClick={(event) => {
          // A pointer click hands the highlight to the pin, so clicking again to unpin is not
          // overridden by the focus the click left behind. Enter and Space report a detail of 0.
          if (event.detail > 0) onFocus(false);
          onTogglePin();
        }}
        onMouseEnter={() => onHover(true)}
        onMouseLeave={() => onHover(false)}
        onFocus={() => onFocus(true)}
        onBlur={() => onFocus(false)}
        className="inline-flex h-full min-w-0 items-center gap-1.75 rounded-l-sm pl-2 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      >
        {viewMode === 'overlay' ? (
          <LineSample color={color} strokeWidth={overlayRunLineWidth(run.dash)} />
        ) : (
          <LineSample color={color} dash={run.dash} />
        )}
        <span className="max-w-56 truncate">{run.name}</span>
        {run.noAnchor && (
          <span id={anchorDescriptionId} className="text-muted-foreground">
            No anchor
          </span>
        )}
      </button>
      {run.failed && (
        <span className="inline-flex text-error">
          <IconAlertTriangle aria-hidden="true" className="size-3.5" />
          {/* eslint-disable-next-line no-restricted-syntax -- a per-run marker; FailedRunBanner carries the retry. */}
          <span className="sr-only">did not load</span>
        </span>
      )}
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove ${run.name} from the cohort`}
        // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
        className="inline-flex size-[18px] items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      >
        <IconX aria-hidden="true" className="size-3" />
      </button>
    </span>
  );
}
