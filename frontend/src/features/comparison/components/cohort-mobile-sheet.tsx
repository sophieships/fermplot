'use client';

import { IconPlus, IconX } from '@tabler/icons-react';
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
import type { CohortRun } from './cohort-strip';

interface CohortMobileSheetProps {
  runs: readonly CohortRun[];
  cap: number;
  slotColor: (slot: number) => string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRemove: (runId: string) => void;
  onAddRuns: () => void;
}

/**
 * At 375, the cohort strip is a Sheet — but its colours stay on screen.
 *
 * Six chips is two wrapped rows on a phone, which is a third of the viewport spent on a
 * legend before a single panel is visible. Collapsing it costs nothing *only* if the
 * trigger still carries the slot colours: colour means the run here, so a trigger reading
 * "Cohort" alone would take the legend away and leave the panels unreadable.
 *
 * Add stays in the row beside it rather than inside the sheet: it is the primary action of
 * the screen at every width, and burying it one tap deeper on the width where the cohort
 * is hardest to see is the wrong way round.
 */
export function CohortMobileSheet({
  runs,
  cap,
  slotColor,
  open,
  onOpenChange,
  onRemove,
  onAddRuns,
}: CohortMobileSheetProps) {
  return (
    <div className="flex items-center gap-2">
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetTrigger asChild>
          <button
            type="button"
            className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-md border bg-card px-2.5 text-sm font-medium transition-colors hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            data-testid="cohort-sheet-trigger"
          >
            <span className="flex shrink-0 items-center gap-[3px]">
              {runs.slice(0, 8).map((run) => (
                <span
                  key={run.id}
                  aria-hidden="true"
                  className="size-2 rounded-[2px]"
                  style={{ backgroundColor: slotColor(run.slot) }}
                />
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
          className="gap-0 data-[side=right]:w-full data-[side=right]:max-w-[343px] data-[side=right]:sm:max-w-[343px]"
          data-testid="cohort-sheet"
        >
          <SheetHeader>
            <SheetTitle>Cohort</SheetTitle>
            <SheetDescription>Colour is the run, on every panel and in the table.</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4">
            {runs.map((run) => (
              <div
                key={run.id}
                className="flex min-h-[50px] items-center gap-2.5 border-b border-border/70 py-1.5"
              >
                <span
                  aria-hidden="true"
                  className="h-[3px] w-3 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: slotColor(run.slot) }}
                />
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{run.name}</span>
                <button
                  type="button"
                  onClick={() => onRemove(run.id)}
                  aria-label={`Remove ${run.name} from the cohort`}
                  className="inline-flex size-[18px] shrink-0 items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                >
                  <IconX aria-hidden="true" className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
          <SheetFooter className="flex-row items-center border-t">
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
