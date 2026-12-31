import type { DataRevision } from '@/lib/validation/common.schema';
import type { PointAddress } from '@/lib/validation/curation.schema';
import { runDataQueryKey, runDataRunKey } from './run-data-query';

/**
 * Every query key this feature reads or invalidates. A run's record is keyed by its id
 * alone; the keys that depend on the run's data carry the data revision, so a new
 * revision is a new key and the old one is dropped rather than refetched in place.
 */
export const runKeys = {
  vessels: (scopeKey: string) => ['vessels', scopeKey] as const,
  scale: (scopeKey: string, runId: string) => ['scale', scopeKey, runId] as const,
  followUps: (scopeKey: string, ids: readonly string[], experiment?: string) =>
    ['follow-ups', scopeKey, ids, experiment] as const,
  sheets: (scopeKey: string, ids: readonly string[]) => ['vessel-sheets', scopeKey, ids] as const,
  setup: (scopeKey: string, runId?: string) => ['run-setup', scopeKey, runId] as const,
  allStatusFacets: (scopeKey: string) => ['run-facets', scopeKey, 'all-statuses'] as const,
  seedTrain: (scopeKey: string) => ['seed-train', scopeKey] as const,
  detail: (scopeKey: string, runId: string) => ['run', scopeKey, runId] as const,
  factCatalog: (scopeKey: string, catalog: string) =>
    ['run-fact-catalog', scopeKey, catalog] as const,
  data: runDataQueryKey,
  dataAll: runDataRunKey,
  events: (scopeKey: string, runId: string, dataRevision: DataRevision | undefined) =>
    ['run-events', scopeKey, runId, dataRevision] as const,
  samples: (scopeKey: string, runId: string) => ['run-samples', scopeKey, runId] as const,
  solutions: (scopeKey: string, runId: string) => ['run-solutions', scopeKey, runId] as const,
  openingAmounts: (scopeKey: string, runId: string) =>
    ['run-opening-amounts', scopeKey, runId] as const,
  openingAmountCheck: (scopeKey: string, runId: string, species: string) =>
    [...runKeys.openingAmounts(scopeKey, runId), species] as const,
  calibrations: (scopeKey: string, runId: string) => ['run-calibrations', scopeKey, runId] as const,
  calibrationStudyRuns: (scopeKey: string, studyId: string | null | undefined) =>
    ['run-calibration-study-runs', scopeKey, studyId] as const,
  solutionSourceRuns: (scopeKey: string, search: string, offset: number) =>
    ['run-solution-source-runs', scopeKey, search, offset] as const,
  solutionSpecies: (search: string) => ['run-solution-species', search] as const,
  gasSeriesAll: (scopeKey: string, runId: string) => ['run-gas-series', scopeKey, runId] as const,
  gasSeries: (scopeKey: string, runId: string, revision?: DataRevision) =>
    [...runKeys.gasSeriesAll(scopeKey, runId), revision] as const,
  gasSource: (scopeKey: string, runId: string) => ['run-gas-source', scopeKey, runId] as const,
  volumeSource: (scopeKey: string, runId: string) =>
    ['run-volume-source', scopeKey, runId] as const,
  volumeMetrics: (scopeKey: string) => ['run-volume-metrics', scopeKey] as const,
  assayResults: (scopeKey: string, runId: string) =>
    ['run-assay-results', scopeKey, runId] as const,
  assayResult: (scopeKey: string, runId: string, resultId: string) =>
    [...runKeys.assayResults(scopeKey, runId), resultId] as const,
  correctionHistory: (
    scopeKey: string,
    runId: string,
    kind: 'sample' | 'assay_result',
    id: string | undefined
  ) => [...runKeys.correctionHistoryAll(scopeKey, runId), kind, id] as const,
  correctionHistoryAll: (scopeKey: string, runId: string) =>
    ['run-correction-history', scopeKey, runId] as const,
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
  flaggedPoints: (
    scopeKey: string,
    runId: string,
    dataRevision: DataRevision,
    offset: number,
    cell: PointAddress | undefined
  ) => ['flagged-points', scopeKey, runId, dataRevision, offset, cell] as const,
  curationActions: (scopeKey: string, runId: string, historyOffset: number) =>
    ['curation-actions', scopeKey, runId, historyOffset] as const,
  curationMetrics: (scopeKey: string, runId: string) =>
    ['curation-metrics', scopeKey, runId] as const,
  curationRows: (scopeKey: string, runId: string, rowWindow: object) =>
    ['curation-rows', scopeKey, runId, rowWindow] as const,
  analysisRuns: <Page extends { limit: number; offset: number }>(
    scopeKey: string,
    runId: string,
    page: Page
  ) => ['analysis', scopeKey, runId, 'runs', page] as const,
  quantities: (scopeKey: string, runId: string, revision: DataRevision, catalog: string) =>
    ['run-quantities', scopeKey, runId, revision, catalog] as const,
  quantityReadings: (scope: string, id: string, analysis: string, offset: number) =>
    ['quantity-readings', scope, id, analysis, offset] as const,
  quantityPhases: (scope: string, id: string, rev: DataRevision) =>
    ['quantity-phases', scope, id, rev] as const,
  quantityInputs: (
    scopeKey: string,
    runId: string,
    revision: DataRevision,
    catalog: string,
    suspect: boolean
  ) => ['quantity-inputs', scopeKey, runId, revision, catalog, suspect] as const,
};

// No workspace in the key: units and organisms are global (`docs/contracts/workspace-ownership.md`).
export const unitsKey = () => ['units'] as const;
export const organismsKey = () => ['organisms'] as const;
export const dryWeightFactorsKey = (organismCode: string) =>
  [...organismsKey(), 'dry-weight-factors', organismCode] as const;
