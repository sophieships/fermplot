import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';
import { commandSignature } from './use-command-replay';
import { type CommandRefusal, useReceiptCommand } from './use-receipt-command';

function ingestionRefusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const code = problemCode(failure.body);
  return { error: code ? importText(code) : getApiErrorMessage(failure) };
}

/**
 * Queues an ingestion retry or a mapping's reprocess and answers the job its key names, which on
 * a replay may already have ended. Each job and each mapping keeps its own unconfirmed key.
 */
export function useIngestionCommand() {
  const { run, ...command } = useReceiptCommand<IngestionAcceptedResponse>({
    invalidate: [],
    refusal: ingestionRefusal,
  });

  return {
    ...command,
    retry: (jobId: string) =>
      run(commandSignature('ingestion.retry', jobId), (key) => ingestionsAPI.retry(jobId, key), {
        target: jobId,
      }),
    reprocess: (
      mapping: MetricMapping,
      body: RequiredChangeReason & { apply_mapping_to_layout?: string },
      onFailure: (error: string) => void
    ) =>
      run(
        commandSignature('ingestion.reprocess', [
          mapping.data_source_id,
          mapping.id,
          mapping.current_metric?.id,
          mapping.unit?.id,
          body,
        ]),
        (key) => ingestionsAPI.reprocess(mapping.data_source_id, body, key),
        { target: mapping.id, onFailure }
      ),
  };
}
