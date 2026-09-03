'use client';

import { type RefObject, useLayoutEffect, useState } from 'react';
import { useIsMobile } from '@/hooks/use-mobile';

// Stores the boolean, not the width: a ResizeObserver reports every frame of a sidebar
// animation. A layout effect, so a table does not paint a column it is about to drop. A
// width of 0 is a box not laid out yet and leaves the viewport's answer standing.
export function useNarrowContainer(
  ref: RefObject<HTMLElement | null>,
  breakpoint: number
): boolean {
  const [narrow, setNarrow] = useState<boolean>();
  const viewportNarrow = useIsMobile();

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = (width: number) => {
      if (width > 0) setNarrow(width < breakpoint);
    };
    measure(element.clientWidth);
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width !== undefined) measure(width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, breakpoint]);

  return narrow ?? viewportNarrow;
}
