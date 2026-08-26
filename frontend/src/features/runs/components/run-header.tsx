'use client';

import { IconChartLine } from '@tabler/icons-react';
import { useRouter } from 'next/navigation';
import { PageHeader } from '@/components/page-header';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ExperimentLink } from '@/features/runs/components/experiment-link';
import { ExportBundleDialog } from '@/features/runs/components/export-bundle-dialog';
import { RunActionsMenu } from '@/features/runs/components/run-actions-menu';
import { formatRunTimestamp } from '@/features/runs/lib/run-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';

interface RunHeaderProps {
  run: RunDetail;
  /** The role on the active workspace, or undefined while it is unresolved. */
  workspaceRole: string | undefined;
  /** Called with the server's run after a rename or a restore. */
  onRunUpdated: (run: RunDetail) => void;
  onArchived: () => void;
}

/**
 * The run's identity and the actions that operate on it.
 *
 * Its own component so `page.tsx` is a composition: the header is the part that grows
 * (facts, timings, an inline archive form) and the page should not grow with it.
 */
export function RunHeader({ run, workspaceRole, onRunUpdated, onArchived }: RunHeaderProps) {
  const router = useRouter();

  return (
    <>
      {/* No cta: every action here operates on a run that already exists. */}
      <PageHeader
        title={run.name}
        titleProps={{ 'data-testid': 'run-detail-title' }}
        titleAside={<StatusBadge status={run.status} className="text-xs" />}
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                const params = new URLSearchParams();
                params.set('runs', String(run.id));
                router.push(`/analytics/compare?${params.toString()}`);
              }}
              data-testid="compare-run-button"
            >
              <IconChartLine className="h-4 w-4 mr-2" />
              Compare
            </Button>
            <ExportBundleDialog run={run} workspaceRole={workspaceRole} />
            <RunActionsMenu
              run={run}
              onRunUpdated={onRunUpdated}
              onArchived={onArchived}
              workspaceRole={workspaceRole}
            />
          </>
        }
      />

      <div className="flex min-w-0 flex-wrap gap-4 text-sm text-muted-foreground">
        {run.run_start_ts_utc && <span>Started: {formatRunTimestamp(run.run_start_ts_utc)}</span>}
        {run.run_end_ts_utc && <span>Ended: {formatRunTimestamp(run.run_end_ts_utc)}</span>}
        {run.experiment_id && (
          <span
            className="min-w-0 max-w-full break-words [overflow-wrap:anywhere]"
            data-testid="run-detail-experiment-summary"
          >
            Experiment: <ExperimentLink experimentId={run.experiment_id} />
          </span>
        )}
      </div>
    </>
  );
}
