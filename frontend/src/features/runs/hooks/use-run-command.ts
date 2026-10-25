'use client';

import { useQueryClient } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand, type CommandRefusal } from '@/hooks/use-receipt-command';
import type { RunUpdate } from '@/lib/validation/runs.schema';
import type { RunReceipt } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { invalidateRunListings } from '../lib/run-listings';
import { runWriteErrorMessage } from '../lib/run-write';

function refusal(permissionDenied: string) {
  return (failure: unknown): CommandRefusal | null => {
    if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
    if (!isAPIError(failure) || failure.status >= 500) return null;
    return { error: runWriteErrorMessage(failure, permissionDenied) };
  };
}

/**
 * Runs one run command at a time and answers its receipt. The run record is refetched
 * before the receipt is returned; the listings that print the run are marked stale.
 */
export function useRunCommand(runId: string, permissionDenied: string) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const { run, ...command } = useReceiptCommand<RunReceipt>({
    invalidate: [runKeys.detail(scopeKey, runId)],
    refusal: refusal(permissionDenied),
  });

  async function send(signature: string, request: (key: string) => Promise<RunReceipt>) {
    const receipt = await run(signature, request);
    if (receipt) invalidateRunListings(client, scopeKey);
    return receipt;
  }

  return {
    ...command,
    update: (body: RunUpdate) =>
      send(commandSignature('run.update', [runId, body]), (key) =>
        runsAPI.update(runId, body, key)
      ),
    archive: (reason: string) =>
      send(commandSignature('run.archive', [runId, reason]), (key) =>
        runsAPI.archive(runId, key, reason)
      ),
  };
}
