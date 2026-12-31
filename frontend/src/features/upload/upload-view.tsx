import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getRouteApi, Link, useNavigate } from '@tanstack/react-router';
import { useCallback, useState } from 'react';
import { IngestionStatus } from '@/components/ingestion-status';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import FileUpload from '@/features/upload/components/file-upload';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type { BoundUploadDestination } from '@/lib/api/endpoints/upload';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { formatFileSize } from '@/lib/format-number';
import { UuidSchema } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { JobOutput } from './components/job-output';
import { LazyLayoutReview } from './components/lazy-readers';
import { OpenUploads } from './components/open-uploads';
import type { DestinationSelection } from './components/upload-destination-picker';
import { readAsLabel } from './components/upload-read-options';
import { RecentJobs, useIngestionJobs } from './hooks/use-ingestion-jobs';
import { usePlainUpload } from './hooks/use-plain-upload';
import type { ChosenRun } from './lib/layout-split';

const uploadRoute = getRouteApi('/_dashboard/upload');

const RECENT_UPLOAD_COUNT = 5;
const VIEWER_REASON = "You can see this workspace's uploads but not upload files.";

function AcceptedFormats(): React.ReactElement | null {
  const { data } = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    // The route's own constants. They change with a deploy, not within a session.
    staleTime: Number.POSITIVE_INFINITY,
  });

  if (!data) return null;
  const formats = [...data.accepted_extensions];
  const layoutExtensions = data.layout_profile_extensions.filter(
    (extension) => !data.accepted_extensions.includes(extension)
  );
  if (layoutExtensions.length) formats.push(`${layoutExtensions.join(', ')} (reviewed layout)`);
  if (data.specified_schema_extensions.length) {
    formats.push(
      `${readAsLabel('specified_schema')} (${data.specified_schema_extensions.join(', ')})`
    );
  }
  if (data.station_extensions.length) {
    formats.push(`${data.station_extensions.join(', ')} (${readAsLabel('ambr250_station')})`);
  }
  for (const { reader, extensions } of data.assay_readers) {
    if (extensions.length) formats.push(`${readAsLabel(reader)} (${extensions.join(', ')})`);
  }
  formats.push(`up to ${formatFileSize(data.max_file_size_bytes)}`);

  return <p className="text-muted-foreground text-sm text-pretty">{formats.join(', ')}.</p>;
}

