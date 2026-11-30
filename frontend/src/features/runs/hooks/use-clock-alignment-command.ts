'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { dataSourcesAPI } from '@/lib/api/endpoints/data-sources';
import type { DataSourceReceipt } from '@/lib/validation/data-sources.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { ALIGNMENT_DENIED, commandRefusal } from '../lib/run-write';

/** Declares or withdraws one source's clock alignment at a time; the run's sources refetch. */
export function useClockAlignmentCommand(runId: string) {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<DataSourceReceipt>({
    invalidate: [runKeys.dataSourcesAll(scopeKey, runId)],
    refusal: commandRefusal(ALIGNMENT_DENIED),
  });

  return {
    ...command,
    declare: (dataSourceId: string) =>
      run(commandSignature('data_source.clock_alignment.declare', [dataSourceId]), (key) =>
        dataSourcesAPI.declareClockAlignment(dataSourceId, key)
      ),
    withdraw: (dataSourceId: string) =>
      run(commandSignature('data_source.clock_alignment.withdraw', [dataSourceId]), (key) =>
        dataSourcesAPI.withdrawClockAlignment(dataSourceId, key)
      ),
  };
}
