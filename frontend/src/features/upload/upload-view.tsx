'use client';

import { useQuery } from '@tanstack/react-query';
import Link from 'next/link';
import { useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import FileUpload from '@/features/upload/components/file-upload';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { processStatusMeta } from '@/lib/status';
import { cn } from '@/lib/utils';
import { useCurrentUser } from '@/providers/auth-provider';

/** Uploads shown under the form. Enough to confirm the last one landed, not a log. */
const RECENT_UPLOAD_COUNT = 5;

function megabytes(bytes: number): string {
  return `${Math.round(bytes / (1024 * 1024))} MB`;
}

/**
 * What the server will accept, in the server's words.
 *
 * Rendered only once the limits arrive: an "up to 50 MB" the client made up would be a
 * promise nothing kept, and the page reads fine without it for the moment it takes.
 */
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

/** The last few ingestions, so an upload's outcome is visible without leaving the page. */
/** Recent-upload states come from the ingestion pipeline; `lib/status.ts` owns the colours. */
function UploadStatusBadge({ status }: { status: string }) {
  const meta = processStatusMeta(status);
  return (
    <Badge variant="outline" className={cn(meta.textClass, meta.bgClass, 'border-current/25')}>
      {meta.label}
    </Badge>
  );
}

function RecentUploads({ refreshKey }: { refreshKey: number }): React.ReactElement {
  const { scopeKey } = useCurrentUser();
  const { data, isPending, isError } = useQuery({
    queryKey: ['upload', scopeKey, 'recent', { limit: RECENT_UPLOAD_COUNT, refreshKey }],
    queryFn: ({ signal }) => ingestionsAPI.list({ limit: RECENT_UPLOAD_COUNT }, { signal }),
  });

  if (isPending) return <Skeleton className="h-24 w-full" />;
  if (isError) {
    return <p className="text-muted-foreground text-sm">Recent uploads could not load.</p>;
  }

  const jobs = data?.jobs ?? [];
  if (jobs.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        Nothing uploaded yet. The first file you send appears here with the run it created.
      </p>
    );
  }

  return (
    <ul className="divide-y">
      {jobs.map((job) => (
        <li key={job.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
          <span className="min-w-0 flex-1 truncate font-medium">
            {job.filename || job.run_name}
          </span>
          <UploadStatusBadge status={job.status} />
          <Link href={`/runs/${job.run_id}`} className="text-primary underline underline-offset-4">
            View run
          </Link>
        </li>
      ))}
    </ul>
  );
}

export default function UploadView() {
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);
  // Bumped on every completed upload so the recent list refetches without a page reload.
  const [completedUploads, setCompletedUploads] = useState(0);

  function handleUploadComplete(success: boolean, fileName?: string): void {
    setCompletedUploads((count) => count + 1);
    if (!success) {
      setUploadStatus(fileName ? `Upload failed for ${fileName}.` : 'Upload failed.');
      return;
    }
    if (fileName) {
      setUploadStatus(`Successfully uploaded ${fileName}.`);
    }
  }

  return (
    <PageContainer className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Upload</h1>
        <p className="text-muted-foreground mt-1 text-sm">
          Send a bioreactor export. Each file becomes a run you can plot, curate and compare.
        </p>
        <div className="mt-2">
          <AcceptedFormats />
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,36rem)_minmax(0,1fr)] lg:items-start">
        <div className="space-y-4">
          <FileUpload onUploadComplete={handleUploadComplete} />
          {uploadStatus && (
            <div
              className={`rounded-md p-4 text-center text-sm ${
                uploadStatus.includes('Successfully')
                  ? 'bg-green-100 text-green-700 dark:bg-green-900/20 dark:text-green-400'
                  : 'bg-red-100 text-red-700 dark:bg-red-900/20 dark:text-red-400'
              }`}
            >
              {uploadStatus}
            </div>
          )}
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Recent uploads</CardTitle>
            <CardDescription>
              The last {RECENT_UPLOAD_COUNT} ingestions in this workspace
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <RecentUploads refreshKey={completedUploads} />
            <Button asChild variant="outline" size="sm">
              <Link href="/data-library">See all data sources</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </PageContainer>
  );
}
