'use client';

import { IconChartLine } from '@tabler/icons-react';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';
import { Link } from '@/lib/navigation';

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
          ? 'The reactor export has not been ingested, or every point was curated out.'
          : 'This run produced no mapped columns.'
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
