'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import type { UploadDestinationAccepted } from '@/lib/validation/upload-destination.schema';
import {
  classifyDestinationUploadFailure,
  type DestinationUploadFailure,
  type DestinationUploadRequest,
  destinationFormData,
  newIdempotencyKey,
  sameDestinationRequest,
} from '../lib/upload-destination';

export interface DestinationUploadState {
  pending: DestinationUploadRequest | null;
  accepted: UploadDestinationAccepted | null;
  failure: DestinationUploadFailure | null;
  busy: boolean;
}

/**
 * Owns the exact request of one destination upload. An uncertain outcome keeps it, key
 * included, so a retry is a byte-identical replay; a changed part always mints a new key.
 */
export function useDestinationUpload({ onDenied }: { onDenied: () => void }) {
  const [pending, setPending] = useState<DestinationUploadRequest | null>(null);
  const [accepted, setAccepted] = useState<UploadDestinationAccepted | null>(null);
  const [failure, setFailure] = useState<DestinationUploadFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  const discard = useCallback(() => {
    controller.current?.abort();
    setPending(null);
    setAccepted(null);
    setFailure(null);
    setBusy(false);
  }, []);

  const send = useCallback(
    async (request: DestinationUploadRequest): Promise<UploadDestinationAccepted | null> => {
      const abort = new AbortController();
      controller.current = abort;
      setPending(request);
      setAccepted(null);
      setFailure(null);
      setBusy(true);
      try {
        const receipt = await uploadAPI.toDestination(
          destinationFormData(request),
          request.key,
          request.etag,
          { signal: abort.signal }
        );
        if (!mounted.current || abort.signal.aborted) return null;
        setAccepted(receipt);
        setPending(null);
        return receipt;
      } catch (error) {
        if (!mounted.current || abort.signal.aborted) return null;
        logError(error, { operation: 'uploadToDestination', fileName: request.file.name });
        const classified = classifyDestinationUploadFailure(error);
        if (classified.kind === 'denied') {
          setPending(null);
          setFailure(null);
          onDenied();
          return null;
        }
        // Only an uncertain or busy outcome may be replayed with the same key; a decided
        // rejection has no receipt and needs a fresh request.
        if (classified.kind !== 'uncertain' && classified.kind !== 'busy') setPending(null);
        setFailure(classified);
        return null;
      } finally {
        if (mounted.current && controller.current === abort) setBusy(false);
      }
    },
    [onDenied]
  );

  const submit = useCallback(
    (parts: Omit<DestinationUploadRequest, 'key'>) => {
      const replay = pending && sameDestinationRequest(pending, parts) ? pending : null;
      return send(replay ?? { ...parts, key: newIdempotencyKey() });
    },
    [pending, send]
  );

  const retry = useCallback(
    () => (pending ? send(pending) : Promise.resolve(null)),
    [pending, send]
  );

  return { pending, accepted, failure, busy, submit, retry, discard };
}
