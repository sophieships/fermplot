'use client';

import { useEffect, useMemo, useRef } from 'react';
import { newIdempotencyKey } from '@/lib/api/idempotency';

type RetainedCommand = { signature: string; key: string };
type CommandAttempt = RetainedCommand & { replay: boolean };

export function commandSignature(operation: string, body: unknown): string {
  return JSON.stringify([operation, body]);
}

/** Serializes command attempts and retains the key of an uncertain result for replay. */
export function useCommandReplay() {
  const retained = useRef<RetainedCommand | null>(null);
  const running = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  return useMemo(
    () => ({
      begin(signature: string): CommandAttempt | null {
        // State cannot exclude a second submit from the same render.
        if (running.current) return null;
        running.current = true;
        const replay = retained.current?.signature === signature ? retained.current : null;
        return { signature, key: replay?.key ?? newIdempotencyKey(), replay: replay !== null };
      },
      confirm(attempt: CommandAttempt) {
        // A different command's outcome does not resolve an earlier uncertain attempt.
        if (attempt.replay) retained.current = null;
      },
      retain(attempt: CommandAttempt) {
        retained.current = { signature: attempt.signature, key: attempt.key };
      },
      finish() {
        running.current = false;
      },
      reset() {
        retained.current = null;
      },
      isMounted: () => mounted.current,
    }),
    []
  );
}
