import { type QueryKey, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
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
 * A receipt settles the memory slot and refreshes its queries before the next command can run.
 * Use `independentAttempts` when a different command's receipt leaves the earlier outcome open.
 * A durable hold requires a matching key and survives a response that arrives after unmount.
 * `refusal` returns null when the failure may have committed.
 */
export function useReceiptCommand<R>({
  invalidate,
  refusal,
  hold,
  independentAttempts,
  onReceipt,
  onSettled,
}: {
  invalidate: QueryKey[];
  refusal: (failure: unknown) => CommandRefusal | null;
  hold?: CommandHold;
  independentAttempts?: boolean;
  onReceipt?: (receipt: R) => void;
  onSettled?: () => void;
}) {
  const client = useQueryClient();
  const replay = useCommandReplay({ durable: hold, independentAttempts });
  const [state, setState] = useState<CommandState<R>>(IDLE);

  async function refetch() {
    for (const queryKey of invalidate) await client.invalidateQueries({ queryKey });
  }

  async function run<T extends R>(
    signature: string,
    send: (key: string) => Promise<T>,
    options?: { target: string; onFailure?: (error: string) => void }
  ): Promise<T | null> {
    const keys = options ? replay.forTarget(options.target) : replay;
    const attempt = keys.begin(signature);
    if (!attempt) return null;
    setState({ ...IDLE, busy: true });
    try {
      const receipt = await send(attempt.key);
      if (replay.isMounted()) {
        keys.confirm(attempt);
        onSettled?.();
        setState({ ...IDLE, busy: true, receipt });
        onReceipt?.(receipt);
      }
      await refetch();
      return receipt;
    } catch (failure) {
      const refused = refusal(failure);
      if (!replay.isMounted()) return null;
      const rateLimited = isAPIError(failure) && failure.status === 429;
      const commandBusy =
        isAPIError(failure) &&
        failure.status === 409 &&
        problemCode(failure.body) === 'command_busy';
      const uncertain = rateLimited || commandBusy || refused === null || refused.retain === true;
      if (uncertain) keys.retain(attempt);
      else {
        keys.refuse(attempt);
        onSettled?.();
      }
      const error = rateLimited
        ? getApiErrorMessage(failure)
        : (refused?.error ??
          'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.');
      options?.onFailure?.(error);
      setState({
        ...IDLE,
        busy: true,
        conflict: refused?.conflict ?? false,
        uncertain,
        error,
      });
      if (!rateLimited && refused !== null && !isUnsentRequest(failure)) await refetch();
      return null;
    } finally {
      keys.finish();
      if (replay.isMounted()) setState((current) => ({ ...current, busy: false }));
    }
  }

  return {
    ...state,
    isMounted: replay.isMounted,
    run,
    reset: () => {
      replay.reset();
      setState(IDLE);
    },
  };
}
