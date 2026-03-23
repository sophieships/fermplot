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
  createdAt: Date;
  experimentId?: string;
}

export interface RunsFilterState {
  status: RunStatus | 'all';
  searchQuery: string;
  dateRange?: {
    start: Date;
    end: Date;
  };
}

export type GroupingOption = 'experiment' | 'status' | 'none';

export interface ExportOptions {
  format: 'csv' | 'json';
  includeMetadata: boolean;
  includeMeasurements: boolean;
  measurementCodes?: string[];
}
