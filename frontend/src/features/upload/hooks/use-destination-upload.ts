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
 * Owns the exact request of one destination upload. While its outcome is unresolved the
 * only permitted send is a byte-identical replay under the same key; a changed request is
 * refused here, not only by the disabled form, so nothing can queue a second upload.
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

  // Only scope or authority loss may drop an unresolved request; the form never offers it.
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
    (parts: Omit<DestinationUploadRequest, 'key'>): Promise<UploadDestinationAccepted | null> => {
      if (busy) return Promise.resolve(null);
      if (pending) {
        return sameDestinationRequest(pending, parts) ? send(pending) : Promise.resolve(null);
      }
      return send({ ...parts, key: newIdempotencyKey() });
    },
    [busy, pending, send]
  );

  const retry = useCallback(
    () => (pending && !busy ? send(pending) : Promise.resolve(null)),
    [busy, pending, send]
  );

  return { pending, accepted, failure, busy, submit, retry, discard };
}