function RecentUploads({
  recent,
  suppressUnavailable,
}: {
  recent: ReturnType<typeof useIngestionJobs>;
  suppressUnavailable: boolean;
}): React.ReactElement {
  const { data, isPending, isError, error, retry, isFetching } = recent;
  const warning =
    isError && !suppressUnavailable ? (
      <StatusUnavailable error={error} retry={retry} fetching={isFetching} />
    ) : null;
  if (isPending) return <Skeleton className="h-24 w-full" />;
  if (!data && isError)
    return suppressUnavailable ? <></> : <LoadError error={error} onRetry={retry} />;

  const jobs = data?.jobs ?? [];
  if (jobs.length === 0) {
    return (
      <>
        {warning}
        <p className="text-muted-foreground text-sm">Nothing uploaded yet.</p>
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
              to="/runs/$id"
              params={{ id: job.run_id }}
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

// A study page links here with its unit preselected; anything malformed is ignored rather
// than sent, since the server would 422 it.
function initialDestinationFromUrl(search: {
  experiment_id?: string;
  unit_id?: string;
}): DestinationSelection | null {
  const experimentId = UuidSchema.safeParse(search.experiment_id);
  const unitId = UuidSchema.safeParse(search.unit_id);
  if (!experimentId.success || !unitId.success) return null;
  return { experimentId: experimentId.data, unitId: unitId.data };
}

function StagedReview({
  run,
  id,
  timezone,
  onQueued,
}: {
  id: string;
  timezone: string;
  onQueued: () => void;
  run?: ChosenRun | null;
}) {
  const { scopeKey } = useCurrentUser();
  const navigate = useNavigate();
  const upload = usePlainUpload(run?.id);
  const [busy, setBusy] = useState(false);
  const source = useQuery({
    queryKey: ['source-file', scopeKey, id],
    queryFn: ({ signal }) => sourceFilesAPI.get(id, { signal }),
  });
  const close = () => void navigate({ to: '/upload', replace: true });
  if (source.isError)
    return <LoadError error={source.error} onRetry={() => void source.refetch()} />;
  if (!source.data) return <Skeleton className="h-40 w-full" />;
  const file = { stagedId: id, name: source.data.original_name };
  return (
    <section>
      <h2>{file.name}</h2>
      {upload.error && <p role="alert">{upload.error}</p>}
      <LazyLayoutReview
        lastReading={run?.run_end_ts_utc}
        file={file}
        timezone={timezone}
        busy={busy}
        blockedReason={null}
        onLeaveOut={close}
        onUpload={(stagedId, revision, kind) => {
          setBusy(true);
          void upload.promote(file, stagedId, revision, kind, timezone).then((outcome) => {
            setBusy(false);
            if (outcome) {
              onQueued();
              close();
            }
          });
        }}
      />
    </section>
  );
}

export default function UploadView() {
  const { scopeKey, principal } = useCurrentUser();
  // Advisory, like the other role gates: `POST /upload` requires a technician and still decides.
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const queryClient = useQueryClient();
  const capabilities = useSessionCapabilities();
  const search = uploadRoute.useSearch();
  const review = UuidSchema.safeParse(search.review);
  const navigate = uploadRoute.useNavigate();
  const [picked, setPicked] = useState<{ scopeKey: string; run: ChosenRun } | null>(null);
  const choice = picked?.scopeKey === scopeKey ? picked.run : null;
  const runId = search.run_id ?? choice?.id;
  const target = useQuery({
    queryKey: ['upload-run', scopeKey, runId],
    enabled: runId !== undefined,
    staleTime: 0,
    queryFn: ({ signal }) => runsAPI.get(UuidSchema.parse(runId), { signal }),
    retry: false,
  });
  const [initialDestination] = useState(() => initialDestinationFromUrl(search));
  // Bumped when queue state or a terminal outcome changes so this durable list stays live.
  const [uploadChanges, setUploadChanges] = useState(0);
  const recent = useIngestionJobs({ limit: RECENT_UPLOAD_COUNT, refreshKey: uploadChanges });
  const [statusUnavailable, setStatusUnavailable] = useState(false);

  function refreshRecentUploads(): void {
    setUploadChanges((count) => count + 1);
  }

  const destinationAccess = {
    retained: capabilities.retains('experiments.upload_destination'),
    verified: capabilities.can('experiments.upload_destination'),
    reason: capabilities.can('experiments.upload_destination')
      ? null
      : capabilities.writeUnavailableReason,
  };

  const destinationBound = useCallback(
    (destination: BoundUploadDestination) => {
      void queryClient.invalidateQueries({
        queryKey: ['experiment', scopeKey, destination.experiment_id],
      });
      void queryClient.invalidateQueries({ queryKey: ['experiments', scopeKey] });
      void queryClient.invalidateQueries({ queryKey: ['binding-runs', scopeKey] });
      void queryClient.invalidateQueries({ queryKey: ['upload-destination', scopeKey] });
    },
    [queryClient, scopeKey]
  );

  if (search.run_id !== undefined && !target.data) {
    if (target.isPending) return <Skeleton className="h-40" />;
    if (target.isError)
      return <LoadError error={target.error} onRetry={() => void target.refetch()} />;
  }
  const run = target.data ?? choice;
  async function checkRun() {
    const fresh = await target.refetch();
    if (fresh.isError || !fresh.data) return 'Could not check this run. Retry the upload.';
    if (fresh.data.has_curated_generation && !target.data?.has_curated_generation)
      return 'Readings were added. Check the run, then choose Upload again to add this file.';
    return null;
  }
  return (
    <PageContainer className="space-y-6">
      <PageHeader title={search.run_id && run ? `Upload to ${run.name}` : 'Upload'}>
        <div className="mt-2">
          <AcceptedFormats />
        </div>
      </PageHeader>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,36rem)_minmax(0,1fr)] lg:items-start">
        <div className="space-y-4">
          {target.data?.has_curated_generation && (
            <div role="status" className="text-sm font-medium">
              Already has readings
            </div>
          )}
          {choice && target.isError && !target.data && (
            <LoadError error={target.error} onRetry={() => void target.refetch()} />
          )}
          <RecentJobs.Provider value={recent.data?.jobs ?? []}>
            {canUpload && review.success ? (
              <StagedReview
                run={run}
                key={review.data}
                id={review.data}
                timezone={search.zone ?? ''}
                onQueued={refreshRecentUploads}
              />
            ) : (
              <FileUpload
                target={{
                  run,
                  fixed: search.run_id !== undefined,
                  check: checkRun,
                  choose: (next) => {
                    setPicked(next ? { scopeKey, run: next } : null);
                    if (search.run_id) void navigate({ search: {}, replace: true });
                  },
                }}
                scopeKey={scopeKey}
                onUploadQueued={refreshRecentUploads}
                onUploadComplete={refreshRecentUploads}
                onStatusUnavailableChange={setStatusUnavailable}
                destinationAccess={destinationAccess}
                initialDestination={run ? null : initialDestination}
                onDestinationBound={destinationBound}
                readOnlyReason={canUpload ? null : VIEWER_REASON}
              />
            )}
          </RecentJobs.Provider>
          <OpenUploads
            scopeKey={scopeKey}
            onUploadComplete={refreshRecentUploads}
            onStatusUnavailableChange={setStatusUnavailable}
          />
        </div>

        <Card id="recent-uploads">
          <CardHeader>
            <CardTitle>Recent uploads</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <RecentUploads recent={recent} suppressUnavailable={statusUnavailable} />
            <Button asChild variant="outline" size="sm">
              <Link to="/data-library">See all data sources</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </PageContainer>
  );
}
