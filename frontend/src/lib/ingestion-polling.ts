import { isAPIError } from '@/lib/api/errors';
import {
  OpenIngestionJobStatusSchema,
  TerminalIngestionJobStatusSchema,
} from '@/lib/validation/ingestion-status.schema';

export const OPEN_JOB_STATUSES: ReadonlySet<string> = new Set(OpenIngestionJobStatusSchema.options);

export const TERMINAL_JOB_STATUSES: ReadonlySet<string> = new Set(
  TerminalIngestionJobStatusSchema.options
);

export function pollingFailureMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 401) return 'Your session expired. Sign in again, then retry status.';
    if (error.status === 403)
      return 'You cannot read this status. Check your workspace access, then retry.';
    if (error.status === 404) return 'This status is no longer available in this workspace.';
    if (error.status === 429) return 'Too many status requests.';
  }
  return 'Status checks are unavailable.';
}

export function pollingFailureDelay(failures: number): number {
  const ceiling = Math.min(1000 * 2 ** Math.min(failures, 5), 30000);
  return Math.round(ceiling * (0.8 + Math.random() * 0.2));
}

export function pollingSuccessDelay(successes: number): number {
  return Math.min(1000 * 2 ** Math.max(0, successes - 1), 5000);
}

export const MAX_FAILED_STATUS_READS = 10;

/** Query retry options that give up on a status read after ten failures in a row. */
export function boundedStatusRetry(retryable: (error: unknown) => boolean) {
  return {
    retry: (failures: number, error: unknown) =>
      failures < MAX_FAILED_STATUS_READS - 1 && retryable(error),
    retryDelay: (failures: number) => pollingFailureDelay(failures + 1),
  };
}
