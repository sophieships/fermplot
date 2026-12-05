'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type AssayResultCorrectRequest,
  type AssayResultCreateRequest,
  assayResultsAPI,
  type SampleCorrectRequest,
  type SampleCreateRequest,
  type SampleReceipt,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, ENTRY_DENIED } from '../lib/run-write';

/**
 * Runs one sample or assay-result command at a time and answers its receipt. The run, its
 * samples and its assay results are refetched before the receipt is returned.
 */
export function useSampleCommand(runId: string, permissionDenied = ENTRY_DENIED) {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<SampleReceipt>({
    invalidate: [
      runKeys.detail(scopeKey, runId),
      runKeys.samples(scopeKey, runId),
      runKeys.assayResults(scopeKey, runId),
      runKeys.assayCount(scopeKey, runId),
      runKeys.correctionHistoryAll(scopeKey, runId),
    ],
    refusal: commandRefusal(permissionDenied),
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
    correctSample: (sampleId: string, body: SampleCorrectRequest) =>
      run(commandSignature('sample.correct', [sampleId, body]), (key) =>
        samplesAPI.correct(sampleId, body, key)
      ),
    correctAssay: (resultId: string, body: AssayResultCorrectRequest) =>
      run(commandSignature('assay_result.correct', [resultId, body]), (key) =>
        assayResultsAPI.correct(resultId, body, key)
      ),
  };
}
