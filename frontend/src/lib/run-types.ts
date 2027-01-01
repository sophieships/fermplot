import type { RunSummary } from '@/lib/api/endpoints/runs';
import type { RunStatus } from '@/lib/run-status';
import type { components } from './api/generated/openapi';

export interface RunView {
  id: string;
  name: string;
  status: RunSummary['status'];
  timezone?: string;
  startTime?: Date;
  endTime?: Date;
  createdAt: Date | undefined;
  experimentId?: string;
  experimentName?: string;
  strain?: string;
  medium?: string;
  program?: string;
  site?: string;
  scaleL?: number;
  organism?: string;
  product?: string;
  modelKey?: string;
  operationMode?: string;
  campaign?: string;
  seed?: number;
  tags: string[];
  durationHours?: number;
}

export interface RunsFilterState {
  // Empty means every status the list shows, which excludes archived unless it is named.
  status: RunStatus[];
  strain: string[];
  medium: string[];
  strainMediumMatch: 'and' | 'or';
  // A status the run machine does not declare matches no run, so it never widens the list.
  undeclaredStatus: string[];
  searchQuery: string;
  program: string;
  site: string;
  scaleL?: string;
  modelKey: string;
  tag: string;
  // The property name doubles as the `/runs?<name>=` param the command palette builds
  // links with (see initialFilters in features/runs/hooks/use-runs-filters.ts).
  organism?: string;
  product?: string;
  campaign?: string;
  seedSource?: string;
  experimentId?: string;
  startedAfter?: string;
  startedBefore?: string;
  flagged: boolean;
}

export const EMPTY_RUN_FILTERS: RunsFilterState = {
  status: [],
  strain: [],
  medium: [],
  strainMediumMatch: 'and',
  undeclaredStatus: [],
  searchQuery: '',
  program: '',
  site: '',
  scaleL: '',
  modelKey: '',
  tag: '',
  organism: '',
  product: '',
  campaign: '',
  seedSource: '',
  experimentId: '',
  startedAfter: '',
  startedBefore: '',
  flagged: false,
};

export type GroupingOption = 'experiment' | 'program' | 'site' | 'none';

export type RunsDensity = 'comfortable' | 'compact';

export interface ExportOptions {
  format: 'csv' | 'json' | 'xlsx';
  filters?: string;
  seedTrain: components['schemas']['SeedTrain'];
  metrics?: { headers: string[]; cellsFor: (runId: string) => (string | number)[] };
}
