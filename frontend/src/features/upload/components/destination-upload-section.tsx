'use client';

import type {
  DestinationAccess,
  useDestinationUploadSection,
} from '../hooks/use-destination-upload-section';
import { DestinationUploadFailureAlert } from './destination-outcome';
import { UploadDestinationPicker } from './upload-destination-picker';
import { UploadDestinationReview } from './upload-destination-review';

export function DestinationUploadSection({
  destinationState,
  destinationAccess,
  isUploading,
  setUploadMessage,
}: {
  destinationState: ReturnType<typeof useDestinationUploadSection>;
  destinationAccess?: DestinationAccess;
  isUploading: boolean;
  setUploadMessage: (message: string | null) => void;
}) {
  const {
    destinationRetained,
    destinationActive,
    destinationLocked,
    destinationMode,
    setDestinationMode,
    destination,
    setDestination,
    context,
    contextQuery,
    contextRefetch,
    clearDestination,
    destinationUpload,
    afterRetry,
  } = destinationState;
  if (!destinationRetained || isUploading) return null;
  return (
    <fieldset className="mt-6 space-y-3" data-testid="upload-destination">
      <legend className="text-sm font-medium">Destination</legend>
      <div className="space-y-1.5">
        {(
          [
            ['run', 'A new run on its own'],
            ['unit', 'A new run bound to a planned unit in an experiment'],
          ] as const
        ).map(([mode, label]) => (
          <label key={mode} className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="upload-destination-mode"
              className="accent-primary"
              value={mode}
              checked={destinationMode === mode}
              disabled={destinationLocked}
              onChange={() => {
                setDestinationMode(mode);
                setUploadMessage(null);
              }}
            />
            {label}
          </label>
        ))}
      </div>
      {destinationActive && (
        <div className="space-y-4">
          <UploadDestinationPicker
            selection={destination}
            disabled={destinationLocked}
            onChange={(next) => {
              setDestination(next);
              setUploadMessage(null);
            }}
            onDenied={clearDestination}
          />
          {destination.experimentId && destination.unitId ? (
            <UploadDestinationReview
              context={context}
              loading={contextQuery.isPending}
              error={contextQuery.error}
              fetching={contextQuery.isFetching}
              onRefresh={() => void contextRefetch()}
            />
          ) : null}
          {destinationAccess && !destinationAccess.verified && destinationAccess.reason ? (
            <p role="status" className="text-muted-foreground text-sm">
              {destinationAccess.reason}
            </p>
          ) : null}
          {destinationUpload.failure ? (
            <DestinationUploadFailureAlert
              failure={destinationUpload.failure}
              busy={destinationUpload.busy || contextQuery.isFetching}
              retained={destinationUpload.pending !== null}
              onRetry={() => void destinationUpload.retry().then(afterRetry)}
              onReviewLatest={() => void contextRefetch()}
            />
          ) : null}
        </div>
      )}
    </fieldset>
  );
}
