import { describe, expect, it } from 'vitest';
import { z } from 'zod';
import {
  AccessRequestListResponseSchema,
  AccessRequestStatusFilterSchema,
} from '../access-request.schema';
import { AnalysisRunReadSchema } from '../analysis.schema';
import {
  ArtifactFreshnessSchema,
  ArtifactReadSchema,
  ArtifactReceiptSchema,
  ArtifactRequestReadSchema,
  OpenArtifactRequestStateSchema,
  TerminalArtifactRequestStateSchema,
} from '../artifacts.schema';
import { BoardDetailSchema, BoardReadSchema } from '../boards.schema';
import { CurationActionSchema, CurationMutationResponseSchema } from '../curation.schema';
import { DelegatedCredentialSummarySchema } from '../delegated-credentials.schema';
import { ReferenceRunPageSchema } from '../experiment-actions.schema';
import {
  OpenResponseJobStateSchema,
  ResponseFailureCodeSchema,
  ResponseJobStateSchema,
  TerminalResponseJobStateSchema,
} from '../experiment-responses.schema';
import {
  ExperimentDetailSchema,
  ExperimentStatusFilterSchema,
  LegacyTargetStatusSchema,
} from '../experiments.schema';
import { FileUploadOutcomeSchema } from '../file-upload.schema';
import {
  IngestionAcceptedResponseSchema,
  IngestionJobDetailSchema,
  IngestionJobKindSchema,
  IngestionJobOriginSchema,
  IngestionJobListResponseSchema,
  RunIngestionHistoryResponseSchema,
} from '../ingestion.schema';
import {
  IngestionJobStatusSchema,
  OpenIngestionJobStatusSchema,
  TerminalIngestionJobStatusSchema,
} from '../ingestion-status.schema';
import { MappingConfirmationStateSchema } from '../metric-mappings.schema';
import {
  OpenPreparedRefreshStatusSchema,
  PreparedCellSchema,
  TerminalPreparedRefreshStatusSchema,
} from '../prepared-study.schema';
import {
  OpenReportExportStateSchema,
  ReportExportReadSchema,
  TerminalReportExportStateSchema,
} from '../report-exports.schema';
import { ReportPublicationDetailSchema } from '../reports.schema';
import { ResponseInputRunPageSchema } from '../response-input-discovery.schema';
import {
  RunDetailSchema,
  RunListItemSchema,
  RunSortFieldSchema,
  RunStatusSchema,
  RunSummarySchema,
  RunUpdateSchema,
} from '../runs.schema';
import {
  OpenScreeningBatchStateSchema,
  ScreeningBatchSchema,
  ScreeningPreviewSchema,
  TerminalScreeningBatchStateSchema,
} from '../screening.schema';
import { expectSnapshotVocabulary, fieldSchema, type SnapshotLocation } from './openapi-snapshot';

const field = (schema: string, property: string): SnapshotLocation => ({ schema, property });
const source = ['publication', 'source_status'];

