import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { DataSourceReceipt } from '@/lib/api/endpoints/data-sources';
import { dataSourcesAPI } from '@/lib/api/endpoints/data-sources';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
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
