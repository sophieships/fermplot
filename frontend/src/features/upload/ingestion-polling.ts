import { isAPIError } from '@/lib/api/errors';

export const TERMINAL_JOB_STATUSES = new Set(['completed', 'failed', 'dead_letter', 'superseded']);

export function pollingMustPause(error: unknown): boolean {
  return isAPIError(error) && [401, 403, 404].includes(error.status);
}

export function pollingFailureMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 401) return 'Your session expired. Sign in again, then retry status.';
    if (error.status === 403)
      return 'You cannot read this status. Check your workspace access, then retry.';
    if (error.status === 404) return 'This status is no longer available in this workspace.';
    if (error.status === 429) return 'Too many status requests. Checks will resume more slowly.';
  }
  return 'Status checks are temporarily unavailable. We will retry automatically.';
}

export function pollingFailureDelay(failures: number): number {
  const ceiling = Math.min(1000 * 2 ** Math.min(failures, 5), 30000);
  return Math.round(ceiling * (0.8 + Math.random() * 0.2));
}
