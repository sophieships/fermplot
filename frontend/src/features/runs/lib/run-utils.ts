import { RunStatus } from '../types';

export function getStatusColor(status: RunStatus | string): string {
  switch (status) {
    case RunStatus.COMPLETED:
      return 'text-green-600 bg-green-100 dark:text-green-400 dark:bg-green-900';
    case RunStatus.RUNNING:
      return 'text-blue-600 bg-blue-100 dark:text-blue-400 dark:bg-blue-900';
    case RunStatus.FAILED:
      return 'text-red-600 bg-red-100 dark:text-red-400 dark:bg-red-900';
    case RunStatus.ABORTED:
      return 'text-orange-600 bg-orange-100 dark:text-orange-400 dark:bg-orange-900';
    default:
      return 'text-gray-600 bg-gray-100 dark:text-gray-400 dark:bg-gray-900';
  }
}

/**
 * How much of an experiment's UUID stands in for its name.
 *
 * Long enough to tell two experiments apart in one list, short enough that it does not read
 * as the identifier being the answer.
 */
export const EXPERIMENT_ID_LABEL_LENGTH = 8;

/** What an experiment is called wherever its name is unavailable: a prefix of its id. */
export function experimentIdLabel(experimentId: string): string {
  return experimentId.slice(0, EXPERIMENT_ID_LABEL_LENGTH);
}
