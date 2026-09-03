export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
  // Every run schema is `z.nativeEnum(RunStatus)` (`runs.schema.ts`): a status the backend
  // writes but this enum lacks fails the parse and takes the whole response with it. `draft`
  // is the server default; `archived` is what DELETE /runs/{id} sets.
  DRAFT = 'draft',
  ARCHIVED = 'archived',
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
  durationHours?: number;
}

export interface RunsFilterState {
  // Empty means every status the list shows, which excludes archived unless it is named.
  status: RunStatus[];
  searchQuery: string;
  program: string;
  site: string;
  scaleL?: string;
  modelKey: string;
  anomalyProfile: string;
  tag: string;
  // The property name doubles as the `/runs?<name>=` param the command palette builds
  // links with (see initialFilters in ../hooks/use-runs-filters.ts).
  organism?: string;
  product?: string;
  campaign?: string;
  experimentId?: string;
  startedAfter?: string;
  startedBefore?: string;
}

export const EMPTY_RUN_FILTERS: RunsFilterState = {
  status: [],
  searchQuery: '',
  program: '',
  site: '',
  scaleL: '',
  modelKey: '',
  anomalyProfile: '',
  tag: '',
  organism: '',
  product: '',
  campaign: '',
  experimentId: '',
  startedAfter: '',
  startedBefore: '',
};

export type GroupingOption = 'experiment' | 'program' | 'site' | 'none';

export type RunsDensity = 'comfortable' | 'compact';

export interface ExportOptions {
  format: 'csv' | 'json';
}
