'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { logError } from '@/lib/error-utils';
import type { UploadDestinationAccepted } from '@/lib/validation/upload-destination.schema';
import {
  classifyDestinationUploadFailure,
  type DestinationUploadFailure,
  type DestinationUploadRequest,
  destinationFormData,
  sameDestinationRequest,
} from '../lib/upload-destination';

export interface DestinationUploadState {
  pending: DestinationUploadRequest | null;
  accepted: UploadDestinationAccepted | null;
  failure: DestinationUploadFailure | null;
  busy: boolean;
}

/**
 * Owns the exact request of one destination upload. While its outcome is unresolved the
 * only permitted send is a byte-identical replay under the same key; a changed request is
 * refused here, not only by the disabled form, so nothing can queue a second upload.
 */
export function useDestinationUpload({ onDenied }: { onDenied: () => void }) {
  const [pending, setPending] = useState<DestinationUploadRequest | null>(null);
  const [accepted, setAccepted] = useState<UploadDestinationAccepted | null>(null);
  const [failure, setFailure] = useState<DestinationUploadFailure | null>(null);
  const [busy, setBusy] = useState(false);
  // Refs, not the rendered state: two submits from one render see the same stale state, and
  // the second must be refused before either has settled.
  const retained = useRef<DestinationUploadRequest | null>(null);
  const inFlight = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      inFlight.current?.abort();
    };
  }, []);

  const retain = useCallback((request: DestinationUploadRequest | null) => {
    retained.current = request;
    setPending(request);
  }, []);

  // Only scope or authority loss may drop an unresolved request; the form never offers it.
  const discard = useCallback(() => {
    inFlight.current?.abort();
    inFlight.current = null;
    retain(null);
    setAccepted(null);
    setFailure(null);
    setBusy(false);
  }, [retain]);

  const send = useCallback(
    async (request: DestinationUploadRequest): Promise<UploadDestinationAccepted | null> => {
      if (inFlight.current) return null;
      const abort = new AbortController();
      inFlight.current = abort;
      retain(request);
      setAccepted(null);
      setFailure(null);
      setBusy(true);
      const superseded = () =>
        !mounted.current || abort.signal.aborted || inFlight.current !== abort;
      try {
        const receipt = await uploadAPI.toDestination(
          destinationFormData(request),
          request.key,
          request.etag,
          { signal: abort.signal }
        );
        if (superseded()) return null;
        retain(null);
        setAccepted(receipt);
        return receipt;
      } catch (error) {
        if (superseded()) return null;
        logError(error, { operation: 'uploadToDestination', fileName: request.file.name });
        const classified = classifyDestinationUploadFailure(error);
        if (classified.kind === 'denied') {
          retain(null);
          setFailure(null);
          onDenied();
          return null;
        }
        // Only an uncertain or busy outcome may be replayed with the same key; a decided
        // rejection has no receipt and needs a fresh request.
        if (classified.kind !== 'uncertain' && classified.kind !== 'busy') retain(null);
        setFailure(classified);
        return null;
      } finally {
        if (inFlight.current === abort) {
          inFlight.current = null;
          if (mounted.current) setBusy(false);
        }
      }
    },
    [onDenied, retain]
  );

  const submit = useCallback(
    (parts: Omit<DestinationUploadRequest, 'key'>): Promise<UploadDestinationAccepted | null> => {
      if (inFlight.current) return Promise.resolve(null);
      const current = retained.current;
      if (current) {
        return sameDestinationRequest(current, parts) ? send(current) : Promise.resolve(null);
      }
      return send({ ...parts, key: newIdempotencyKey() });
    },
    [send]
  );

  const retry = useCallback(
    () => (retained.current && !inFlight.current ? send(retained.current) : Promise.resolve(null)),
    [send]
  );

  return { pending, accepted, failure, busy, submit, retry, discard };
}
