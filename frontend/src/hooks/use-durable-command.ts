'use client';

import type { QueryKey } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import { z } from 'zod';
import { logError } from '@/lib/error-utils';
import {
  readSessionJson,
  removeSession,
  signedInStorageKey,
  writeSessionJson,
} from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import { type CommandHold, commandSignature, type RetainedCommand } from './use-command-replay';
import { type CommandRefusal, useReceiptCommand } from './use-receipt-command';

const HeldSchema = z.object({ signature: z.string(), key: z.string().min(1) });

type Memory = Map<string, RetainedCommand | null>;

// The memory copy answers first, so a value session storage could not take, or could not
// drop, never shadows what this mount last decided.
function sessionHold(slot: string, memory: Memory): CommandHold {
  return {
    read() {
      if (memory.has(slot)) return memory.get(slot) ?? null;
      const held = HeldSchema.safeParse(readSessionJson(slot));
      return held.success ? held.data : null;
    },
    write(command) {
      memory.set(slot, command);
      writeSessionJson(slot, command);
    },
    clear() {
      memory.set(slot, null);
      removeSession(slot);
    },
  };
}

function parseSignature(signature: string): unknown {
  try {
    return JSON.parse(signature);
  } catch (error) {
    logError(error, { operation: 'resumeCommand' });
    return null;
  }
}

/**
 * Runs one command on `target` under a key that outlives the screen. An unsettled attempt
 * stays in this tab's session storage, one per signed-in scope, operation and target, and
 * the next mount on that target sends it once more under the same key, so the server
 * replays its receipt. The stored signature is the exact request the server compares a
 * repeated key against, so it is what the repeat resends. A receipt or a refusal clears it,
 * and so does sending another command on the target: the replaced one is never sent again.
 * `resumes` says whether a held body still belongs to this screen.
 */
export function useDurableCommand<B, R>({
  operation,
  target,
  input,
  send,
  refusal,
  invalidate = [],
  resumes = () => true,
  onReceipt,
}: {
  operation: string;
  target: string;
  input: z.ZodType<B>;
  send: (body: B, key: string) => Promise<R>;
  refusal: (failure: unknown) => CommandRefusal | null;
  invalidate?: QueryKey[];
  resumes?: (body: B) => boolean;
  onReceipt?: (receipt: R) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const slot = signedInStorageKey(scopeKey, `command.${operation}.${target}`);
  const [memory] = useState<Memory>(() => new Map());
  const hold = useMemo(() => sessionHold(slot, memory), [slot, memory]);
  const command = useReceiptCommand<R>({ invalidate, refusal, hold, onReceipt });
  const resumed = useRef<string | null>(null);

  useEffect(() => {
    if (resumed.current === slot) return;
    resumed.current = slot;
    const held = hold.read();
    if (held === null) return;
    const request = z
      .tuple([z.literal(operation), z.tuple([z.literal(target), input])])
      .safeParse(parseSignature(held.signature));
    if (!request.success) {
      hold.clear();
      return;
    }
    const body = request.data[1][1];
    if (resumes(body)) void command.run(held.signature, (key) => send(body, key));
  }, [slot, hold, operation, target, input, resumes, command, send]);

  return {
    ...command,
    run: (body: B) =>
      command.run(commandSignature(operation, [target, body]), (key) => send(body, key)),
  };
}
