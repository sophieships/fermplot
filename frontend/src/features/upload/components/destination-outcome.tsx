'use client';

import Link from 'next/link';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { IngestionJobDetail } from '@/lib/validation/ingestion.schema';
import type { BoundUploadDestination } from '@/lib/validation/upload-destination.schema';
import type { DestinationUploadFailure } from '../lib/upload-destination';

/** Recovery for a destination upload the server did not queue. */
export function DestinationUploadFailureAlert({
  failure,
  busy,
  retained,
  onRetry,
  onDiscard,
  onReviewLatest,
}: {
  failure: DestinationUploadFailure;
  busy: boolean;
  retained: boolean;
  onRetry: () => void;
  onDiscard: () => void;
  onReviewLatest: () => void;
}) {
  if (failure.kind === 'precondition') {
    return (
      <Alert variant="warning" data-testid="destination-precondition">
        <AlertTitle>The study changed before this upload was queued</AlertTitle>
        <AlertDescription className="block space-y-2">
          <p>
            Nothing was uploaded and the planned unit is unchanged
            {failure.currentRevision ? (
              <>
                ; the study is now at record revision{' '}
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
          {failure.kind === 'busy' ? 'The study is busy' : 'The upload outcome is unknown'}
        </AlertTitle>
        <AlertDescription className="block space-y-2">
          <p>
            {failure.kind === 'busy'
              ? 'Another change to this study is being saved. Retry in a moment; the server answers the original receipt if this upload was already queued.'
              : 'The connection failed before an answer arrived. Retrying sends the identical request, and the server answers the original receipt if it already queued this upload.'}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" onClick={onRetry} disabled={busy || !retained}>
              {busy ? 'Retrying…' : 'Retry the same upload'}
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={onDiscard} disabled={busy}>
              Discard this attempt
            </Button>
          </div>
          <p className="text-xs">
            Discarding does not cancel a queued upload; Recent uploads shows whatever the server
            accepted.
          </p>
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
  children,
}: {
  job: IngestionJobDetail;
  destination: BoundUploadDestination;
  children?: React.ReactNode;
}) {
  return (
    <Alert variant="success" className="mt-4 p-4" data-testid="destination-bound">
      <AlertTitle className="mb-2">Run bound to its planned unit</AlertTitle>
      <AlertDescription className="block text-xs">
        <p>
          {job.result?.filename ?? job.filename} was ingested and its new run now occupies the
          planned unit. The study is at record revision{' '}
          <span className="font-mono tabular-nums">{destination.record_revision}</span>, context
          revision <span className="font-mono tabular-nums">{destination.context_revision}</span>.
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
            Open study
          </Link>
        </div>
      </AlertDescription>
    </Alert>
  );
}
