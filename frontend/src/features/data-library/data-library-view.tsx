'use client';

import { IconDatabase, IconRulerMeasure, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useCallback } from 'react';
import { EmptyState } from '@/components/empty-state';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { TablePagination } from '@/components/table-pagination';
import { StatusBadge } from '@/components/ui/badge';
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
import { getApiErrorMessage } from '@/lib/error-utils';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import { INGESTION_PAGE_SIZE, useIngestionJobs } from './hooks/use-ingestion-jobs';

const NUMBER = new Intl.NumberFormat();

function formatFileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(kb < 10 ? 1 : 0)} KB`;
  return `${(kb / 1024).toFixed(kb / 1024 < 10 ? 1 : 0)} MB`;
}

function formatWhen(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
}

/** Zero renders as a link, not a dash: a completed job with no rows has columns that never mapped. */
function RowCount({ job }: { job: IngestionJobListItem }): React.ReactElement {
  if (job.row_count === null || job.row_count === undefined) {
    return <span className="text-muted-foreground">—</span>;
  }
  if (job.row_count === 0) {
    return (
      <Link
        href={`/runs/${job.run_id}?tab=mappings`}
        className="text-primary underline underline-offset-4"
      >
        0 — review mappings
      </Link>
    );
  }
  return <span className="tabular-nums">{NUMBER.format(job.row_count)}</span>;
}

function SourcesTable({ jobs }: { jobs: IngestionJobListItem[] }): React.ReactElement {
  return (
    <div className="overflow-x-auto rounded-md border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Source</TableHead>
            <TableHead>Run</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Rows</TableHead>
            <TableHead className="text-right">Size</TableHead>
            <TableHead>Ingested</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((job) => (
            <TableRow key={job.id}>
              <TableCell className="font-medium [overflow-wrap:anywhere]">
                {job.filename || (
                  <span className="text-muted-foreground">
                    {job.current_step ? `Non-file source · ${job.current_step}` : 'Non-file source'}
                  </span>
                )}
              </TableCell>
              <TableCell>
                <Link
                  href={`/runs/${job.run_id}`}
                  className="text-primary underline underline-offset-4 [overflow-wrap:anywhere]"
                >
                  {job.run_name}
                </Link>
              </TableCell>
              <TableCell>
                <StatusBadge status={job.status} />
              </TableCell>
              <TableCell className="text-right">
                <RowCount job={job} />
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {formatFileSize(job.file_size_bytes)}
              </TableCell>
              <TableCell className="whitespace-nowrap">
                {formatWhen(job.completed_at ?? job.created_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function pageFromParams(searchParams: URLSearchParams): number {
  const raw = searchParams.get('page');
  if (!raw) return 1;
  const page = Number(raw);
  return Number.isInteger(page) && page >= 1 ? page : 1;
}

function DataLibraryContent(): React.ReactElement {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const page = pageFromParams(searchParams);
  const offset = (page - 1) * INGESTION_PAGE_SIZE;

  const { data, isPending, isError, error, refetch } = useIngestionJobs({ offset });
  const jobs = data?.jobs ?? [];
  const total = data?.total ?? 0;

  const writeOffset = useCallback(
    (nextOffset: number, history: 'push' | 'replace') => {
      const params = new URLSearchParams(searchParams.toString());
      const nextPage = Math.floor(nextOffset / INGESTION_PAGE_SIZE) + 1;
      if (nextPage <= 1) {
        params.delete('page');
      } else {
        params.set('page', String(nextPage));
      }
      const query = params.toString();
      const url = query ? `${pathname}?${query}` : pathname;
      if (history === 'push') {
        router.push(url);
      } else {
        router.replace(url);
      }
    },
    [pathname, router, searchParams]
  );

  const goToOffset = useCallback(
    (nextOffset: number) => writeOffset(nextOffset, 'push'),
    [writeOffset]
  );

  /** The way out of a `?page=` past the end. Replaces rather than pushes, so Back does not return to the empty page (#538). */
  const recoverToFirstPage = useCallback(() => writeOffset(0, 'replace'), [writeOffset]);

  let sources: React.ReactNode;
  if (isError) {
    sources = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Data sources could not load.</p>
        <p className="text-muted-foreground text-sm">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={() => void refetch()}>
          Try again
        </Button>
      </div>
    );
  } else if (isPending) {
    sources = <Skeleton className="h-64 w-full" />;
  } else if (jobs.length === 0 && total > 0) {
    // A stale `?page=` past the end: the workspace has ingestions, so the empty state below would be wrong.
    sources = (
      <EmptyState
        icon={IconDatabase}
        title={`Page ${page} is past the end of this listing`}
        description="This workspace has ingested files; this page just holds none of them."
        action={
          <Button variant="outline" size="sm" onClick={recoverToFirstPage}>
            Back to the first page
          </Button>
        }
      />
    );
  } else if (jobs.length === 0) {
    sources = (
      <EmptyState
        icon={IconDatabase}
        title="Nothing ingested yet"
        description="Every CSV you upload appears here with the run it landed in."
        action={
          <Button asChild size="sm">
            <Link href="/upload">
              <IconUpload className="h-4 w-4" />
              Upload a file
            </Link>
          </Button>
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
        title="Data Library"
        description="The files this workspace has ingested, and the metric vocabulary they are mapped onto."
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link href="/data-library/metrics">
                <IconRulerMeasure className="h-4 w-4" />
                Metric library
              </Link>
            </Button>
            <Button asChild size="sm">
              <Link href="/upload">
                <IconUpload className="h-4 w-4" />
                Upload
              </Link>
            </Button>
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Data sources</CardTitle>
          <CardDescription>
            {total > 0
              ? `${NUMBER.format(total)} ${total === 1 ? 'ingestion' : 'ingestions'}, newest first`
              : 'Newest ingestions first'}
          </CardDescription>
        </CardHeader>
        <CardContent>{sources}</CardContent>
      </Card>
    </PageContainer>
  );
}

export default function DataLibraryView(): React.ReactElement {
  // useSearchParams needs a Suspense boundary above it, or the whole route opts out of static rendering.
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <DataLibraryContent />
    </Suspense>
  );
}
