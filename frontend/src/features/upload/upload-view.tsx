'use client';

import { IconUpload } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import Link from 'next/link';
import { useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { IngestionStatus } from '@/features/upload/components/ingestion-status';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import FileUpload, { FILE_BROWSE_INPUT_ID } from '@/features/upload/components/file-upload';
import { useIngestionJobs } from '@/features/data-library/hooks/use-ingestion-jobs';
import { JobOutput } from './components/job-output';
import { StatusUnavailable } from './components/status-unavailable';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { useCurrentUser } from '@/providers/auth-provider';

const RECENT_UPLOAD_COUNT = 5;

function megabytes(bytes: number): string {
  return `${Math.round(bytes / (1024 * 1024))} MB`;
}

function AcceptedFormats(): React.ReactElement | null {
  const { data } = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    // The route's own constants. They change with a deploy, not within a session.
    staleTime: Number.POSITIVE_INFINITY,
  });

  if (!data) return null;
  return (
    <p className="text-muted-foreground text-sm">
      {data.accepted_extensions.join(', ')} up to {megabytes(data.max_file_size_bytes)}. Columns are
      matched against the metric library on ingest; anything unmatched waits for you on the
      run&rsquo;s Mappings tab.
    </p>
  );
}

function RecentUploads({
  refreshKey,
  suppressUnavailable,
}: {
  refreshKey: number;
  suppressUnavailable: boolean;
}): React.ReactElement {
  const { data, isPending, isError, error, refetch, isFetching } = useIngestionJobs({
    limit: RECENT_UPLOAD_COUNT,
    refreshKey,
  });
  const warning =
    isError && !suppressUnavailable ? (
      <StatusUnavailable error={error} retry={() => void refetch()} fetching={isFetching} />
    ) : null;
  if (isPending) return <Skeleton className="h-24 w-full" />;
  if (!data && isError) return <>{warning}</>;

  const jobs = data?.jobs ?? [];
  if (jobs.length === 0) {
    return (
      <>
        {warning}
        <p className="text-muted-foreground text-sm">
          Nothing uploaded yet. The first file you send appears here with the run it created.
        </p>
      </>
    );
  }

  return (
    <>
      {warning}
      <ul className="divide-y">
        {jobs.map((job) => (
          <li key={job.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
            <span className="w-full truncate font-medium">{job.filename || job.run_name}</span>
            <IngestionStatus status={job.status} />
            <span className="flex-1 text-xs text-muted-foreground">
              <JobOutput job={job} />
            </span>
            <Link
              href={`/runs/${job.run_id}`}
              className="text-primary underline underline-offset-4"
            >
              View run
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}

export default function UploadView() {
  const { scopeKey } = useCurrentUser();
  // Bumped when queue state or a terminal outcome changes so this durable list stays live.
  const [uploadChanges, setUploadChanges] = useState(0);
  const [statusUnavailable, setStatusUnavailable] = useState(false);

  function refreshRecentUploads(): void {
    setUploadChanges((count) => count + 1);
  }

  return (
    <PageContainer className="space-y-6">
      <PageHeader
        title="Upload"
        description="Send a bioreactor export. Each file becomes a run you can plot, curate and compare."
        actions={
          <Button variant="cta" asChild>
            <label htmlFor={FILE_BROWSE_INPUT_ID}>
              <IconUpload className="h-4 w-4" />
              Upload files
            </label>
          </Button>
        }
      >
        <div className="mt-2">
          <AcceptedFormats />
        </div>
      </PageHeader>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,36rem)_minmax(0,1fr)] lg:items-start">
        <div className="space-y-4">
          <FileUpload
            scopeKey={scopeKey}
            onUploadQueued={refreshRecentUploads}
            onUploadComplete={refreshRecentUploads}
            onStatusUnavailableChange={setStatusUnavailable}
          />
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Recent uploads</CardTitle>
            <CardDescription>
              The last {RECENT_UPLOAD_COUNT} ingestions in this workspace
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <RecentUploads refreshKey={uploadChanges} suppressUnavailable={statusUnavailable} />
            <Button asChild variant="outline" size="sm">
              <Link href="/data-library">See all data sources</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </PageContainer>
  );
}
