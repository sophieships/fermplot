'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { screeningImportsAPI } from '@/lib/api/endpoints/screening-imports';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import type { ScreeningBatch, ScreeningPreview } from '@/lib/validation/screening.schema';
import { useScreeningResult } from './use-screening-batch';
import {
  classifyScreeningFailure,
  commitBody,
  commitBlock,
  previewFormData,
  type ScreeningFailure,
  type ScreeningPreviewRequest,
} from '../lib/screening-import';

/**
 * Owns one reviewed import: the preview the server returned, and the single commit admitted
 * from it. While a commit's outcome is unresolved the only send this allows is the same batch
 * under the same key, so an uncertain response can never queue a second publication.
 */
export function useScreeningImport(experimentId: string, { onDenied }: { onDenied: () => void }) {
  const [preview, setPreview] = useState<ScreeningPreview | null>(null);
  const [pending, setPending] = useState<{ batchId: string; key: string } | null>(null);
  const [accepted, setAccepted] = useState<ScreeningBatch | null>(null);
  useScreeningResult(accepted?.id ?? null, accepted?.state === 'published');
  const [failure, setFailure] = useState<ScreeningFailure | null>(null);
  const [busy, setBusy] = useState(false);
  // A ref, not the rendered state: two submits from one render see the same stale state, and
  // the second must be refused before the first has settled.
  const retained = useRef<{ batchId: string; key: string } | null>(null);
  const inFlight = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      inFlight.current?.abort();
    };
  }, []);

  const deny = useCallback(() => {
    inFlight.current?.abort();
    inFlight.current = null;
    retained.current = null;
    setPending(null);
    setPreview(null);
    setAccepted(null);
    setBusy(false);
    onDenied();
  }, [onDenied]);

  const discardPreview = useCallback(() => {
    if (retained.current !== null) return;
    setPreview(null);
    setAccepted(null);
    setFailure(null);
  }, []);

  const runPreview = useCallback(
    async (request: ScreeningPreviewRequest): Promise<ScreeningPreview | null> => {
      if (retained.current !== null || busy) return null;
      const controller = new AbortController();
      inFlight.current = controller;
      setBusy(true);
      setFailure(null);
      setAccepted(null);
      try {
        const value = await screeningImportsAPI.preview(experimentId, previewFormData(request), {
          signal: controller.signal,
        });
        if (!mounted.current) return null;
        setPreview(value);
        return value;
      } catch (error) {
        if (!mounted.current) return null;
        const classified = classifyScreeningFailure(error);
        setFailure(classified);
        if (classified.kind === 'denied') deny();
        return null;
      } finally {
        inFlight.current = null;
        if (mounted.current) setBusy(false);
      }
    },
    [busy, deny, experimentId]
  );

  const commit = useCallback(async (): Promise<ScreeningBatch | null> => {
    if (busy || preview === null || preview.batch_id === null) return null;
    if (retained.current === null && commitBlock(preview, Date.now()) !== null) return null;
    const request = retained.current ?? {
      batchId: preview.batch_id,
      key: newIdempotencyKey(),
    };
    if (retained.current === null) {
      retained.current = request;
      setPending(request);
    }
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    setFailure(null);
    try {
      const batch = await screeningImportsAPI.commit(
        request.batchId,
        commitBody(preview),
        request.key,
        { signal: controller.signal }
      );
      if (!mounted.current) return null;
      retained.current = null;
      setPending(null);
      setAccepted(batch);
      return batch;
    } catch (error) {
      if (!mounted.current) return null;
      const classified = classifyScreeningFailure(error);
      if (classified.kind === 'denied') {
        setFailure(classified);
        deny();
        return null;
      }
      // A decided refusal ends this attempt; an uncertain one keeps the key, because the
      // server may already hold the receipt this request produced.
      if (classified.kind !== 'uncertain') {
        retained.current = null;
        setPending(null);
      }
      setFailure(classified);
      return null;
    } finally {
      inFlight.current = null;
      if (mounted.current) setBusy(false);
    }
  }, [busy, deny, preview]);

  return { preview, pending, accepted, failure, busy, runPreview, commit, discardPreview };
}
