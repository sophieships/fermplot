'use client';

import { IconChartLine } from '@tabler/icons-react';
import Link from 'next/link';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

/**
 * Shown when a run's data endpoint returns no plottable point.
 *
 * "No data available for this run" gave no cause and no next step, and the usual cause is
 * an upload whose columns matched nothing in the metric catalog — which is fixed on the
 * mapping review, not by re-uploading.
 *
 * One action, not three. The two cases have different next steps and each gets its own:
 * a run with mapped columns and no values is a curation or ingest problem to be read on
 * the mappings tab; a run with no mapped columns at all has nothing to review yet.
 */
export function RunDataEmptyState({
  runId,
  hasVariables,
}: {
  runId: string;
  hasVariables: boolean;
}) {
  return (
    <EmptyState
      className="rounded-lg border border-dashed bg-card"
      icon={IconChartLine}
      title="No measurements yet"
      description={
        hasVariables
          ? 'This run has mapped metrics but no measurement rows carrying a numeric value at a ' +
            'readable time — the reactor export has not been ingested, or every point was ' +
            'curated out.'
          : 'This run produced no mapped columns, so nothing was curated. Review the column ' +
            'mapping for its upload, or upload the file again.'
      }
      action={
        <Button asChild size="sm">
          <Link href={hasVariables ? `/runs/${runId}?tab=mappings` : '/upload'}>
            {hasVariables ? 'Review column mapping' : 'Upload run data'}
          </Link>
        </Button>
      }
      data-testid="run-data-empty-state"
    />
  );
}
