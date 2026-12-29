import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { commandSignature } from './use-command-replay';
import { type CommandRefusal, useReceiptCommand } from './use-receipt-command';

const INGESTION_REFUSALS: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  ingestion_not_retryable: 'This ingestion job can no longer be retried.',
  ingestion_already_active: 'This data source already has ingestion work in progress.',
};

function ingestionRefusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const code = problemCode(failure.body);
  return { error: (code && INGESTION_REFUSALS[code]) || getApiErrorMessage(failure) };
}

/** Queues one ingestion retry or reprocess at a time and answers the job it queued. */
export function useIngestionCommand() {
  const { run, ...command } = useReceiptCommand<IngestionAcceptedResponse>({
    invalidate: [],
    refusal: ingestionRefusal,
    independentAttempts: true,
  });

  return {
    ...command,
    retry: (jobId: string) =>
      run(commandSignature('ingestion.retry', jobId), (key) => ingestionsAPI.retry(jobId, key)),
    reprocess: (dataSourceId: string, body: RequiredChangeReason) =>
      run(commandSignature('ingestion.reprocess', [dataSourceId, body]), (key) =>
        ingestionsAPI.reprocess(dataSourceId, body, key)
      ),
  };
}
