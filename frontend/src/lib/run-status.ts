export const RunStatus = {
  DRAFT: 'draft',
  RUNNING: 'running',
  COMPLETED: 'completed',
  ARCHIVED: 'archived',
} as const;

export type RunStatus = (typeof RunStatus)[keyof typeof RunStatus];
