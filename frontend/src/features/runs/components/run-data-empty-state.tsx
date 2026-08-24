'use client';

import { IconDatabaseOff } from '@tabler/icons-react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';

/**
 * Shown when a run's data endpoint returns no plottable point.
 *
 * "No data available for this run" gave no cause and no next step, and the
 * usual cause is an upload whose columns matched nothing in the metric catalog
 * — which is fixed on the mapping review, not by re-uploading.
 */
export function RunDataEmptyState({
  runId,
  hasVariables,
}: {
  runId: string;
  hasVariables: boolean;
}) {
  return (
    <div
      className="flex flex-col items-center justify-center gap-4 py-16 text-center"
      data-testid="run-data-empty-state"
    >
      <IconDatabaseOff className="h-10 w-10 text-muted-foreground opacity-40" aria-hidden />
      <div className="space-y-1.5">
        <p className="font-medium">This run has no measurements to chart</p>
        <p className="mx-auto max-w-md text-sm text-muted-foreground">
          {hasVariables
            ? 'Its columns were mapped to metrics, but none of them carried a numeric value at a ' +
              'readable time. Check the column mapping for this upload.'
            : 'Its upload produced no mapped columns, so nothing was curated. Review the column ' +
              'mapping for this upload, or upload the file again.'}
        </p>
      </div>
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Button asChild variant="outline" size="sm">
          <Link href={`/runs/${runId}?tab=mappings`}>Review column mapping</Link>
        </Button>
        <Button asChild variant="outline" size="sm">
          <Link href="/data-library">Open Data Library</Link>
        </Button>
        <Button asChild variant="outline" size="sm">
          <Link href="/upload">Upload data</Link>
        </Button>
      </div>
    </div>
  );
}
