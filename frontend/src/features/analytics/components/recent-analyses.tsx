import { Link } from '@tanstack/react-router';
import { AnalysisRunSummary } from '@/components/analysis-run-summary';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useRecentAnalyses } from '@/features/analytics/hooks/use-recent-analyses';
import { formatTimestamp } from '@/lib/format-timestamp';

export function RecentAnalyses(): React.ReactElement {
  const { analyses, runNames, runNamesError, isLoading, isError, error, refetch } =
    useRecentAnalyses();

  let body: React.ReactNode;
  if (isError) {
    body = <LoadError error={error} onRetry={refetch} />;
  } else if (isLoading) {
    body = (
      <div className="space-y-3">
        {['first', 'second', 'third'].map((row) => (
          <Skeleton key={row} className="h-9 w-full" />
        ))}
      </div>
    );
  } else if (analyses.length === 0) {
    body = (
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">
          No analyses in this workspace yet. Open a run and choose Analysis to start.
        </p>
        <Button asChild variant="outline" size="sm">
          <Link to="/runs">Browse runs</Link>
        </Button>
      </div>
    );
  } else {
    body = (
      <div className="overflow-x-auto">
        {runNamesError && (
          <div className="mb-3">
            <LoadError error={runNamesError} onRetry={refetch} />
          </div>
        )}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Run</TableHead>
              <TableHead>Analysis</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Warnings</TableHead>
              <TableHead>Created</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {analyses.map((analysis) => (
              <TableRow key={analysis.id}>
                <TableCell>
                  {analysis.run_id ? (
                    <Link
                      to="/runs/$id"
                      params={{ id: analysis.run_id }}
                      className="hover:underline"
                    >
                      {runNames.get(analysis.run_id) ?? analysis.run_id}
                    </Link>
                  ) : (
                    // Null when the measurements belong to no run or the run was deleted
                    // (analysis_runs_run_id_fkey is ON DELETE SET NULL), so #472 does not retire this branch.
                    <span className="text-muted-foreground">Not linked to a run</span>
                  )}
                </TableCell>
                <TableCell className="whitespace-normal">
                  <AnalysisRunSummary analysis={analysis} />
                </TableCell>
                <TableCell>{analysis.status}</TableCell>
                <TableCell className="text-right">{analysis.warnings?.length ?? 0}</TableCell>
                <TableCell>
                  <time dateTime={analysis.created_at}>{formatTimestamp(analysis.created_at)}</time>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Recent analyses</CardTitle>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
