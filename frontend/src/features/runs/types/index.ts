export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
}

export interface RunView {
  id: string;
  name: string;
  status: RunStatus;
  timezone?: string;
  startTime?: Date;
  endTime?: Date;
  createdAt: Date | undefined;
  experimentId?: string;
  program?: string;
  site?: string;
  scaleL?: number;
  organism?: string;
  product?: string;
  modelKey?: string;
  operationMode?: string;
  anomalyProfile?: string;
  campaign?: string;
  seed?: number;
  tags: string[];
}

export interface RunsFilterState {
  status: RunStatus | 'all';
  searchQuery: string;
  program: string;
  site: string;
  modelKey: string;
  anomalyProfile: string;
  tag: string;
  // Discovery facets the command palette deep-links into (`/runs?organism=…`). Optional
  // because they only ever arrive from a URL, never from a control on the filter bar.
  organism?: string;
  product?: string;
  campaign?: string;
}

export type GroupingOption = 'experiment' | 'status' | 'none';

export interface ExportOptions {
  format: 'csv' | 'json';
}
