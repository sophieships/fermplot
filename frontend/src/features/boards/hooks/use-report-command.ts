'use client';

import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { reportKeys } from '@/lib/report-query-keys';
import type { ReportPublicationReceipt } from '@/lib/validation/reports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { reportRefusal, reportRefusalCode } from '../lib/report-refusals';

function refusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure))
    return { error: 'This review is not one the server accepts, so nothing was sent.' };
  const code = reportRefusalCode(failure) ?? '';
  if (!isAPIError(failure) || (failure.status >= 500 && code !== 'capability_unavailable'))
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
  const { run, ...command } = useReceiptCommand<ReportPublicationReceipt>({
    invalidate: [reportKeys.list(scopeKey)],
    refusal,
  });
  return {
    ...command,
    run: <T extends ReportPublicationReceipt>(
      identity: unknown,
      send: (key: string) => Promise<T>
    ) => run(JSON.stringify([scopeKey, identity]), send),
  };
}
