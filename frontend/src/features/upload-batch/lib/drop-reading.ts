import { isAssayReader, type ReadAs, type ReviewFile, readAsLabel } from '@/features/upload';
import { inferFileKind } from '@/lib/api/endpoints/infer-file-kind';
import {
  type AssayReaderName,
  type AssayReaderOptions,
  type ReviewTracker,
  type SourceFileInspection,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import type { FileKind } from '@/lib/api/endpoints/upload';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';
import { type LayoutFields, LayoutFieldsSchema } from '@/lib/validation/source-files.schema';
import type { DropItem } from './drop';

export type Method = {
  kind: FileKind;
  revision?: string;
  profileName?: string;
  sheet?: string | null;
  series?: string;
  reader?: AssayReaderOptions;
};

export const dropRetry = {
  times: 5,
  delay: 5000,
  shouldRetry: (error: unknown) => isAPIError(error) && error.status === 429,
};

export interface Reading {
  id: string;
  digest: string;
  method?: Method;
  slot?: string;
  answered?: boolean;
  seriesConfirmed?: string;
  sharedRun?: number;
  selected?: boolean;
  duplicateName?: string;
  partial?: { layout: LayoutFields; labels: string[] };
  name?: string;
  runId?: string;
  failure?: string;
  queued?: string;
  splitId?: string;
  rejected?: boolean;
  jobId?: string | null;
  inspection?: SourceFileInspection;
  duplicate?: string;
  processing?: boolean;
  failedRun?: string;
  kind?: ReadAs;
  suggestion?: AssayReaderName;
  error?: string;
}

export function readingLabel(read: Reading) {
  const { inspection, kind, suggestion } = read;
  if (read.method?.profileName) return read.method.profileName;
  if (kind && kind !== 'layout') return readAsLabel(kind);
  const exact = inspection?.matches.filter((item) => item.kind === 'exact') ?? [];
  if (exact.length === 1) return exact[0].profile.name;
  if (exact.length > 1) return 'Several saved layouts';
  const builtIn = inspection?.library?.[0];
  if (builtIn) return builtIn.name + (builtIn.exact ? '' : ' (possible match)');
  if (suggestion) return readAsLabel(suggestion) + ' (possible match)';
  if (inspection?.matches[0]) return inspection.matches[0].profile.name + ' (possible match)';
  if (kind) return readAsLabel(kind);
  return 'Unknown layout';
}

export function fileProblem(error: unknown) {
  if (isAPIError(error)) {
    const code = problemCode(error.body);
    if (code) return importText(code);
    if (error.status === 413) return importText('upload_too_large');
  }
  return getApiErrorMessage(error);
}

export function duplicateFiles(items: DropItem[], readings: Map<ReviewFile, Reading>) {
  const retries = new Set(
    [...readings.values()]
      .filter((read) => read.failedRun && !read.queued)
      .map((read) => read.digest)
  );
  const seen = new Map<string, DropItem>();
  const duplicates = new Map<ReviewFile, string>();
  for (const item of items) {
    if (!('file' in item)) continue;
    const { file } = item;
    const read = readings.get(file);
    if (!read?.digest || read.error) continue;
    if (read.rejected || (read.queued && retries.has(read.digest))) continue;
    const original = seen.get(read.digest);
    if (original && (!read.partial || item.dropId === original.dropId))
      duplicates.set(file, original.path);
    else seen.set(read.digest, item);
  }
  return duplicates;
}

export function acceptsCsv(read: Reading, kind: ReadAs) {
  return (
    (kind === 'assay' || kind === 'timeseries') &&
    read.inspection?.accepted_readers?.includes(kind) &&
    !(kind === 'timeseries' && read.inspection.has_resolved_metric === false)
  );
}

export type TrackDrop = (id: string, ...request: unknown[]) => ReviewTracker;

export async function readDrop(file: ReviewFile, id: string, track: TrackDrop): Promise<Reading> {
  const detail = await sourceFilesAPI.get(id, { retry: dropRetry });
  const previous = detail.ingested_source;
  const row = {
    id,
    digest: detail.sha256,
    failedRun: previous?.status === 'failed' ? previous.run_id : undefined,
  };
  if (/\.zip$/i.test(file.name)) return { ...row, error: importText('drop_ambr_clock') };
  if (previous && previous.status !== 'failed')
    return {
      ...row,
      duplicate: previous.run_id,
      duplicateName: previous.name,
      partial: detail.imported_series
        ? {
            layout: LayoutFieldsSchema.parse(detail.imported_series.layout),
            labels: detail.imported_series.labels,
          }
        : undefined,
      processing: previous.status === 'processing',
    };
  const header =
    'staged' in file
      ? detail.inbox
      : /\.(txt|csv)$/i.test(file.name)
        ? await inferFileKind(file, { retry: dropRetry })
        : null;
  if (header?.reader && isAssayReader(header.reader)) {
    return { ...row, kind: header.reader };
  }
  const plain = header?.file_kind && /\.csv$/i.test(file.name) ? header.file_kind : undefined;
  const inspection = await sourceFilesAPI.inspect(
    id,
    { sheet: null, headerRow: null },
    {
      retry: dropRetry,
      headers: plain === 'timeseries' ? { Prefer: 'return=representation' } : {},
    },
    track(id, 'inspection', null)
  );
  const matched = inspection.matches.length || inspection.library?.length;
  const unmapped = plain && !acceptsCsv({ ...row, inspection }, plain);
  const kind = matched || unmapped || header?.suggestion ? 'layout' : (plain ?? 'layout');
  const error =
    !matched && !header?.suggestion && !plain && inspection.refusal
      ? importText(inspection.refusal.code)
      : undefined;
  return { ...row, inspection, kind, suggestion: header?.suggestion ?? undefined, error };
}
