'use client';

import { type RefObject, useLayoutEffect, useState } from 'react';
import { useIsMobile } from '@/hooks/use-mobile';

/**
 * Whether the element behind `ref` is narrower than `breakpoint` — the container's own
 * answer, with the viewport's standing in until the container has been measured.
 *
 * The state is the answer, not the width: a ResizeObserver reports every frame of a
 * sidebar animation or a window drag, and a component that stored the number would render
 * on each of them to reach a boolean that flips once, if at all. Storing the boolean lets
 * React's bail-out on an unchanged state absorb the rest.
 *
 * Measured in a layout effect, before the first paint, so a table does not paint a column
 * it is about to drop. A width of 0 is a container that is collapsed or not laid out yet,
 * not one with no room, and leaves the viewport's answer standing.
 */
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
