'use client';

import { type QueryKey, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { isUnsentRequest } from '@/lib/api/errors';
import { type CommandHold, useCommandReplay } from './use-command-replay';

/** A failure the server (or the client, before sending) is known not to have applied. */
export type CommandRefusal = {
  error: string;
  /** The target changed since it was read, so the user has to review it again. */
  conflict?: boolean;
  /** Keep the idempotency key: the same command may still be running. */
  retain?: boolean;
};

type CommandState<R> = {
  busy: boolean;
  error: string | null;
  conflict: boolean;
  /** The last command may have committed, and its key is kept for a retry. */
  uncertain: boolean;
  receipt: R | null;
};
const IDLE = { busy: false, error: null, conflict: false, uncertain: false, receipt: null };

/**
 * Runs receipt-returning commands one at a time, and stays `busy` until an answered command's
 * queries are refreshed, since no other runs before then. A lost-response retry reuses the key
 * only for the same signature; a refusal clears that key unless it asks to retain it.
 * `refusal` returns null when the failure may have committed. With a `hold` that outlives
 * the component, an answer that arrives after unmount leaves the key held, so the next mount
 * sends the command once more and shows the server's answer.
 */
export function useReceiptCommand<R>({
  invalidate,
  refusal,
  hold,
  onReceipt,
  onSettled,
}: {
  invalidate: QueryKey[];
  refusal: (failure: unknown) => CommandRefusal | null;
  hold?: CommandHold;
  onReceipt?: (receipt: R) => void;
  onSettled?: () => void;
}) {
  const client = useQueryClient();
  const replay = useCommandReplay(hold);
  const [state, setState] = useState<CommandState<R>>(IDLE);

  async function refetch() {
    for (const queryKey of invalidate) await client.invalidateQueries({ queryKey });
  }

  async function run<T extends R>(
    signature: string,
    send: (key: string) => Promise<T>
  ): Promise<T | null> {
    const attempt = replay.begin(signature);
    if (!attempt) return null;
    setState({ ...IDLE, busy: true });
    try {
      const receipt = await send(attempt.key);
      if (replay.isMounted()) {
        replay.confirm(attempt);
        onSettled?.();
        setState({ ...IDLE, busy: true, receipt });
        onReceipt?.(receipt);
      }
      await refetch();
      return receipt;
    } catch (failure) {
      const refused = refusal(failure);
      if (!replay.isMounted()) return null;
      const uncertain = refused === null || refused.retain === true;
      if (uncertain) replay.retain(attempt);
      else {
        replay.confirm(attempt);
        onSettled?.();
      }
      setState({
        ...IDLE,
        busy: true,
        conflict: refused?.conflict ?? false,
        uncertain,
        error:
          refused?.error ??
          'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
      });
      if (refused !== null && !isUnsentRequest(failure)) await refetch();
      return null;
    } finally {
      replay.finish();
      if (replay.isMounted()) setState((current) => ({ ...current, busy: false }));
    }
  }

  return {
    ...state,
    run,
    reset: () => {
      replay.reset();
      setState(IDLE);
    },
  };
}
