'use client';

import { useCallback, useEffect, useState } from 'react';
import { useInFlightRequest } from './use-in-flight-request';

type Prepared<Result> = { signature: string; result: Result };

function signatureOf(input: unknown): string {
  return JSON.stringify(input);
}

/**
 * One preview at a time, shown only while `current` is the input it was prepared from. An
 * edit drops the shown result and ignores the answer to a request still in flight, so a
 * preview never describes other inputs than the form holds. `prepare` turns a refusal into a
 * result rather than throwing.
 */
export function useMatchingPreview<Input, Result>(
  current: Input | null,
  prepare: (input: Input, signal: AbortSignal) => Promise<Result>
) {
  const { inFlight } = useInFlightRequest();
  const [pending, setPending] = useState<string | null>(null);
  const [prepared, setPrepared] = useState<Prepared<Result> | null>(null);

  const discard = useCallback(() => {
    inFlight.current?.abort();
    inFlight.current = null;
    setPending(null);
    setPrepared(null);
  }, [inFlight]);

  const run = useCallback(
    async (input: Input) => {
      inFlight.current?.abort();
      const attempt = new AbortController();
      inFlight.current = attempt;
      const signature = signatureOf(input);
      setPending(signature);
      setPrepared(null);
      try {
        const result = await prepare(input, attempt.signal);
        if (inFlight.current === attempt) setPrepared({ signature, result });
      } finally {
        if (inFlight.current === attempt) {
          inFlight.current = null;
          setPending(null);
        }
      }
    },
    [inFlight, prepare]
  );

  const signature = current === null ? null : signatureOf(current);
  const stale =
    (pending !== null && pending !== signature) ||
    (prepared !== null && prepared.signature !== signature);

  useEffect(() => {
    if (stale) discard();
  }, [discard, stale]);

  return {
    result: stale ? null : (prepared?.result ?? null),
    busy: !stale && pending !== null,
    run,
    discard,
  };
}
