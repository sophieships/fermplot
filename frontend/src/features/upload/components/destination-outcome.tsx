'use client';

import { SHARED_REFUSALS } from '@/lib/api/problem';
import Link from 'next/link';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { IngestionJobDetail } from '@/lib/validation/ingestion.schema';
import type { BoundUploadDestination } from '@/lib/validation/upload-destination.schema';
import type { DestinationUploadFailure } from '../lib/upload-destination';

export function DestinationUploadFailureAlert({
  failure,
  busy,
  retained,
  onRetry,
  onReviewLatest,
}: {
  failure: DestinationUploadFailure;
  busy: boolean;
  retained: boolean;
  onRetry: () => void;
  onReviewLatest: () => void;
}) {
  if (failure.kind === 'precondition') {
    return (
      <Alert variant="warning" data-testid="destination-precondition">
        <AlertTitle>The experiment changed before this upload was queued</AlertTitle>
        <AlertDescription className="block space-y-2">
          <p>
            Nothing was uploaded and the planned unit is unchanged
            {failure.currentRevision ? (
              <>
                ; the experiment is now at record revision{' '}
                <span className="font-mono tabular-nums">{failure.currentRevision}</span>
              </>
            ) : null}
            . Load the latest context, review it, then upload again. Your file and choices are kept.
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onReviewLatest}
            disabled={busy}
          >
            Load latest context
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  if (failure.kind === 'uncertain' || failure.kind === 'busy') {
    return (
      <Alert variant="warning" data-testid="destination-uncertain">
        <AlertTitle>
          {failure.kind === 'busy'
            ? 'The experiment is busy'
            : 'It is not known whether this file was accepted'}
        </AlertTitle>
        <AlertDescription className="block space-y-2">
          <p>
            {failure.kind === 'busy'
              ? SHARED_REFUSALS.command_busy
              : failure.reason === 'response'
                ? 'The server answered, but the answer could not be read.'
                : 'The connection dropped before an answer arrived.'}{' '}
            Retrying sends exactly the same file and destination again, and the server answers with
            the original acceptance if it already has this upload. The file and its destination stay
            locked until that is resolved.
          </p>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <Button type="button" size="sm" onClick={onRetry} disabled={busy || !retained}>
              {busy ? 'Retrying…' : 'Retry the same upload'}
            </Button>
            <a href="#recent-uploads" className="text-sm font-medium underline underline-offset-4">
              Check Recent uploads
            </a>
            <Link href="/data-library" className="text-sm font-medium underline underline-offset-4">
              Open data library
            </Link>
          </div>
        </AlertDescription>
      </Alert>
    );
  }
  if (failure.kind !== 'rejected') return null;
  return (
    <Alert variant="error" data-testid="destination-rejected">
      <AlertTitle>The upload was not queued</AlertTitle>
      <AlertDescription className="block space-y-2">
        <p>{failure.message} The planned unit is unchanged.</p>
        <Button type="button" variant="outline" size="sm" onClick={onReviewLatest} disabled={busy}>
          Refresh context
        </Button>
      </AlertDescription>
    </Alert>
  );
}

export function DestinationBoundAlert({
  job,
  destination,
  studyName,
  unitLabel,
  children,
}: {
  job: IngestionJobDetail;
  destination: BoundUploadDestination;
  studyName: string;
  unitLabel: string;
  children?: React.ReactNode;
}) {
  return (
    <Alert variant="success" className="mt-4 p-4" data-testid="destination-bound">
      <AlertTitle className="mb-2">File ingested into its planned unit</AlertTitle>
      <AlertDescription className="block text-xs">
        <p>
          {job.result?.filename ?? job.filename} is now a run in {unitLabel} of {studyName}.
        </p>
        <p className="mt-1 text-current/80">
          Experiment revision{' '}
          <span className="font-mono tabular-nums">{destination.record_revision}</span>.
        </p>
        {children}
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1">
          <Link href={`/runs/${job.run_id}`} className="font-medium underline">
            View run
          </Link>
          <Link
            href={`/experiments/${destination.experiment_id}`}
            className="font-medium underline"
          >
            Open experiment
          </Link>
        </div>
      </AlertDescription>
    </Alert>
  );
}