const vocabularies: [string, z.ZodType, SnapshotLocation][] = [
  ['run status', fieldSchema(RunDetailSchema, 'status'), field('RunDetail', 'status')],
  ['run list status', fieldSchema(RunListItemSchema, 'status'), field('RunListItem', 'status')],
  ['run summary status', fieldSchema(RunSummarySchema, 'status'), field('RunSummary', 'status')],
  ['run PATCH status', fieldSchema(RunUpdateSchema, 'status'), field('RunUpdate', 'status')],
  [
    'analysis run status',
    fieldSchema(AnalysisRunReadSchema, 'status'),
    field('AnalysisRunRead', 'status'),
  ],
  ['run sort field', RunSortFieldSchema, { path: '/api/runs', method: 'get', parameter: 'sort' }],
  ['run status filter', RunStatusSchema, { path: '/api/runs', method: 'get', parameter: 'status' }],
  [
    'run facets status filter',
    RunStatusSchema,
    { path: '/api/runs/facets', method: 'get', parameter: 'status' },
  ],
  [
    'reference run status',
    fieldSchema(ReferenceRunPageSchema, 'references', 'run_status'),
    field('ReferenceRunRead', 'run_status'),
  ],
  [
    'response input run status',
    fieldSchema(ResponseInputRunPageSchema, 'runs', 'status'),
    field('ResponseInputRun', 'status'),
  ],
  ['study status', fieldSchema(ExperimentDetailSchema, 'status'), field('ExperimentDetail', 'status')],
  [
    'study predecessor status',
    fieldSchema(ExperimentDetailSchema, 'predecessor', 'status'),
    field('ExperimentPredecessor', 'status'),
  ],
  [
    'study archived-from status',
    fieldSchema(ExperimentDetailSchema, 'archived_from_status'),
    field('ExperimentDetail', 'archived_from_status'),
  ],
  [
    'study status filter',
    ExperimentStatusFilterSchema,
    { path: '/api/experiments', method: 'get', parameter: 'status' },
  ],
  [
    'study legacy target status',
    LegacyTargetStatusSchema,
    field('ClassifyLegacyExperiment', 'target_status'),
  ],
  ['report export state', fieldSchema(ReportExportReadSchema, 'state'), field('ReportExportRead', 'state')],
  [
    'report export state filter',
    fieldSchema(ReportExportReadSchema, 'state'),
    { path: '/api/report-publications/{publication_id}/exports', method: 'get', parameter: 'state' },
  ],
  [
    'publication source state',
    fieldSchema(ReportPublicationDetailSchema, ...source, 'source_state'),
    field('PublicationSourceStatus', 'source_state'),
  ],
  [
    'publication definition state',
    fieldSchema(ReportPublicationDetailSchema, ...source, 'definition_state'),
    field('PublicationSourceStatus', 'definition_state'),
  ],
  [
    'publication evidence state',
    fieldSchema(ReportPublicationDetailSchema, ...source, 'evidence_state'),
    field('PublicationSourceStatus', 'evidence_state'),
  ],
  ['board state', fieldSchema(BoardReadSchema, 'state'), field('BoardRead', 'state')],
  [
    'board citation state',
    fieldSchema(BoardDetailSchema, 'items', 'citations', 'state'),
    field('BoardCitationRead', 'state'),
  ],
  [
    'delegated credential status',
    fieldSchema(DelegatedCredentialSummarySchema, 'status'),
    field('DelegatedCredentialSummary', 'status'),
  ],
  [
    'access request status',
    fieldSchema(AccessRequestListResponseSchema, 'requests', 'status'),
    field('AccessRequestRead', 'status'),
  ],
  ['screening batch state', fieldSchema(ScreeningBatchSchema, 'state'), field('ScreeningBatchRead', 'state')],
  [
    'screening preview state',
    fieldSchema(ScreeningPreviewSchema, 'state'),
    field('ScreeningPreviewRead', 'state'),
  ],
  ['plate well state', fieldSchema(ScreeningPreviewSchema, 'plate', 'state'), field('PlateCellRead', 'state')],
  ['response job state', ResponseJobStateSchema, field('ResponseJobRead', 'state')],
  [
    'response job state filter',
    ResponseJobStateSchema,
    { path: '/api/experiments/{experiment_id}/response-jobs', method: 'get', parameter: 'state' },
  ],
  [
    'response job failure code',
    ResponseFailureCodeSchema,
    field('ResponseJobRead', 'failure_code'),
  ],
  ['prepared job state', fieldSchema(PreparedCellSchema, 'latest_job', 'state'), field('PreparedJob', 'state')],
  [
    'prepared job failure code',
    fieldSchema(PreparedCellSchema, 'latest_job', 'failure_code'),
    field('PreparedJob', 'failure_code'),
  ],
  [
    'prepared refresh status',
    fieldSchema(PreparedCellSchema, 'refresh', 'status'),
    field('PreparedRefresh', 'status'),
  ],
  [
    'access request status filter',
    AccessRequestStatusFilterSchema,
    { path: '/api/access-requests', method: 'get', parameter: 'status' },
  ],
  [
    'metric mapping confirmation filter',
    MappingConfirmationStateSchema,
    { path: '/api/runs/{run_id}/metric-mappings', method: 'get', parameter: 'confirmation_state' },
  ],
  [
    'prepared cell freshness',
    fieldSchema(PreparedCellSchema, 'freshness'),
    field('PreparedCell', 'freshness'),
  ],
  [
    'prepared cell freshness reasons',
    fieldSchema(PreparedCellSchema, 'freshness_reasons'),
    field('PreparedCell', 'freshness_reasons'),
  ],
  [
    'curation action status',
    fieldSchema(CurationActionSchema, 'status'),
    field('CurationActionResponse', 'status'),
  ],
  [
    'curation mutation status',
    fieldSchema(CurationMutationResponseSchema, 'status'),
    field('CurationMutationResponse', 'status'),
  ],
  [
    'curation action replay outcome',
    fieldSchema(CurationActionSchema, 'replay_outcome'),
    field('CurationActionResponse', 'replay_outcome'),
  ],
  [
    'curation mutation replay outcome',
    fieldSchema(CurationMutationResponseSchema, 'replay_outcome'),
    field('CurationMutationResponse', 'replay_outcome'),
  ],
  ['artifact state', fieldSchema(ArtifactReadSchema, 'state'), field('ArtifactRead', 'state')],
  [
    'artifact save result kind',
    fieldSchema(ArtifactReceiptSchema, 'result', 'kind'),
    field('ArtifactResultRead', 'kind'),
  ],
  [
    'artifact freshness filter',
    fieldSchema(ArtifactFreshnessSchema, 'data_state'),
    { path: '/api/artifacts', method: 'get', parameter: 'freshness' },
  ],
  [
    'artifact request state',
    fieldSchema(ArtifactRequestReadSchema, 'state'),
    field('ArtifactRequestRead', 'state'),
  ],
  [
    'artifact data state',
    fieldSchema(ArtifactFreshnessSchema, 'data_state'),
    field('ArtifactFreshness', 'data_state'),
  ],
  [
    'artifact definition state',
    fieldSchema(ArtifactFreshnessSchema, 'definition_state'),
    field('ArtifactFreshness', 'definition_state'),
  ],
  [
    'artifact render state',
    fieldSchema(ArtifactFreshnessSchema, 'render_state'),
    field('ArtifactFreshness', 'render_state'),
  ],
  [
    'ingestion job kind',
    IngestionJobKindSchema,
    { path: '/api/runs/{run_id}/ingestions', method: 'get', parameter: 'kind' },
  ],
  [
    'ingestion list origin filter',
    IngestionJobOriginSchema,
    { path: '/api/ingestions', method: 'get', parameter: 'origin' },
  ],
  [
    'ingestion list status filter',
    IngestionJobStatusSchema,
    { path: '/api/ingestions', method: 'get', parameter: 'status' },
  ],
  [
    'run ingestion history status filter',
    IngestionJobStatusSchema,
    { path: '/api/runs/{run_id}/ingestions', method: 'get', parameter: 'status' },
  ],
  [
    'ingestion job status',
    fieldSchema(IngestionJobDetailSchema, 'status'),
    field('IngestionJobDetail', 'status'),
  ],
  [
    'ingestion job list status',
    fieldSchema(IngestionJobListResponseSchema, 'jobs', 'status'),
    field('IngestionJobListItem', 'status'),
  ],
  [
    'run ingestion history status',
    fieldSchema(RunIngestionHistoryResponseSchema, 'jobs', 'status'),
    field('IngestionJobSummary', 'status'),
  ],
  [
    'accepted ingestion status',
    fieldSchema(IngestionAcceptedResponseSchema, 'status'),
    field('IngestionAcceptedResponse', 'status'),
  ],
  [
    'accepted upload job status',
    fieldSchema(FileUploadOutcomeSchema.options[1], 'status'),
    field('FileUploadAcceptedResponse', 'status'),
  ],
  [
    'upload status',
    fieldSchema(FileUploadOutcomeSchema.options[0], 'status'),
    field('FileUploadResponse', 'status'),
  ],
];

