'use client';

import { type RefObject, useEffect, useState } from 'react';

/**
 * The content width of an element, kept current by a ResizeObserver — or `undefined`
 * until the first observation lands.
 *
 * `undefined` rather than 0 for the unmeasured state, so a caller can tell "not yet" from
 * "collapsed" and defer to something else — the viewport, usually — in the meantime. The
 * server and the hydrating client both see `undefined`, so a layout keyed off this hook
 * renders the same on both sides and only moves once the browser has measured.
 */
export function useContainerWidth(ref: RefObject<HTMLElement | null>): number | undefined {
  const [width, setWidth] = useState<number>();

  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver((entries) => {
      const measured = entries[0]?.contentRect.width;
      if (measured !== undefined) setWidth(measured);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);

  return width;
}
