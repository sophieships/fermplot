'use client';

import { useEffect, useState } from 'react';
import { assignRunColorSlots, sameRunColorSlots } from '../lib/run-color-slots';

// State, not a derivation: each assignment depends on the one before it. Keyed off the
// joined ids so a selection array rebuilt on every render reassigns nothing.
export function useRunColorSlots(runIds: readonly string[]): ReadonlyMap<string, number> {
  const [slots, setSlots] = useState<ReadonlyMap<string, number>>(() =>
    assignRunColorSlots(new Map(), runIds)
  );
  const selectionKey = runIds.join(',');

  useEffect(() => {
    const selected = selectionKey === '' ? [] : selectionKey.split(',');
    setSlots((previous) => {
      const next = assignRunColorSlots(previous, selected);
      // An assignment that did not move is the same object, so no chart rebuilds.
      return sameRunColorSlots(previous, next) ? previous : next;
    });
  }, [selectionKey]);

  return slots;
}
