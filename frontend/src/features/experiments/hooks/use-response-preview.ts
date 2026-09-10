'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { responsePreviewAPI } from '@/lib/api/endpoints/response-preview';
import { isAPIError } from '@/lib/api/errors';
import type { ScientificSpecV1 } from '@/lib/validation/experiment-responses.schema';
import {
  PREVIEW_TOTAL_SECONDS,
  PreviewRefusalSchema,
  type ResponsePreview,
} from '@/lib/validation/response-preview.schema';
import { isExperimentAccessError } from '../lib/experiment-utils';
import { PREVIEW_CANCELLED, previewRefusal, type PreviewRefusal } from '../lib/preview-display';

const PREVIEW_TICK_MS = 100;

/** The draft and run one preview belongs to; a preview outlives none of them. */
export type PreviewRequest = { key: string; runId: string; spec: ScientificSpecV1 };

/**
 * One preview at a time for the whole editor. The result is ephemeral: nothing is cached across
 * renders, the request is aborted on unmount, and `discard` drops a result whose draft moved on.
 */
export function useResponsePreview({
  experimentId,
  onDenied,
}: {
  experimentId: string;
  onDenied: () => void;
}) {
  const [request, setRequest] = useState<PreviewRequest | null>(null);
  const [preview, setPreview] = useState<ResponsePreview | null>(null);
  const [refusal, setRefusal] = useState<PreviewRefusal | null>(null);
  const [busy, setBusy] = useState(false);
  const [elapsedMs, setElapsedMs] = useState(0);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!busy) return;
    const startedAt = Date.now();
    const ticker = setInterval(
      () => setElapsedMs(Math.min(Date.now() - startedAt, PREVIEW_TOTAL_SECONDS * 1000)),
      PREVIEW_TICK_MS
    );
    return () => clearInterval(ticker);
  }, [busy]);

  const discard = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setRequest(null);
    setPreview(null);
    setRefusal(null);
    setBusy(false);
    setElapsedMs(0);
  }, []);

  // The abort ends the request the server is still holding open, and the editor is released
  // here rather than when the rejection lands, so the cancelled notice never appears beside a
  // reading that is still counting.
  const cancel = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setBusy(false);
    setRefusal({ text: PREVIEW_CANCELLED, reload: false });
  }, []);

  const start = useCallback(
    async (next: PreviewRequest) => {
      if (controller.current) return;
      const attempt = new AbortController();
      controller.current = attempt;
      setRequest(next);
      setPreview(null);
      setRefusal(null);
      setElapsedMs(0);
      setBusy(true);
      try {
        const result = await responsePreviewAPI.preview(
          experimentId,
          { run_id: next.runId, spec: next.spec },
          { signal: attempt.signal }
        );
        if (!mounted.current || attempt.signal.aborted) return;
        setPreview(result);
      } catch (failure) {
        if (!mounted.current || attempt.signal.aborted) return;
        if (isExperimentAccessError(failure)) {
          discard();
          onDenied();
          return;
        }
        const status = isAPIError(failure) ? failure.status : 0;
        const parsed = isAPIError(failure) ? PreviewRefusalSchema.safeParse(failure.body) : null;
        setRefusal(previewRefusal(status, parsed?.success ? parsed.data.detail : null));
      } finally {
        if (controller.current === attempt) {
          controller.current = null;
          if (mounted.current) setBusy(false);
        }
      }
    },
    [discard, experimentId, onDenied]
  );

  return { request, preview, refusal, busy, elapsedMs, start, cancel, discard };
}

export type ResponsePreviewState = ReturnType<typeof useResponsePreview>;
