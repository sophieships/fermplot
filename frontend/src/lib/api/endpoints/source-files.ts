import { z } from 'zod';
import { DatetimeSchema } from '@/lib/validation/common.schema';
import { type SourceFileBatchBody } from '@/lib/validation/source-file-batches.schema';
import type { SourceFileSplitBody } from '@/lib/validation/source-file-splits.schema';
import {
  type LayoutFields,
  LayoutFieldsSchema,
  PreviewReadChecks,
} from '@/lib/validation/source-files.schema';
import { type ChannelRules, ChannelRulesSchema } from '@/lib/validation/source-profiles.schema';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];

export type SourceFileInspection = Awaited<ReturnType<typeof sourceFilesAPI.inspect>>;
export type SourceProfileMatch = SourceFileInspection['matches'][number];
export type LayoutProposal = NonNullable<SourceFileInspection['proposal']>;
export type LayoutQuestion = LayoutProposal['questions'][number];
export type WorkbookSheet = Schemas['SheetRead'];
export type WorkbookTable = Schemas['TableRead'];
export type SourceFileRefusal = Schemas['SourceFileRefusalRead'];
export type SourceFilePreview = Schemas['SourceFilePreview'];
export type SpecifiedSchemaUpload = NonNullable<Schemas['SpecifiedSchemaReview']['upload']>;
export type PreviewSeries = Schemas['SeriesRead'];
export type ChannelCandidates = Schemas['ChannelCandidatesRead'];
export type SourceFileSeries = Schemas['SourceFileSeriesRead'];
export type SourceFileSplit = Schemas['SourceFileSplitRead'];
export type SourceFileSplitReceipt = Schemas['SourceFileSplitReceiptRead'];
export type StagedSourceFile = Schemas['SourceFileRead'];
export type IngestedSource = Schemas['IngestedSourceRead'];
export type StagedSourceFilePage = Schemas['SourceFilePage'];
export type SourceFileBatch = Schemas['SourceFileBatchRead'];
export type BatchFile = Schemas['BatchFileRead'];
export type BatchReason = SourceFileBatch['reasons'][number];
export type SourceFileBatchReceipt = Schemas['SourceFileBatchReceiptRead'];
export type StagedSourceFileReceipt = Schemas['SourceFileReceiptRead'];
export type StationChannel = Schemas['StationChannelRead'];
export type AssayReaderName = Schemas['AssayReaderKeys']['reader'];
export type AssayReaderOptions =
  | Schemas['CedexBioHtOptions']
  | Schemas['ViCellXrOptions']
  | Schemas['NucleoViewOptions'];

const StageReceiptChecks = z.looseObject({
  operation: z.literal('source_files.stage'),
  committed_at: DatetimeSchema,
  result: z.looseObject({ kind: z.literal('staged_source_file') }),
});

/** The table to draft from: a workbook's sheet and a one-based header row, null for the proposer's. */
export interface TableChoice {
  sheet: string | null;
  headerRow: number | null;
}

function parseLayoutFields(value: unknown): LayoutFields {
  const parsed = LayoutFieldsSchema.safeParse(value);
  if (!parsed.success) throw new ValidationError('Response validation failed', parsed.error);
  return parsed.data;
}

export function parseProfileDocument<T extends { layout: unknown; channels: ChannelRules }>({
  layout,
  channels,
  ...fields
}: T) {
  const parsed = ChannelRulesSchema.safeParse(channels);
  if (!parsed.success) throw new ValidationError('Response validation failed', parsed.error);
  return { ...fields, layout: parseLayoutFields(layout), channels: parsed.data };
}

export const sourceFilesAPI = {
  stage: (file: File, key: string, config: RequestConfig = {}) => {
    const formData = new FormData();
    formData.append('file', file);
    return openapiRequest(
      'post',
      '/api/source-files',
      { body: formData, params: { header: { 'Idempotency-Key': key } } },
      { ...config, schema: StageReceiptChecks }
    );
  },

  remove: (id: string, key: string) =>
    openapiRequest('delete', '/api/source-files/{source_file_id}', {
      params: { path: { source_file_id: id }, header: { 'Idempotency-Key': key } },
    }),

  get: (id: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-files/{source_file_id}',
      { params: { path: { source_file_id: id } }, cache: 'no-store' },
      config
    ),

  inspect: async (id: string, choice: TableChoice, config: RequestConfig = {}) => {
    const inspection = await openapiRequest(
      'get',
      '/api/source-files/{source_file_id}/inspection',
      {
        params: {
          path: { source_file_id: id },
          query: { sheet: choice.sheet ?? undefined, header_row: choice.headerRow ?? undefined },
        },
      },
      { ...config, params: undefined }
    );
    if (!inspection) return inspection;
    const { proposal } = inspection;
    return {
      ...inspection,
      proposal: proposal && {
        ...proposal,
        fields: parseLayoutFields(proposal.fields),
        questions: proposal.questions.map((question) => ({
          ...question,
          options: question.options.map((option) => ({
            ...option,
            sets: parseLayoutFields(option.sets),
          })),
        })),
      },
      matches: inspection.matches.map((match) => ({
        ...match,
        next_revision: match.next_revision && parseProfileDocument(match.next_revision),
      })),
    };
  },

  preview: (
    id: string,
    body: { layout_profile: LayoutFields; channels: ChannelRules; timezone: string | null },
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/source-files/{source_file_id}/preview',
      {
        params: { path: { source_file_id: id } },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      { ...config, schema: PreviewReadChecks }
    ),

  specifiedSchema: (
    id: string,
    body: Schemas['SpecifiedSchemaRequest'],
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/source-files/{source_file_id}/specified-schema',
      { params: { path: { source_file_id: id } }, body },
      config
    ),

  ambrChannels: (id: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-files/{source_file_id}/ambr-channels',
      { params: { path: { source_file_id: id } } },
      config
    ),

  assayReaderKeys: (id: string, reader: AssayReaderName, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-files/{source_file_id}/assay-reader-keys',
      { params: { path: { source_file_id: id }, query: { reader } } },
      { ...config, params: undefined }
    ),

  series: (id: string, body: { layout_profile: LayoutFields }, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-files/{source_file_id}/series',
      {
        params: { path: { source_file_id: id } },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  split: (id: string, body: SourceFileSplitBody, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-files/{source_file_id}/split',
      {
        params: { path: { source_file_id: id }, header: { 'Idempotency-Key': key } },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  readSplit: (splitId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-file-splits/{split_id}',
      { params: { path: { split_id: splitId } } },
      config
    ),

  list: (
    params: {
      source_profile_revision_id?: string;
      inbox?: boolean;
      inbox_path?: string;
      limit: number;
      cursor?: string;
    },
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/source-files',
      { params: { query: params }, cache: 'no-store' },
      { ...config, params: undefined }
    ),

  count: (params: { source_profile_revision_id: string }, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-files/count',
      { params: { query: params }, cache: 'no-store' },
      { ...config, params: undefined }
    ),

  planBatch: (body: SourceFileBatchBody, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-file-batches',
      {
        params: { header: { 'Idempotency-Key': key } },
        body,
        headers: { 'Content-Type': 'application/json' },
      },
      config
    ),

  ingestBatch: (batchId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/source-file-batches/{batch_id}/ingest',
      { params: { path: { batch_id: batchId } } },
      { ...config, body: undefined }
    ),

  readBatch: (batchId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/source-file-batches/{batch_id}',
      { params: { path: { batch_id: batchId } }, cache: 'no-store' },
      config
    ),
};
