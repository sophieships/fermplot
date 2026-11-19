'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { newIdempotencyKey } from '@/lib/api/idempotency';

type RetainedCommand = { signature: string; key: string };

/** Where the key of an unsettled command is kept between attempts. */
export interface CommandHold {
  read(): RetainedCommand | null;
  write(command: RetainedCommand): void;
  clear(): void;
}

export function commandSignature(operation: string, body: unknown): string {
  return JSON.stringify([operation, body]);
}

function memoryHold(): CommandHold {
  let held: RetainedCommand | null = null;
  return {
    read: () => held,
    write: (command) => {
      held = command;
    },
    clear: () => {
      held = null;
    },
  };
}

/**
 * Serializes command attempts and retains the key of an uncertain result for replay. An
 * attempt is held from its start when nothing else is, so a page that unloads before the
 * answer still finds it in a durable hold. A durable hold keeps only the newest attempt.
 */
export function useCommandReplay(durable?: CommandHold) {
  const [memory] = useState(memoryHold);
  const hold = durable ?? memory;
  const newestOnly = durable !== undefined;
  const running = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  return useMemo(
    () => ({
      begin(signature: string): RetainedCommand | null {
        // State cannot exclude a second submit from the same render.
        if (running.current) return null;
        running.current = true;
        const held = hold.read();
        if (held?.signature === signature) return held;
        const attempt = { signature, key: newIdempotencyKey() };
        // A durable hold is sent again on the next mount, so a command the person sent
        // another in place of must leave it.
        if (held === null || newestOnly) hold.write(attempt);
        return attempt;
      },
      confirm(attempt: RetainedCommand) {
        // A different command's outcome does not resolve an earlier uncertain attempt.
        if (hold.read()?.key === attempt.key) hold.clear();
      },
      retain(attempt: RetainedCommand) {
        // A durable hold took the attempt when it began; if it is gone, a later command or
        // answer removed it, and writing it back would send it again.
        if (!newestOnly) hold.write({ signature: attempt.signature, key: attempt.key });
      },
      finish() {
        running.current = false;
      },
      reset() {
        hold.clear();
      },
      isMounted: () => mounted.current,
    }),
    [hold, newestOnly]
  );
}
