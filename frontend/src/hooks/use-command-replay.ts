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

function memoryHold(
  commands: Map<string | undefined, RetainedCommand>,
  target?: string
): CommandHold {
  return {
    read: () => commands.get(target) ?? null,
    write: (command) => commands.set(target, command),
    clear: () => commands.delete(target),
  };
}

/**
 * A receipt settles its memory slot so an earlier lost response cannot replay a stale receipt.
 * With `independentAttempts` or a durable hold, settlement requires a matching key.
 * Durable holds record the newest attempt before sending so it can survive an unload.
 */
export function useCommandReplay({
  durable,
  independentAttempts = false,
}: {
  durable?: CommandHold;
  independentAttempts?: boolean;
} = {}) {
  const [memory] = useState(() => new Map<string | undefined, RetainedCommand>());
  const running = useRef(new Set<string | undefined>());
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  return useMemo(() => {
    function replayFor(target?: string) {
      const persisted = target === undefined ? durable : undefined;
      const hold = persisted ?? memoryHold(memory, target);
      return {
        begin(signature: string): RetainedCommand | null {
          // State cannot exclude a second submit from the same render.
          if (running.current.has(target)) return null;
          running.current.add(target);
          const held = hold.read();
          if (held?.signature === signature) return held;
          const attempt = { signature, key: newIdempotencyKey() };
          // A durable hold is sent again on the next mount, so a command the person sent
          // another in place of must leave it.
          if (held === null || persisted) hold.write(attempt);
          return attempt;
        },
        confirm(attempt: RetainedCommand) {
          if ((!persisted && !independentAttempts) || hold.read()?.key === attempt.key) {
            hold.clear();
          }
        },
        refuse(attempt: RetainedCommand) {
          // A different command's outcome does not resolve an earlier uncertain attempt.
          if (hold.read()?.key === attempt.key) hold.clear();
        },
        retain(attempt: RetainedCommand) {
          // A durable hold took the attempt when it began; if it is gone, a later command or
          // answer removed it, and writing it back would send it again.
          if (!persisted) hold.write({ signature: attempt.signature, key: attempt.key });
        },
        finish() {
          running.current.delete(target);
        },
        reset() {
          hold.clear();
        },
      };
    }

    return {
      ...replayFor(),
      forTarget: (target: string) => replayFor(target),
      isMounted: () => mounted.current,
    };
  }, [durable, independentAttempts, memory]);
}
