'use client';

import { IconPlus, IconX } from '@tabler/icons-react';
import { useId } from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { SeriesSwatch } from '@/components/charts/series-swatch';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet';
import { cohortConditionGroups } from '@/lib/run-styles';
import type { CohortRun } from './cohort-strip';

interface CohortMobileSheetProps {
  runs: readonly CohortRun[];
  cap: number;
  slotColor: (slot: number) => string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pinnedRunId: string | null;
  onTogglePin: (runId: string) => void;
  onRemove: (runId: string) => void;
  onAddRuns: () => void;
}

export function CohortMobileSheet({
  runs,
  cap,
  slotColor,
  open,
  onOpenChange,
  pinnedRunId,
  onTogglePin,
  onRemove,
  onAddRuns,
}: CohortMobileSheetProps) {
  const anchorDescriptionPrefix = useId();
  return (
    <div className="flex items-center gap-2">
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetTrigger asChild>
          <button
            type="button"
            className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-md border bg-card px-2.5 text-sm font-medium transition-colors hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            data-testid="cohort-sheet-trigger"
          >
            <span className="flex shrink-0 items-center gap-0.75">
              {[...new Map(runs.map((run) => [run.slot, run])).values()].slice(0, 8).map((run) => (
                <SeriesSwatch key={run.id} shape="square" color={slotColor(run.slot)} />
              ))}
            </span>
            Cohort
            <span className="ml-auto shrink-0 text-xs text-muted-foreground">
              <span className="font-mono tabular-nums">{runs.length}</span> of{' '}
              <span className="font-mono tabular-nums">{cap}</span>
            </span>
          </button>
        </SheetTrigger>
        <SheetContent
          variant="flush"
          className="data-[side=right]:w-full data-[side=right]:max-w-[343px] data-[side=right]:sm:max-w-[343px]"
          data-testid="cohort-sheet"
        >
          <SheetHeader>
            <SheetTitle>Cohort</SheetTitle>
            <SheetDescription className="sr-only">The runs in this comparison.</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4">
            {cohortConditionGroups(runs).flatMap((group) => [
              ...(group.condition === null
                ? []
                : [
                    <h3
                      key={`condition-${group.condition}`}
                      className="pt-3 pb-1 text-xs font-medium text-muted-foreground"
                    >
                      {group.condition}
                    </h3>,
                  ]),
              ...group.runs.map((run) => (
                <div
                  key={run.id}
                  className="flex min-h-[50px] items-center gap-2.5 border-b border-border/70 py-1.5"
                >
                  <button
                    type="button"
                    aria-pressed={pinnedRunId === run.id}
                    aria-label={`Highlight ${run.name} in every chart`}
                    aria-describedby={
                      run.noAnchor ? `${anchorDescriptionPrefix}-${run.id}` : undefined
                    }
                    onClick={() => onTogglePin(run.id)}
                    className={`flex min-h-[38px] min-w-0 flex-1 items-center gap-2.5 rounded-sm px-1 text-left text-sm font-medium focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none ${
                      pinnedRunId === run.id ? 'bg-accent' : ''
                    }`}
                  >
                    <LineSample color={slotColor(run.slot)} dash={run.dash} />
                    <span className="truncate">{run.name}</span>
                    {run.noAnchor && (
                      <span
                        id={`${anchorDescriptionPrefix}-${run.id}`}
                        className="shrink-0 text-xs text-muted-foreground"
                      >
                        No anchor
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => onRemove(run.id)}
                    aria-label={`Remove ${run.name} from the cohort`}
                    // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
                    className="inline-flex size-[18px] shrink-0 items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                  >
                    <IconX aria-hidden="true" className="size-3.5" />
                  </button>
                </div>
              )),
            ])}
          </div>
          <SheetFooter bordered className="flex-row items-center">
            <span className="mr-auto text-xs text-muted-foreground">
              <span className="font-mono tabular-nums">{runs.length}</span> of{' '}
              <span className="font-mono tabular-nums">{cap}</span>
            </span>
            <Button size="sm" onClick={onAddRuns}>
              <IconPlus aria-hidden="true" />
              Add runs
            </Button>
          </SheetFooter>
        </SheetContent>
      </Sheet>
      <Button size="sm" className="shrink-0" onClick={onAddRuns}>
        <IconPlus aria-hidden="true" />
        Add
      </Button>
    </div>
  );
}
