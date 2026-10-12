'use client';

import { useCallback, useRef } from 'react';

export const FAST_POLL_MS = 2_000;
export const SLOW_POLL_MS = 10_000;
export const SLOW_POLL_AFTER_MS = 30_000;

/** Polls only while a job can still change, and only in a visible tab. */
export function useActivePollInterval() {
  const activeSince = useRef<number | null>(null);
  return useCallback((active: boolean) => {
    if (!active) {
      activeSince.current = null;
      return false as const;
    }
    activeSince.current ??= Date.now();
    return Date.now() - activeSince.current >= SLOW_POLL_AFTER_MS ? SLOW_POLL_MS : FAST_POLL_MS;
  }, []);
}
