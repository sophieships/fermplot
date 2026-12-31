import { IconChartLine } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

export function RunDataEmptyState({
  draft,
  runId,
  failedJobId,
  hasVariables,
  withheld,
}: {
  draft: boolean;
  runId: string;
  failedJobId: string | null;
  hasVariables: boolean;
  withheld: boolean;
}) {
  const { principal } = useCurrentUser();
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const failed = failedJobId !== null && !withheld;
  const review = !failed && (hasVariables || withheld);
  return (
    <EmptyState
      className="rounded-lg border border-dashed bg-card"
      icon={IconChartLine}
      title={
        failed
          ? 'Import failed'
          : withheld
            ? 'No readings available to plot'
            : 'No measurements yet'
      }
      description={
        failed ? (
          <Link
            to="/data-library"
            search={{ ingestion: failedJobId }}
            className="underline underline-offset-4"
          >
            See why the import failed
          </Link>
        ) : withheld ? (
          'Readings were withheld. Open the notice above for the affected measurements and check their units in Mappings.'
        ) : hasVariables ? (
          'The reactor export has not been ingested, or every point was curated out.'
        ) : draft ? (
          'Upload a file to add measurements to this draft.'
        ) : (
          'This run produced no mapped columns.'
        )
      }
      action={
        (review || canUpload) && (
          <Button asChild size="sm">
            {review ? (
              <Link to="/runs/$id" params={{ id: runId }} search={{ tab: 'mappings' }}>
                Review column mapping
              </Link>
            ) : (
              <Link to="/upload" search={failed && !draft ? {} : { run_id: runId }}>
                {failed ? 'Try another upload' : 'Upload run data'}
              </Link>
            )}
          </Button>
        )
      }
      data-testid="run-data-empty-state"
    />
  );
}
