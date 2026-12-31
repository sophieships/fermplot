import { IconChartLine } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

export function RunDataEmptyState({
  draft,
  runId,
  hasVariables,
}: {
  draft: boolean;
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
          : draft
            ? 'Upload a file to add measurements to this draft.'
            : 'This run produced no mapped columns.'
      }
      action={
        <Button asChild size="sm">
          {hasVariables ? (
            <Link to="/runs/$id" params={{ id: runId }} search={{ tab: 'mappings' }}>
              Review column mapping
            </Link>
          ) : (
            <Link to="/upload" search={{ run_id: runId }}>
              Upload run data
            </Link>
          )}
        </Button>
      }
      data-testid="run-data-empty-state"
    />
  );
}
