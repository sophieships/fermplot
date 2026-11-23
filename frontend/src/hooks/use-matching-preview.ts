'use client';

import { useCallback, useEffect, useState } from 'react';
import { sortedJson } from '@/lib/sorted-json';
import { useInFlightRequest } from './use-in-flight-request';

type Requested = { owner: string; signature: string };

/**
 * One preview request at a time. `owner` names the form that asked, for a request several
 * forms share. `prepare` turns a refusal into a result rather than throwing.
 */
export function usePreviewRequest<Input, Result>(
  prepare: (input: Input, signal: AbortSignal) => Promise<Result>
) {
  const { inFlight } = useInFlightRequest();
  const [pending, setPending] = useState<Requested | null>(null);
  const [prepared, setPrepared] = useState<{ requested: Requested; result: Result } | null>(null);

  const discard = useCallback(() => {
    inFlight.current?.abort();
    inFlight.current = null;
    setPending(null);
    setPrepared(null);
  }, [inFlight]);

  const run = useCallback(
    async (input: Input, owner = '') => {
      inFlight.current?.abort();
      const attempt = new AbortController();
      inFlight.current = attempt;
      const requested = { owner, signature: sortedJson(input) };
      setPending(requested);
      setPrepared(null);
      try {
        const result = await prepare(input, attempt.signal);
        if (inFlight.current === attempt) setPrepared({ requested, result });
      } finally {
        if (inFlight.current === attempt) {
          inFlight.current = null;
          setPending(null);
        }
      }
    },
    [inFlight, prepare]
  );

  // The abort ends a request the server may still hold open, and `result` stands in for its
  // answer at once rather than when the rejection lands.
  const cancel = useCallback(
    (result: Result) => {
      if (!inFlight.current || !pending) return;
      inFlight.current.abort();
      inFlight.current = null;
      setPrepared({ requested: pending, result });
      setPending(null);
    },
    [inFlight, pending]
  );

  return {
    requested: pending ?? prepared?.requested ?? null,
    result: prepared?.result ?? null,
    busy: pending !== null,
    run,
    cancel,
    discard,
  };
}

export type PreviewRequest<Input, Result> = ReturnType<typeof usePreviewRequest<Input, Result>>;

/**
 * What a preview request shows the form `owner` while that form holds `current`. An edit
 * drops the shown result and ignores the answer to a request still in flight, so a preview
 * never describes other inputs than the form holds. Another form's request shows nothing here
 * and is left alone.
 */
export function useWhileCurrent<Input, Result>(
  request: PreviewRequest<Input, Result>,
  current: Input | null,
  owner = ''
) {
  const { requested, discard } = request;
  const mine = requested?.owner === owner;
  const stale = mine && requested.signature !== (current === null ? null : sortedJson(current));

  useEffect(() => {
    if (stale) discard();
  }, [discard, stale]);

  const showing = mine && !stale;
  return { result: showing ? request.result : null, busy: showing && request.busy };
}

/** One form's preview, shown only while `current` is the input it was prepared from. */
export function useMatchingPreview<Input, Result>(
  current: Input | null,
  prepare: (input: Input, signal: AbortSignal) => Promise<Result>
) {
  const request = usePreviewRequest(prepare);
  return { ...useWhileCurrent(request, current), run: request.run, discard: request.discard };
}
