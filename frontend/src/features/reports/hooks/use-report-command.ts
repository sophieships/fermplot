'use client';

import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { useReceiptCommand, type CommandRefusal } from '@/hooks/use-receipt-command';
import type { ReportPublicationReceipt } from '@/lib/validation/reports.schema';
import type { ReportExportReceipt } from '@/lib/validation/report-exports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { reportKeys } from '../lib/query-keys';
import { reportRefusal, reportRefusalCode } from '../lib/report-refusals';

type Receipt = ReportPublicationReceipt | ReportExportReceipt;

function refusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure))
    return { error: 'This review is not one the server accepts, so nothing was sent.' };
  const code = reportRefusalCode(failure) ?? '';
  if (
    !isAPIError(failure) ||
    (failure.status >= 500 && !['export_unavailable', 'capability_unavailable'].includes(code))
  )
    return null;
  return {
    error: reportRefusal(failure),
    retain: code === 'command_busy',
    conflict: [
      'publication_inputs_changed',
      'precondition_failed',
      'publication_pin_mismatch',
    ].includes(code),
  };
}

export function useReportCommand() {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<Receipt>({
    invalidate: [reportKeys.list(scopeKey)],
    refusal,
  });
  return {
    ...command,
    run: <T extends Receipt>(identity: unknown, send: (key: string) => Promise<T>) =>
      run(JSON.stringify([scopeKey, identity]), send),
  };
}
