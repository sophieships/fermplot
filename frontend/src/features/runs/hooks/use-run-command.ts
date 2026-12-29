import { useQueryClient } from '@tanstack/react-query';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type RunEventUpdate,
  type RunOperationModeUpdate,
  type RunReceipt,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunUpdate } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { invalidateRunListings } from '../lib/run-listings';
import { commandRefusal, runArchiveSignature } from '../lib/run-write';

/**
 * Runs one run command at a time and answers its receipt. The run record is refetched
 * before the receipt is returned; the listings that print the run are marked stale.
 */
export function useRunCommand(runId: string, permissionDenied: string) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const { run, ...command } = useReceiptCommand<RunReceipt>({
    invalidate: [runKeys.detail(scopeKey, runId)],
    refusal: commandRefusal(permissionDenied),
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
    updateEvent: (id: string, body: RunEventUpdate, revision: DataRevision) =>
      send(commandSignature('run.event.update', [runId, id, body, revision]), (key) =>
        runsAPI.updateEvent(runId, id, body, revision, key)
      ),
    updateOperationMode: (body: RunOperationModeUpdate, revision: DataRevision) =>
      send(commandSignature('run.operation_mode.update', [runId, body, revision]), (key) =>
        runsAPI.updateOperationMode(runId, body, revision, key)
      ),
    archive: (changeReason: RequiredChangeReason, reason?: string) =>
      send(runArchiveSignature(runId, changeReason, reason), (key) =>
        runsAPI.archive(runId, key, changeReason, reason)
      ),
  };
}
