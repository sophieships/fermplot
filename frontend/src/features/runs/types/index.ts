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
  // Discovery facets the command palette deep-links into. The property name doubles as
  // the `/runs?<name>=` param (see initialFilters in ../hooks/use-runs-filters.ts), which
  // is what lets the palette build those links without a field→param table. Optional so
  // that existing RunsFilterState literals stay valid; every producer here sets them.
  organism?: string;
  product?: string;
  campaign?: string;
}

export type GroupingOption = 'experiment' | 'status' | 'none';

export interface ExportOptions {
  format: 'csv' | 'json';
}
