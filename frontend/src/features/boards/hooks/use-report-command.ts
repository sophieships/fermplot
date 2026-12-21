import { useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import { type ReportPublicationReceipt, reportsAPI } from '@/lib/api/endpoints/reports';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { reportKeys } from '@/lib/report-query-keys';
import type { ReportPublishRequest } from '@/lib/validation/reports.schema';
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
      'publication_definition_not_current',
      'publication_inputs_changed',
      'precondition_failed',
      'publication_pin_mismatch',
    ].includes(code),
  };
}

type Submission = { request: ReportPublishRequest; etag: string };

export function useReportCommand(boardId: string) {
  const { scopeKey } = useCurrentUser();
  const [submitted, setSubmitted] = useState<Submission>();
  const { run, ...command } = useReceiptCommand<ReportPublicationReceipt>({
    invalidate: [reportKeys.list(scopeKey)],
    refusal,
    onSettled: () => setSubmitted(undefined),
  });

  function publish(submission: Submission) {
    setSubmitted(submission);
    return run(commandSignature('publish', [scopeKey, boardId, submission]), (key) =>
      reportsAPI.publish(boardId, submission.request, key, submission.etag)
    );
  }

  return {
    ...command,
    publish,
    retry: command.uncertain && submitted ? () => publish(submitted) : null,
  };
}
