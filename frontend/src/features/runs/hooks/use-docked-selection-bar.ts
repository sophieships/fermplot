'use client';

import { type RefObject, useLayoutEffect, useState } from 'react';

// Corrected in a layout effect, before the frame paints. Docked, the bar wraps to the
// column and keeps asking for its floating width; both placements offer it the same width,
// so the answer cannot oscillate.
export function useDockedSelectionBar(
  columnRef: RefObject<HTMLElement | null>,
  barRef: RefObject<HTMLElement | null>,
  clearance: number,
  active: boolean
): boolean {
  const [docked, setDocked] = useState(false);

  useLayoutEffect(() => {
    const column = columnRef.current;
    const bar = barRef.current;
    if (!active || !column || !bar) return;
    // Border-box widths throughout: a seed reading the content box disagrees with the observer
    // by 24px, enough to float a bar the observer then docks.
    const widths = { column: column.offsetWidth, bar: bar.offsetWidth };
    const decide = () => {
      // 0 is a box that is not laid out yet, not one with no room.
      if (widths.column > 0 && widths.bar > 0) {
        setDocked(widths.column < widths.bar + 2 * clearance);
      }
    };
    decide();
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const width = entry.borderBoxSize?.[0]?.inlineSize ?? entry.contentRect.width;
        if (entry.target === column) widths.column = width;
        else if (entry.target === bar) widths.bar = width;
      }
      decide();
    });
    observer.observe(column);
    observer.observe(bar);
    return () => observer.disconnect();
  }, [active, barRef, clearance, columnRef]);

  return docked;
}
