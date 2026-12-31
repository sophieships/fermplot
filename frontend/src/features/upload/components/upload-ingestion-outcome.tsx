import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type { SourceProfileReference } from '@/lib/api/endpoints/source-profiles';
import { batchLink } from '@/lib/batch-link';
import { countLabel, pluralize } from '@/lib/count-label';
import { importMessage } from '@/lib/import-message';
import { retryUnlessRefused } from '@/lib/query-client';
import { humanizeCode } from '@/lib/status';
import { IngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { QueuedUpload } from '../hooks/use-upload-ingestion';

function ProfileLine({ profile }: { profile: SourceProfileReference }) {
  const { scopeKey, isSwitching } = useCurrentUser();
  const revisionId = profile.revision.id;
  const staged = useQuery({
    queryKey: ['source-file-count', scopeKey, revisionId],
    enabled: !isSwitching,
    staleTime: 0,
    queryFn: ({ signal }) =>
      sourceFilesAPI.count({ source_profile_revision_id: revisionId }, { signal }),
    retry: retryUnlessRefused,
  });
  const count = staged.data?.count;
  return (
    <p className="mt-2 text-xs">
      <span>
        Profile {profile.name}, revision {profile.revision.revision_number}
      </span>{' '}
      {count !== undefined && (
        <span>
          · {countLabel(count, 'staged file')} {pluralize(count, 'matches', 'match')}
        </span>
      )}{' '}
      <Link {...batchLink(profile.id, revisionId)} className="underline">
        Batch ingest
      </Link>
    </p>
  );
}

/** The source profile and revision an upload is read under, nothing for one under none. */
export function SourceProfileLine({ profile }: { profile?: SourceProfileReference | null }) {
  return profile && <ProfileLine profile={profile} />;
}

export function UploadQueuedAlert({
  acceptedUpload,
  jobDetail,
}: {
  acceptedUpload: QueuedUpload;
  jobDetail: IngestionJobDetail | null;
}) {
  const status = jobDetail?.status ?? acceptedUpload.status;
  const knownStatus = IngestionJobStatusSchema.safeParse(status).success;
  const title = !knownStatus
    ? 'Upload status unavailable'
    : jobDetail?.status === 'running'
      ? 'Processing upload'
      : 'Upload queued';
  return (
    <Alert variant="info" size="lg" className="mt-4">
      <AlertTitle className="mb-2">{title}</AlertTitle>
      <AlertDescription className="block">
        <p>
          {acceptedUpload.filename} is safely stored. You can leave this page; its durable progress
          remains in Recent uploads and the data library.
        </p>
        <SourceProfileLine profile={acceptedUpload.run?.source_profile} />
        {knownStatus && acceptedUpload.destination && (
          <>
            <p className="mt-2" data-testid="destination-queued">
              It is waiting to be ingested into{' '}
              {acceptedUpload.place
                ? `${acceptedUpload.place.unitLabel} of ${acceptedUpload.place.studyName}`
                : 'its planned unit'}
              . The unit stays empty until ingestion succeeds.
            </p>
            <p className="mt-1 text-xs text-current/80" data-testid="destination-queued-revision">
              Checked against experiment revision{' '}
              <span className="font-mono tabular-nums">
                {acceptedUpload.destination.expected_record_revision}
              </span>
              .
            </p>
          </>
        )}
        {knownStatus && (
          <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-info/15">
            <div className="h-full w-1/3 animate-pulse rounded-full bg-info" />
          </div>
        )}
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          <dt className="text-current/75">State</dt>
          <dd className="font-medium capitalize">{knownStatus ? status : 'Unknown'}</dd>
          <dt className="text-current/75">Current step</dt>
          <dd>
            {!knownStatus
              ? 'Step unavailable'
              : jobDetail?.current_step
                ? humanizeCode(jobDetail.current_step)
                : 'Waiting for a worker'}
          </dd>
          <dt className="text-current/75">Job</dt>
          <dd className="truncate font-mono">{acceptedUpload.job_id}</dd>
        </dl>
      </AlertDescription>
    </Alert>
  );
}

export function UploadIngestionFailureAlert({
  acceptedUpload,
  jobDetail,
  isRetrying,
  retryJob,
}: {
  acceptedUpload: QueuedUpload;
  jobDetail: IngestionJobDetail;
  isRetrying: boolean;
  retryJob: () => Promise<void>;
}) {
  const reader = acceptedUpload.run?.interpretation;
  const code =
    jobDetail.error_code === 'timestamp_format_invalid' &&
    reader?.kind === 'timeseries' &&
    reader.options === null
      ? 'csv_timestamp_format_invalid'
      : jobDetail.error_code;
  const { reason, action } = importMessage(code, jobDetail.safe_error_message);
  return (
    <Alert variant="error" size="lg" className="mt-4">
      <AlertTitle className="mb-2">Could not import {acceptedUpload.filename}</AlertTitle>
      <AlertDescription className="block">
        <p>{reason}</p>
        <p>{action}</p>
        {acceptedUpload.destination && (
          <p className="mt-2" data-testid="destination-not-bound">
            {jobDetail.error_code === 'upload_destination_unavailable'
              ? 'The planned unit was not bound. Choose the destination again, review its current context, and upload the file again.'
              : 'The planned unit was not bound; nothing in the experiment changed.'}
          </p>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          {(jobDetail.error_code === 'assay_sample_metadata_conflict' ||
            jobDetail.error_code === 'assay_corrected_result_conflict') && (
            <Link
              to="/runs/$id"
              params={{ id: jobDetail.run_id }}
              search={{ tab: 'assays' }}
              className="font-medium underline underline-offset-4"
            >
              Open Assays
            </Link>
          )}
          {jobDetail.retry_allowed && (
            <button
              type="button"
              onClick={() => void retryJob()}
              disabled={isRetrying}
              className="rounded-md border border-current/35 px-3 py-1.5 text-sm font-medium hover:bg-error/10 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isRetrying ? 'Queuing retry…' : 'Retry ingestion'}
            </button>
          )}
          <Link to="/data-library" className="font-medium underline underline-offset-4">
            Open data library
          </Link>
        </div>
      </AlertDescription>
    </Alert>
  );
}

export function DestinationUnconfirmedAlert({
  acceptedUpload,
  jobDetail,
}: {
  acceptedUpload: QueuedUpload;
  jobDetail: IngestionJobDetail;
}) {
  const experimentId = acceptedUpload.destination?.destination.experiment_id;
  return (
    <Alert variant="warning" size="lg" className="mt-4" data-testid="destination-unconfirmed">
      <AlertTitle className="mb-2">Ingestion finished without a reported binding</AlertTitle>
      <AlertDescription className="block">
        <p>
          The job reports {jobDetail.status} but no planned-unit binding. Open the experiment to
          check the unit before uploading again.
        </p>
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1">
          <Link to="/runs/$id" params={{ id: jobDetail.run_id }} className="font-medium underline">
            View run
          </Link>
          {experimentId ? (
            <Link
              to="/experiments/$id"
              params={{ id: experimentId }}
              className="font-medium underline"
            >
              Open experiment
            </Link>
          ) : null}
        </div>
      </AlertDescription>
    </Alert>
  );
}

export function UploadUnreportedAlert({ jobDetail }: { jobDetail: IngestionJobDetail }) {
  return (
    <Alert variant="warning" size="lg" className="mt-4" data-testid="upload-unreported">
      <AlertTitle className="mb-2">Ingestion finished without a reported result</AlertTitle>
      <AlertDescription className="block">
        <p>The job reports {jobDetail.status}. Check the run before uploading again.</p>
        <Link
          to="/runs/$id"
          params={{ id: jobDetail.run_id }}
          className="mt-3 inline-block font-medium underline"
        >
          View run
        </Link>
      </AlertDescription>
    </Alert>
  );
}
