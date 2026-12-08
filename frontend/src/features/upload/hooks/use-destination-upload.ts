'use client';

import { useCallback, useRef, useState } from 'react';
import { useCommandReplay } from '@/hooks/use-command-replay';
import { useInFlightRequest } from '@/hooks/use-in-flight-request';
import type { UploadDestinationAccepted } from '@/lib/api/endpoints/upload';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import {
  classifyDestinationUploadFailure,
  type DestinationUploadFailure,
  type DestinationUploadRequest,
  destinationFormData,
  destinationSignature,
} from '../lib/upload-destination';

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
  // A ref, not the rendered state: two submits from one render see the same stale state, and
  // the second must be refused before either has settled.
  const retained = useRef<DestinationUploadRequest | null>(null);
  const { inFlight, mounted } = useInFlightRequest();
  const replay = useCommandReplay({ independentAttempts: true });

  const retain = useCallback((request: DestinationUploadRequest | null) => {
    retained.current = request;
    setPending(request);
  }, []);

  // Only scope or authority loss may drop an unresolved request; the form never offers it.
  const discard = useCallback(() => {
    inFlight.current?.abort();
    inFlight.current = null;
    // The aborted attempt no longer owns `inFlight`, so its `finally` will not release it.
    replay.finish();
    replay.reset();
    retain(null);
    setAccepted(null);
    setFailure(null);
    setBusy(false);
  }, [inFlight, replay, retain]);

  const send = useCallback(
    async (
      parts: Omit<DestinationUploadRequest, 'key'>
    ): Promise<UploadDestinationAccepted | null> => {
      const attempt = replay.begin(destinationSignature(parts));
      if (!attempt) return null;
      const request = { ...parts, key: attempt.key };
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
        replay.confirm(attempt);
        retain(null);
        setAccepted(receipt);
        return receipt;
      } catch (error) {
        if (superseded()) return null;
        logError(error, { operation: 'uploadToDestination', fileName: request.file.name });
        const classified = classifyDestinationUploadFailure(error);
        // Only an uncertain or busy outcome may be replayed with the same key; a decided
        // rejection has no receipt and needs a fresh request.
        if (classified.kind === 'uncertain' || classified.kind === 'busy') {
          replay.retain(attempt);
        } else {
          replay.reset();
          retain(null);
        }
        if (classified.kind === 'denied') {
          setFailure(null);
          onDenied();
          return null;
        }
        setFailure(classified);
        return null;
      } finally {
        if (inFlight.current === abort) {
          inFlight.current = null;
          replay.finish();
          if (mounted.current) setBusy(false);
        }
      }
    },
    [inFlight, mounted, onDenied, replay, retain]
  );

  const submit = useCallback(
    (parts: Omit<DestinationUploadRequest, 'key'>): Promise<UploadDestinationAccepted | null> => {
      const current = retained.current;
      if (current && destinationSignature(current) !== destinationSignature(parts)) {
        return Promise.resolve(null);
      }
      return send(parts);
    },
    [send]
  );

  const retry = useCallback(
    () => (retained.current ? send(retained.current) : Promise.resolve(null)),
    [send]
  );

  return { pending, accepted, failure, busy, submit, retry, discard };
}
