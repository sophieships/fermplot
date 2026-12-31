import { IconChartLine } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

export function RunDataEmptyState({
  runId,
  hasVariables,
  withheld,
}: {
  runId: string;
  hasVariables: boolean;
  withheld: boolean;
}) {
  return (
    <EmptyState
      className="rounded-lg border border-dashed bg-card"
      icon={IconChartLine}
      title={withheld ? 'No readings available to plot' : 'No measurements yet'}
      description={
        withheld
          ? 'Readings were withheld. Open the notice above for the affected measurements and check their units in Mappings.'
          : hasVariables
            ? 'The reactor export has not been ingested, or every point was curated out.'
            : 'This run produced no mapped columns.'
      }
      action={
        <Button asChild size="sm">
          {hasVariables || withheld ? (
            <Link to="/runs/$id" params={{ id: runId }} search={{ tab: 'mappings' }}>
              Review column mapping
            </Link>
          ) : (
            <Link to="/upload">Upload run data</Link>
          )}
        </Button>
      }
      data-testid="run-data-empty-state"
    />
  );
}
