import { IconDatabase, IconRulerMeasure, IconUpload } from '@tabler/icons-react';
import { getRouteApi, Link } from '@tanstack/react-router';
import { Suspense, useCallback } from 'react';
import { useDebounce } from 'use-debounce';
import { EmptyState } from '@/components/empty-state';
import { IngestionStatus } from '@/components/ingestion-status';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { StatusUnavailable } from '@/components/status-unavailable';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { JobOutput } from '@/features/upload/components/job-output';
import { INGESTION_PAGE_SIZE, useIngestionJobs } from '@/features/upload/hooks/use-ingestion-jobs';
import { useQueryWriter } from '@/hooks/use-query-writer';
import { type HistoryMode, pageFromQuery } from '@/hooks/use-url-query-state';
import type { IngestionJobListItem } from '@/lib/api/endpoints/ingestions';
import { pluralize } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import { formatCount, formatFileSize } from '@/lib/format-number';
import { formatTimestamp } from '@/lib/format-timestamp';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

const IngestionDetailDialog = dynamic(
  () =>
    import('./components/ingestion-detail-dialog').then((module) => module.IngestionDetailDialog),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);

const dataLibraryRoute = getRouteApi('/_dashboard/data-library');

function SourcesTable({ jobs }: { jobs: IngestionJobListItem[] }): React.ReactElement {
  return (
    <div className="overflow-x-auto rounded-md border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Source</TableHead>
            <TableHead>Run</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Job output</TableHead>
            <TableHead className="text-right">Size</TableHead>
            <TableHead>Ingested</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((job) => (
            <TableRow key={job.id}>
              <TableCell className="font-medium [overflow-wrap:anywhere]">
                {job.filename ? (
                  <Link
                    to="/data-library"
                    search={(previous) => ({ ...previous, ingestion: job.id })}
                    className="text-primary underline underline-offset-4"
                  >
                    {job.filename}
                  </Link>
                ) : (
                  <span className="text-muted-foreground">
                    {job.current_step ? `Non-file source · ${job.current_step}` : 'Non-file source'}
                  </span>
                )}
              </TableCell>
              <TableCell>
                <Link
                  to="/runs/$id"
                  params={{ id: job.run_id }}
                  className="text-primary underline underline-offset-4 [overflow-wrap:anywhere]"
                >
                  {job.run_name}
                </Link>
              </TableCell>
              <TableCell>
                <IngestionStatus status={job.status} />
              </TableCell>
              <TableCell className="text-right">
                <JobOutput job={job} />
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {job.file_size_bytes == null ? '—' : formatFileSize(job.file_size_bytes)}
              </TableCell>
              <TableCell className="whitespace-nowrap">
                {formatTimestamp(job.completed_at ?? job.created_at, '—')}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function DataLibraryContent(): React.ReactElement {
  const { principal } = useCurrentUser();
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const write = useQueryWriter();

  const { page: pageParam, search = '', ingestion } = dataLibraryRoute.useSearch();
  const page = pageFromQuery(pageParam);
  const offset = (page - 1) * INGESTION_PAGE_SIZE;
  const [debouncedSearch] = useDebounce(search, 300);
  const isDebouncing = search !== debouncedSearch;
  const filenameSearch = debouncedSearch.trim() || undefined;

  const { data, isPending, isError, error, retry, isFetching } = useIngestionJobs({
    offset,
    search: filenameSearch,
    enabled: !isDebouncing,
  });
  const jobs = data?.jobs ?? [];
  const total = data?.total ?? 0;

  const writeOffset = useCallback(
    (nextOffset: number, history: HistoryMode) => {
      const nextPage = Math.floor(nextOffset / INGESTION_PAGE_SIZE) + 1;
      write({ page: nextPage <= 1 ? null : String(nextPage) }, history);
    },
    [write]
  );

  const goToOffset = useCallback(
    (nextOffset: number) => writeOffset(nextOffset, 'push'),
    [writeOffset]
  );

  /** The way out of a `?page=` past the end. Replaces rather than pushes, so Back does not return to the empty page (#538). */
  const recoverToFirstPage = useCallback(() => writeOffset(0, 'replace'), [writeOffset]);

  let sources: React.ReactNode;
  if (isDebouncing || isPending) {
    sources = <Skeleton className="h-64 w-full" />;
  } else if (isError && !data) {
    sources = <LoadError error={error} onRetry={retry} />;
  } else if (jobs.length === 0 && total > 0) {
    // A stale `?page=` past the end: the workspace has ingestions, so the empty state below would be wrong.
    sources = (
      <EmptyState
        icon={IconDatabase}
        title={`Page ${page} is past the end of this listing`}
        action={
          <Button variant="outline" size="sm" onClick={recoverToFirstPage}>
            Back to the first page
          </Button>
        }
      />
    );
  } else if (jobs.length === 0 && filenameSearch) {
    sources = (
      <EmptyState
        icon={IconDatabase}
        title="No matching filenames"
        action={
          <Button variant="outline" onClick={() => write({ search: null, page: null })}>
            Clear search
          </Button>
        }
      />
    );
  } else if (jobs.length === 0) {
    sources = (
      <EmptyState
        icon={IconDatabase}
        title="No files uploaded yet"
        action={
          canUpload && (
            <Button asChild size="sm">
              <Link to="/upload">
                <IconUpload className="h-4 w-4" />
                Upload a file
              </Link>
            </Button>
          )
        }
      />
    );
  } else {
    sources = (
      <div className="space-y-3">
        <SourcesTable jobs={jobs} />
        <TablePagination
          offset={offset}
          limit={INGESTION_PAGE_SIZE}
          total={total}
          onOffsetChange={goToOffset}
          label="Data source pages"
        />
      </div>
    );
  }

  return (
    <PageContainer className="space-y-6">
      <PageHeader
        title="Data library"
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link to="/data-library/metrics">
                <IconRulerMeasure className="h-4 w-4" />
                Metric library
              </Link>
            </Button>
            {canUpload && (
              <Button asChild size="sm">
                <Link to="/upload">
                  <IconUpload className="h-4 w-4" />
                  Upload
                </Link>
              </Button>
            )}
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Data sources</CardTitle>
          {!isDebouncing && total > 0 && (
            <CardDescription>
              {`${formatCount(total)} ${pluralize(total, 'ingestion')}, newest first`}
            </CardDescription>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          <Input
            aria-label="Filter by filename"
            className="max-w-sm"
            maxLength={255}
            onChange={(event) => write({ search: event.target.value || null, page: null })}
            placeholder="Filter by filename"
            type="search"
            value={search}
          />
          {!isDebouncing && isError && data && (
            <StatusUnavailable error={error} retry={retry} fetching={isFetching} />
          )}
          {sources}
        </CardContent>
      </Card>
      {ingestion && (
        <IngestionDetailDialog jobId={ingestion} onClose={() => write({ ingestion: null })} />
      )}
    </PageContainer>
  );
}

export default function DataLibraryView(): React.ReactElement {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <DataLibraryContent />
    </Suspense>
  );
}
