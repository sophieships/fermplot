'use client';

import { useCallback, useEffect, useState } from 'react';
import { usePreviewRequest } from '@/hooks/use-matching-preview';
import {
  type ResponsePreview,
  type ResponsePreviewRequest,
  responsePreviewAPI,
} from '@/lib/api/endpoints/response-preview';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import {
  type BalancePreviewResult,
  BalancePreviewResultSchema,
} from '@/lib/validation/balance-preview-result.schema';
import {
  PREVIEW_TOTAL_SECONDS,
  PreviewRefusalSchema,
} from '@/lib/validation/response-preview.schema';
import { PREVIEW_CANCELLED, type PreviewRefusal, previewRefusal } from '../lib/preview-display';

const PREVIEW_TICK_MS = 100;

/** The run and specification one preview is prepared from. */
export type PreviewInput = { runId: string; spec: ResponsePreviewRequest['spec'] };

type PreviewOutcome = {
  preview:
    | ResponsePreview
    | { kind: 'balance_response_preview'; result: BalancePreviewResult }
    | null;
  refusal: PreviewRefusal | null;
};

const NOTHING: PreviewOutcome = { preview: null, refusal: null };

/**
 * One preview at a time for the whole editor, owned by the draft that asked for it. The
 * result is ephemeral: nothing is cached across renders and the request is aborted on unmount.
 */
export function useResponsePreview({
  experimentId,
  onDenied,
}: {
  experimentId: string;
  onDenied: () => void;
}) {
  const prepare = useCallback(
    async (input: PreviewInput, signal: AbortSignal): Promise<PreviewOutcome> => {
      try {
        const preview = await responsePreviewAPI.preview(
          experimentId,
          { run_id: input.runId, spec: input.spec },
          { signal }
        );
        if (preview.kind === 'balance_response_preview')
          return {
            preview: {
              kind: preview.kind,
              result: BalancePreviewResultSchema.parse(preview.result),
            },
            refusal: null,
          };
        return { preview, refusal: null };
      } catch (failure) {
        if (signal.aborted) return NOTHING;
        if (isAccessRefusal(failure)) {
          onDenied();
          return NOTHING;
        }
        const status = isAPIError(failure) ? failure.status : 0;
        const detail = isAPIError(failure)
          ? problemDetail(failure.body, PreviewRefusalSchema.shape.detail)
          : null;
        return { preview: null, refusal: previewRefusal(status, detail) };
      }
    },
    [experimentId, onDenied]
  );
  const request = usePreviewRequest(prepare);
  const [elapsedMs, setElapsedMs] = useState(0);
  const busy = request.busy;

  useEffect(() => {
    if (!busy) return;
    const startedAt = Date.now();
    const ticker = setInterval(
      () => setElapsedMs(Math.min(Date.now() - startedAt, PREVIEW_TOTAL_SECONDS * 1000)),
      PREVIEW_TICK_MS
    );
    return () => {
      clearInterval(ticker);
      setElapsedMs(0);
    };
  }, [busy]);

  const cancelRequest = request.cancel;
  const cancel = useCallback(
    () => cancelRequest({ preview: null, refusal: { text: PREVIEW_CANCELLED, reload: false } }),
    [cancelRequest]
  );

  return { request, elapsedMs, cancel };
}

export type ResponsePreviewState = ReturnType<typeof useResponsePreview>;
