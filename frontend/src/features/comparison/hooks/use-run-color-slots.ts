'use client';

import { useEffect, useState } from 'react';
import { assignRunColorSlots, sameRunColorSlots } from '../lib/run-color-slots';

/**
 * The comparison's per-run colour slots, held across selection changes.
 *
 * State rather than a derivation of the selected ids, because the assignment
 * depends on the one before it: that is what lets a surviving run keep its
 * colour when another is deselected. Keyed off the joined ids so a selection
 * array rebuilt on every render does not reassign anything.
 */
export function useRunColorSlots(runIds: readonly string[]): ReadonlyMap<string, number> {
  const [slots, setSlots] = useState<ReadonlyMap<string, number>>(() =>
    assignRunColorSlots(new Map(), runIds)
  );
  const selectionKey = runIds.join(',');

  useEffect(() => {
    const selected = selectionKey === '' ? [] : selectionKey.split(',');
    setSlots((previous) => {
      const next = assignRunColorSlots(previous, selected);
      // A repaint costs every chart a rebuild, so an assignment that did not
      // move is the same object.
      return sameRunColorSlots(previous, next) ? previous : next;
    });
  }, [selectionKey]);

  return slots;
}
