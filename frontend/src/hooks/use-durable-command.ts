'use client';

import type { QueryKey } from '@tanstack/react-query';
import { useEffect, useMemo, useRef } from 'react';
import { z } from 'zod';
import { logError } from '@/lib/error-utils';
import {
  readSessionJson,
  removeSession,
  signedInStorageKey,
  writeSessionJson,
} from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import { type CommandHold, commandSignature } from './use-command-replay';
import { type CommandRefusal, useReceiptCommand } from './use-receipt-command';

const HeldSchema = z.object({ signature: z.string(), key: z.string().min(1) });

function sessionHold(slot: string): CommandHold {
  return {
    read() {
      const held = HeldSchema.safeParse(readSessionJson(slot));
      if (held.success) return held.data;
      removeSession(slot);
      return null;
    },
    write: (command) => writeSessionJson(slot, command),
    clear: () => removeSession(slot),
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
 * replays its receipt. It is sent at most once per mount and target, never while another
 * command is running. The stored signature is the exact request the server compares a
 * repeated key against, so it is what the repeat resends. A receipt or a refusal shown on a
 * mount clears it, and so does sending another command on the target: the replaced one is
 * never sent again.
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
  const hold = useMemo(() => sessionHold(slot), [slot]);
  const command = useReceiptCommand<R>({ invalidate, refusal, hold, onReceipt });
  const resumed = useRef(new Set<string>());

  useEffect(() => {
    if (command.busy || resumed.current.has(slot)) return;
    resumed.current.add(slot);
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
