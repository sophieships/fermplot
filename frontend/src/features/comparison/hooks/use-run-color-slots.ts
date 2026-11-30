'use client';

import { useState } from 'react';
import { assignRunColorSlots, sameRunColorSlots } from '../lib/run-color-slots';

// State, not a derivation: each assignment depends on the one before it. Keyed off the
// joined ids so a selection array rebuilt on every render reassigns nothing.
export function useRunColorSlots(runIds: readonly string[]): ReadonlyMap<string, number> {
  const selectionKey = runIds.join(',');
  const [assignment, setAssignment] = useState(() => ({
    selectionKey,
    slots: assignRunColorSlots(new Map(), runIds),
  }));
  if (assignment.selectionKey !== selectionKey) {
    const next = assignRunColorSlots(assignment.slots, runIds);
    setAssignment({
      selectionKey,
      slots: sameRunColorSlots(assignment.slots, next) ? assignment.slots : next,
    });
  }
  return assignment.slots;
}
