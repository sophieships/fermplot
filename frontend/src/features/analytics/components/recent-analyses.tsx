'use client';

import Link from 'next/link';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  RECENT_ANALYSES_LIMIT,
  useRecentAnalyses,
} from '@/features/analytics/hooks/use-recent-analyses';
import { getApiErrorMessage } from '@/lib/error-utils';

/** The newest analysis runs in the active workspace, one row each. */
export function RecentAnalyses(): React.ReactElement {
  const { analyses, runNames, runNamesError, isLoading, isError, error, refetch } =
    useRecentAnalyses();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Recent analyses could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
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
          No analyses in this workspace yet — every analysis you run lands here.
        </p>
        <Button asChild variant="outline" size="sm">
          <Link href="/runs">Browse runs</Link>
        </Button>
      </div>
    );
  } else {
    body = (
      <div className="overflow-x-auto">
        {runNamesError && (
          <p className="mb-3 text-sm text-muted-foreground">
            Run names could not load, so rows show run ids. {getApiErrorMessage(runNamesError)}{' '}
            <Button variant="link" size="sm" className="h-auto p-0" onClick={refetch}>
              Try again
            </Button>
          </p>
        )}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Run</TableHead>
              <TableHead>Analysis</TableHead>
              <TableHead>Method</TableHead>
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
                      href={`/runs/${analysis.run_id}`}
                      prefetch={false}
                      className="hover:underline"
                    >
                      {runNames.get(analysis.run_id) ?? analysis.run_id}
                    </Link>
                  ) : (
                    // Null when the analyzed measurements belong to no run, and on rows
                    // whose run was deleted — analysis_runs_run_id_fkey is ON DELETE SET
                    // NULL, so #472 retiring file analysis does not retire this branch.
                    <span className="text-muted-foreground">Not linked to a run</span>
                  )}
                </TableCell>
                <TableCell>{analysis.analysis_type}</TableCell>
                <TableCell className="text-muted-foreground">{analysis.method_version}</TableCell>
                <TableCell>{analysis.status}</TableCell>
                <TableCell className="text-right">{analysis.warnings?.length ?? 0}</TableCell>
                <TableCell>
                  <time dateTime={analysis.created_at}>
                    {new Date(analysis.created_at).toLocaleString()}
                  </time>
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
        <CardDescription>
          The {RECENT_ANALYSES_LIMIT} newest analysis runs in this workspace
        </CardDescription>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
