import { IconChartLine, IconChevronRight, IconPlus } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { useId } from 'react';
import { MetricPanelSkeleton } from '@/components/charts/metric-panel-skeleton';
import { SeriesSwatch } from '@/components/charts/series-swatch';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';
import { COHORT_GRID_CLASS } from '@/features/comparison/components/cohort-panel-grid';
import { openedAgo, type RecentCohort } from '@/features/comparison/lib/recent-cohorts';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

/** Skeleton panel count; the caller passes the resolved count so no block vanishes when the grid arrives. */
const DEFAULT_SKELETON_PANELS = 4;

// Index keys: identical placeholders in a list that never reorders.
function skeletonPanelKeys(count: number): string[] {
  return Array.from({ length: Math.max(1, count) }, (_, index) => `panel-${index}`);
}

export function CompareSkeleton({ panelCount }: { panelCount?: number } = {}) {
  return (
    <div aria-hidden="true" className="space-y-3" data-testid="compare-skeleton">
      <div className="flex flex-wrap items-center gap-1.5">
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

export function CompareEmptyState({
  onAddRuns,
  recent,
  onRestore,
  slotColor,
}: CompareEmptyStateProps) {
  const recentHeadingId = useId();
  return (
    <div className="space-y-4" data-testid="compare-empty-state">
      <EmptyState
        className="rounded-lg border border-dashed bg-card"
        icon={IconChartLine}
        title={`Pick 2–${MAX_COMPARISON_RUNS} runs to compare`}
        action={
          <Button onClick={onAddRuns}>
            <IconPlus aria-hidden="true" />
            Add runs
          </Button>
        }
      />
      {recent.length > 0 && (
        <section className="rounded-lg border bg-card" aria-labelledby={recentHeadingId}>
          <header className="flex h-10 items-center gap-2 border-b px-3">
            <h2 id={recentHeadingId} className="text-sm font-medium">
              Recent cohorts
            </h2>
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
                <span className="flex shrink-0 items-center gap-0.75">
                  {cohort.runIds.slice(0, 6).map((runId, slot) => (
                    <SeriesSwatch key={runId} shape="square" color={slotColor(slot)} />
                  ))}
                </span>
                <span className="truncate" title={cohort.runNames?.join(', ')}>
                  {cohort.label}
                </span>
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

export function EmptyRunLibrary({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
  const { principal } = useCurrentUser();
  if (filtered)
    return (
      <EmptyState
        title="No run matches these filters."
        action={
          <Button variant="outline" onClick={onClear}>
            Clear filters
          </Button>
        }
      />
    );
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  return (
    <EmptyState
      title="Two runs are needed to compare measurements"
      action={
        canUpload && (
          <Button asChild>
            <Link to="/upload">Upload a file</Link>
          </Button>
        )
      }
    />
  );
}
