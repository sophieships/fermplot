'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { plannedUnitLabel } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import type { FileKind } from '@/lib/validation/file-upload.schema';
import type { UploadDestinationAccepted } from '@/lib/validation/upload-destination.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { DestinationSelection } from '../components/upload-destination-picker';
import { destinationContextBlock } from '../components/upload-destination-review';
import { useDestinationContext } from './use-destination-context';
import { useDestinationUpload } from './use-destination-upload';
import type { DestinationPlace, useUploadIngestion } from './use-upload-ingestion';

/**
 * `retained`: the session held the planned-unit upload operation at its last verified read,
 * so the destination controls stay mounted through a transient refresh. `verified`: the
 * current read grants it, which is what a submit needs.
 */
export interface DestinationAccess {
  retained: boolean;
  verified: boolean;
  reason: string | null;
}

type DestinationMode = 'run' | 'unit';

const NO_DESTINATION: DestinationSelection = { experimentId: null, unitId: null };

function isDeniedRead(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'status' in error &&
    [401, 403, 404].includes(Number((error as { status: unknown }).status))
  );
}

export function useDestinationUploadSection({
  scopeKey,
  destinationAccess,
  initialDestination,
  fileKind,
  selectedTimezone,
  ingestion,
  setSelectedFiles,
  setUploadMessage,
  onUploadQueued,
}: {
  scopeKey: string;
  destinationAccess?: DestinationAccess;
  initialDestination: DestinationSelection | null;
  fileKind: FileKind;
  selectedTimezone: string;
  ingestion: ReturnType<typeof useUploadIngestion>;
  setSelectedFiles: (files: File[]) => void;
  setUploadMessage: (message: string | null) => void;
  onUploadQueued?: (filename: string) => void;
}) {
  const {
    setBackendResponse,
    setBoundDestination,
    setAcceptedUpload,
    setJobDetail,
    setPollError,
    acceptedScope,
  } = ingestion;
  const onUploadQueuedRef = useRef(onUploadQueued);
  onUploadQueuedRef.current = onUploadQueued;
  const [destinationMode, setDestinationMode] = useState<DestinationMode>(
    initialDestination ? 'unit' : 'run'
  );
  const [destination, setDestination] = useState<DestinationSelection>(
    initialDestination ?? NO_DESTINATION
  );
  // Names of the reviewed study and unit at send time, so a later replay or the outcome
  // panel does not depend on a context read that may have moved on.
  const destinationPlace = useRef<DestinationPlace | null>(null);
  const queryClient = useQueryClient();
  const { scopeKey: sessionScope } = useCurrentUser();
  const destinationRetained = destinationAccess?.retained ?? false;
  const destinationActive = destinationRetained && destinationMode === 'unit';
  // The picker's private reads and the pending request go together: a workspace or authority
  // change must not leave either behind. The chosen files are the user's own and stay.
  const clearDestination = useCallback(() => {
    setDestination(NO_DESTINATION);
    setDestinationMode('run');
    void queryClient.resetQueries({ queryKey: ['upload-destination', sessionScope] });
    void queryClient.resetQueries({ queryKey: ['experiments', sessionScope] });
  }, [queryClient, sessionScope]);
  const destinationUpload = useDestinationUpload({ onDenied: clearDestination });
  const discardDestinationUpload = destinationUpload.discard;
  const contextQuery = useDestinationContext(
    destination.experimentId,
    destination.unitId,
    destinationActive
  );
  const context = contextQuery.data;
  const contextRefetch = contextQuery.refetch;
  const contextDenied =
    contextQuery.error !== null &&
    destinationActive &&
    !context &&
    isDeniedRead(contextQuery.error);
  useEffect(() => {
    if (contextDenied) {
      discardDestinationUpload();
      clearDestination();
    }
  }, [clearDestination, contextDenied, discardDestinationUpload]);
  useEffect(() => {
    if (!destinationRetained) {
      discardDestinationUpload();
      setDestination(NO_DESTINATION);
      setDestinationMode('run');
    }
  }, [destinationRetained, discardDestinationUpload]);
  const previousScope = useRef(scopeKey);
  useEffect(() => {
    if (previousScope.current === scopeKey) return;
    previousScope.current = scopeKey;
    discardDestinationUpload();
    setDestination(NO_DESTINATION);
    setDestinationMode('run');
    setBoundDestination(null);
  }, [discardDestinationUpload, scopeKey, setBoundDestination]);

  async function uploadToDestination(file: File): Promise<void> {
    if (!destinationAccess?.verified) {
      setUploadMessage(destinationAccess?.reason ?? 'Planned-unit uploads are unavailable.');
      return;
    }
    if (!context || !destination.experimentId || !destination.unitId) {
      setUploadMessage('Load the destination context before uploading.');
      return;
    }
    const block = destinationContextBlock(context);
    if (block) {
      setUploadMessage(block);
      return;
    }
    setUploadMessage(null);
    setBackendResponse(null);
    setBoundDestination(null);
    setAcceptedUpload(null);
    setJobDetail(null);
    setPollError(null);
    destinationPlace.current = {
      studyName: experimentDisplayName(context.experiment),
      unitLabel: plannedUnitLabel(context.unit),
    };
    const receipt = await destinationUpload.submit({
      file,
      fileKind,
      timezone: selectedTimezone,
      destination: { experiment_id: destination.experimentId, unit_id: destination.unitId },
      etag: context.etag,
    });
    if (!receipt) return;
    setSelectedFiles([]);
    acceptedScope.current = scopeKey;
    setAcceptedUpload({
      job_id: receipt.job_id,
      filename: file.name,
      status: 'pending',
      run: null,
      destination: receipt,
      place: destinationPlace.current,
    });
    onUploadQueuedRef.current?.(file.name);
  }

  function afterRetry(receipt: UploadDestinationAccepted | null): void {
    if (!receipt || !destinationUpload.pending) return;
    setSelectedFiles([]);
    acceptedScope.current = scopeKey;
    setAcceptedUpload({
      job_id: receipt.job_id,
      filename: destinationUpload.pending.file.name,
      status: 'pending',
      run: null,
      destination: receipt,
      place: destinationPlace.current,
    });
    setJobDetail(null);
    setPollError(null);
    onUploadQueuedRef.current?.(destinationUpload.pending.file.name);
  }

  // An unresolved destination attempt may already be queued server-side; editing any request
  // part before it is retried or discarded would make a second, different upload.
  const destinationLocked = destinationUpload.busy || destinationUpload.pending !== null;
  const destinationReady =
    destinationActive &&
    Boolean(context) &&
    !contextQuery.isFetching &&
    Boolean(destinationAccess?.verified) &&
    (context ? destinationContextBlock(context) === null : false);

  return {
    destinationRetained,
    destinationActive,
    destinationLocked,
    destinationReady,
    destinationMode,
    setDestinationMode,
    destination,
    setDestination,
    context,
    contextQuery,
    contextRefetch,
    clearDestination,
    destinationUpload,
    uploadToDestination,
    afterRetry,
    clearUnit: () => setDestination((current) => ({ ...current, unitId: null })),
  };
}
