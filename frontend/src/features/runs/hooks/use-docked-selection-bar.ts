'use client';

import { type RefObject, useLayoutEffect, useState } from 'react';

/**
 * Whether the selection bar has to dock: the column cannot hold the bar centred with
 * `clearance` either side of it.
 *
 * The bar is measured rather than assumed — its width grows with Archive and with every
 * digit in the count, which it prints twice — and so is the column. Both are watched and
 * only the answer is kept, for the reason `useNarrowContainer` gives. Nothing is known
 * until the bar is on screen, so it mounts as it last was and is corrected in a layout
 * effect, before that frame paints. Docked in a column narrower than its natural width the
 * bar wraps to the column, so it keeps asking for more than the column has and stays
 * docked until the column is wide enough for the bar as it would float — the two
 * placements offer the bar the same width, so the answer cannot oscillate.
 */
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
    // Border-box widths throughout: the bar has padding and a border, and a seed that
    // read its content box would disagree with the observer by 24px — enough to float a
    // bar the observer then docks, or the reverse.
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