type StateSet = z.ZodEnum<Record<string, string>>;

const machines: [string, StateSet, StateSet, SnapshotLocation][] = [
  [
    'ingestion job',
    OpenIngestionJobStatusSchema,
    TerminalIngestionJobStatusSchema,
    field('IngestionJobDetail', 'status'),
  ],
  [
    'report export',
    OpenReportExportStateSchema,
    TerminalReportExportStateSchema,
    field('ReportExportRead', 'state'),
  ],
  [
    'prepared refresh',
    OpenPreparedRefreshStatusSchema,
    TerminalPreparedRefreshStatusSchema,
    field('PreparedRefresh', 'status'),
  ],
  [
    'response job',
    OpenResponseJobStateSchema,
    TerminalResponseJobStateSchema,
    field('ResponseJobRead', 'state'),
  ],
  [
    'prepared job',
    OpenResponseJobStateSchema,
    TerminalResponseJobStateSchema,
    field('PreparedJob', 'state'),
  ],
  [
    'artifact request',
    OpenArtifactRequestStateSchema,
    TerminalArtifactRequestStateSchema,
    field('ArtifactRequestRead', 'state'),
  ],
  [
    'screening batch',
    OpenScreeningBatchStateSchema,
    TerminalScreeningBatchStateSchema,
    field('ScreeningBatchRead', 'state'),
  ],
];

describe('state vocabularies', () => {
  it.each(vocabularies)('%s parses exactly the values the OpenAPI snapshot allows', (_, schema, location) => {
    expectSnapshotVocabulary(schema, location);
  });

  it.each(machines)('%s states are each either open or terminal', (_, open, terminal, location) => {
    expect(open.options.filter((state) => terminal.options.includes(state))).toEqual([]);
    expectSnapshotVocabulary(z.enum([...open.options, ...terminal.options]), location);
  });
});
