import type { DataRevision } from '@/lib/validation/common.schema';
import { runDataQueryKey, runDataRunKey } from './run-data-query';

/**
 * Every query key this feature reads or invalidates. A run's record is keyed by its id
 * alone; the keys that depend on the run's data carry the data revision, so a new
 * revision is a new key and the old one is dropped rather than refetched in place.
 */
export const runKeys = {
  detail: (scopeKey: string, runId: string) => ['run', scopeKey, runId] as const,
  data: runDataQueryKey,
  dataAll: runDataRunKey,
  events: (scopeKey: string, runId: string, dataRevision: DataRevision | undefined) =>
    ['run-events', scopeKey, runId, dataRevision] as const,
  samples: (scopeKey: string, runId: string) => ['run-samples', scopeKey, runId] as const,
  assayResults: (scopeKey: string, runId: string) =>
    ['run-assay-results', scopeKey, runId] as const,
  assayCount: (scopeKey: string, runId: string) => ['run-assay-count', scopeKey, runId] as const,
  mappingCount: (scopeKey: string, runId: string) =>
    ['run-mapping-count', scopeKey, runId] as const,
  ingestions: (scopeKey: string, runId: string) => ['run-ingestions', scopeKey, runId] as const,
  dataSources: (scopeKey: string, runId: string, offset: number) =>
    ['run-data-sources', scopeKey, runId, offset] as const,
  dataSourcesAll: (scopeKey: string, runId: string) =>
    ['run-data-sources', scopeKey, runId] as const,
  curationJob: (scopeKey: string, jobId: string | null) =>
    ['curation-job', scopeKey, jobId] as const,
  openReversal: (scopeKey: string, runId: string) =>
    ['curation-open-reversal', scopeKey, runId] as const,
  curationActions: (scopeKey: string, runId: string, historyOffset: number) =>
    ['curation-actions', scopeKey, runId, historyOffset] as const,
  curationMetrics: (scopeKey: string, runId: string) =>
    ['curation-metrics', scopeKey, runId] as const,
  curationRows: (scopeKey: string, runId: string, rowWindow: object) =>
    ['curation-rows', scopeKey, runId, rowWindow] as const,
  analysis: (scopeKey: string, runId: string) => ['analysis', scopeKey, runId] as const,
  analysisRuns: (scopeKey: string, runId: string, page: { limit: number; offset: number }) =>
    ['analysis', scopeKey, runId, 'runs', page] as const,
  analysisDerived: (scopeKey: string, runId: string, qualityFilter: string) =>
    ['analysis', scopeKey, runId, 'derived', qualityFilter] as const,
};

// No workspace in the key: units are global (`docs/contracts/workspace-ownership.md`).
export const unitsKey = () => ['units'] as const;

/** The listings outside this feature that hold a run's analysis rows. */
export const analysisListingKeys = (scopeKey: string) =>
  [
    ['analytics', scopeKey, 'analysis-runs'],
    ['dashboard', scopeKey, 'analysis-runs'],
  ] as const;
