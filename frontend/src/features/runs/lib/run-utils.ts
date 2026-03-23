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
