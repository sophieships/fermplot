'use client';

import { IconChartLine, IconChevronRight, IconPlus } from '@tabler/icons-react';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';
import { COHORT_GRID_CLASS } from '@/features/comparison/components/cohort-panel-grid';
import { openedAgo, type RecentCohort } from '@/features/comparison/lib/recent-cohorts';
import { MetricPanelSkeleton } from '@/features/runs/components/metric-panel-skeleton';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';

/**
 * The panels the skeleton reserves before anything says how many there will be.
 *
 * Four is the design's Growth preset. On a corpus where Growth resolves to three, a fixed
 * four meant one block vanished the instant the real grid arrived — a skeleton that lies
 * about the shape it is holding is worse than one that is a beat late, so the caller
 * passes the resolved count as soon as the metric catalog knows it.
 */
const DEFAULT_SKELETON_PANELS = 4;

/**
 * Placeholder keys.
 *
 * Index-derived, which is the one key React asks callers not to use — permissible only
 * because these are identical placeholders in a list that never reorders and only ever
 * changes length at its end.
 */
function skeletonPanelKeys(count: number): string[] {
  return Array.from({ length: Math.max(1, count) }, (_, index) => `panel-${index}`);
}

/**
 * The cohort's shape, before its data.
 *
 * The skeleton *is* the real grid — same class, same panel component, same heights — so
 * the columns the cohort lands in are the columns it is loading in, and nothing on the
 * page moves when the response arrives. Static, never a pulse: four pulsing rectangles is
 * a page that looks broken, and this is the state a slow cohort is looked at for longest.
 */
export function CompareSkeleton({ panelCount }: { panelCount?: number } = {}) {
  return (
    <div aria-hidden="true" className="space-y-3" data-testid="compare-skeleton">
      <div className="flex flex-wrap items-center gap-1.5">
        {/* Six chip-shaped blocks of the widths a cohort's run names come out at. Keyed by
            width, which is the only thing that distinguishes one placeholder from another. */}
        {[168, 172, 164, 176, 158, 170].map((width) => (
          <span key={width} className="block h-[26px] rounded-sm bg-muted" style={{ width }} />
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {[132, 118, 86, 104].map((width) => (
          <span key={width} className="block h-[26px] rounded-sm bg-muted" style={{ width }} />
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2.5">
        <span className="block h-[30px] w-[322px] rounded-md bg-muted" />
        <span className="block h-[30px] w-[168px] rounded-md bg-muted" />
        <span className="block h-[30px] w-[128px] rounded-md bg-muted" />
        <span className="flex-1" />
        <span className="block h-[30px] w-[148px] rounded-md bg-muted" />
      </div>
      <div className="@container">
        <div className={COHORT_GRID_CLASS}>
          {skeletonPanelKeys(panelCount ?? DEFAULT_SKELETON_PANELS).map((key) => (
            <MetricPanelSkeleton key={key} />
          ))}
        </div>
      </div>
    </div>
  );
}

interface CompareEmptyStateProps {
  onAddRuns: () => void;
  recent: readonly RecentCohort[];
  onRestore: (cohort: RecentCohort) => void;
  slotColor: (slot: number) => string;
}

/**
 * Nothing picked yet: one sentence, one action, and the way back to last week's work.
 *
 * One treatment, not two — the screen this replaced offered "Open Data Library" and
 * "Upload data" beside a greyed chart, which is a menu the reader has to decide before
 * they have seen anything. Recent cohorts are not a second action: they are the same
 * action, already answered.
 */
export function CompareEmptyState({
  onAddRuns,
  recent,
  onRestore,
  slotColor,
}: CompareEmptyStateProps) {
  return (
    <div className="space-y-4" data-testid="compare-empty-state">
      <EmptyState
        className="rounded-lg border border-dashed bg-card"
        icon={IconChartLine}
        title={`Pick 2–${MAX_COMPARISON_RUNS} runs to compare`}
        description="Every run keeps one colour across its chip, every panel and the summary table, so a cohort reads the same everywhere."
        action={
          <Button onClick={onAddRuns}>
            <IconPlus aria-hidden="true" />
            Add runs
          </Button>
        }
      />
      {recent.length > 0 && (
        <section className="rounded-lg border bg-card" aria-label="Recent cohorts">
          <header className="flex h-10 items-center gap-2 border-b px-3">
            <h2 className="text-sm font-medium">Recent cohorts</h2>
            <span className="text-xs text-muted-foreground">
              · reopening one restores its runs, metrics and alignment
            </span>
          </header>
          <div className="flex flex-col">
            {recent.map((cohort) => (
              <button
                key={cohort.runIds.join(',')}
                type="button"
                onClick={() => onRestore(cohort)}
                className="flex h-[38px] items-center gap-2.5 border-t px-3 text-left text-sm transition-colors first:border-t-0 hover:bg-accent"
                data-testid="recent-cohort"
              >
                <span className="flex shrink-0 items-center gap-[3px]">
                  {cohort.runIds.slice(0, 6).map((runId, slot) => (
                    <span
                      key={runId}
                      aria-hidden="true"
                      className="size-2 rounded-[2px]"
                      style={{ backgroundColor: slotColor(slot) }}
                    />
                  ))}
                </span>
                <span className="truncate">{cohort.label}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  <span className="font-mono tabular-nums">{cohort.runIds.length}</span> runs
                </span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                  {openedAgo(cohort.openedAt)}
                </span>
                <IconChevronRight aria-hidden="true" className="size-4 text-muted-foreground" />
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
