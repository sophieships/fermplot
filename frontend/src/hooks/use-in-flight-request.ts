'use client';

import { useEffect, useRef } from 'react';

export function useInFlightRequest() {
  const inFlight = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      // The request in flight at unmount, which callers set after this effect ran.
      // eslint-disable-next-line react-hooks/exhaustive-deps
      inFlight.current?.abort();
    };
  }, []);
  return { inFlight, mounted };
}
