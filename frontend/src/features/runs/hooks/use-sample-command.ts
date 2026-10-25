'use client';

import {
  type AssayResultCreateRequest,
  assayResultsAPI,
  type SampleCreateRequest,
  type SampleReceipt,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, ENTRY_DENIED } from '../lib/run-write';

/**
 * Runs one sample or assay-result command at a time and answers its receipt. The run, its
 * samples and its assay results are refetched before the receipt is returned.
 */
export function useSampleCommand(runId: string) {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<SampleReceipt>({
    invalidate: [
      runKeys.detail(scopeKey, runId),
      runKeys.samples(scopeKey, runId),
      runKeys.assayResults(scopeKey, runId),
      runKeys.assayCount(scopeKey, runId),
    ],
    refusal: commandRefusal(ENTRY_DENIED),
  });

  return {
    ...command,
    createSample: (body: SampleCreateRequest) =>
      run(commandSignature('sample.create', [runId, body]), (key) =>
        samplesAPI.create(runId, body, key)
      ),
    createAssayResult: (sampleId: string, body: AssayResultCreateRequest) =>
      run(commandSignature('assay_result.create', [sampleId, body]), (key) =>
        assayResultsAPI.create(sampleId, body, key)
      ),
  };
}
