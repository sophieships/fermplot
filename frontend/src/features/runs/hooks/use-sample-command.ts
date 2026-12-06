'use client';

import { z } from 'zod';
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
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { type DataRevision, UuidSchema } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, ENTRY_DENIED } from '../lib/run-write';

const DuplicateAssayDetail = z.object({
  code: z.literal('assay_result_exists'),
  existing_result_id: UuidSchema,
});

interface SampleCommandOptions {
  permissionDenied?: string;
  onDuplicate?: (resultId: string) => void;
}

/**
 * Runs one sample or assay-result command at a time and answers its receipt. The run, its
 * samples and its assay results are refetched before the receipt is returned.
 */
export function useSampleCommand(
  runId: string,
  { permissionDenied = ENTRY_DENIED, onDuplicate }: SampleCommandOptions = {}
) {
  const { scopeKey } = useCurrentUser();
  const refusal = commandRefusal(permissionDenied);
  const { run, ...command } = useReceiptCommand<SampleReceipt>({
    invalidate: [
      runKeys.detail(scopeKey, runId),
      runKeys.samples(scopeKey, runId),
      runKeys.assayResults(scopeKey, runId),
      runKeys.assayCount(scopeKey, runId),
      runKeys.correctionHistoryAll(scopeKey, runId),
    ],
    refusal: (failure) => {
      if (onDuplicate && isAPIError(failure) && failure.status === 409) {
        const detail = problemDetail(failure.body, DuplicateAssayDetail);
        if (detail) onDuplicate(detail.existing_result_id);
      }
      return refusal(failure);
    },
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
    correctSample: (sampleId: string, body: SampleCorrectRequest, revision?: DataRevision) =>
      run(commandSignature('sample.correct', [sampleId, body, revision]), (key) =>
        revision === undefined
          ? samplesAPI.correct(sampleId, body, key)
          : samplesAPI.correct(sampleId, body, key, { runId, revision })
      ),
    correctAssay: (resultId: string, body: AssayResultCorrectRequest) =>
      run(commandSignature('assay_result.correct', [resultId, body]), (key) =>
        assayResultsAPI.correct(resultId, body, key)
      ),
  };
}
