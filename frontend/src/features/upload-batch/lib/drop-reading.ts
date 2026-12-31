import { isAssayReader, type ReadAs, readAsLabel } from '@/features/upload';
import {
  type AssayReaderName,
  type AssayReaderOptions,
  type SourceFileInspection,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { type FileKind, uploadAPI } from '@/lib/api/endpoints/upload';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';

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
  seriesConfirmed?: boolean;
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
  if (isAPIError(error) && problemCode(error.body) === 'run_name_taken')
    return 'This run name is in use. Pick the existing run or change the name.';
  if (isAPIError(error) && error.status === 413)
    return 'Too large to read. Split the file and try again.';
  return getApiErrorMessage(error);
}

export function duplicateFiles(files: File[], readings: Map<File, Reading>) {
  const retries = new Set(
    [...readings.values()]
      .filter((read) => read.failedRun && !read.queued)
      .map((read) => read.digest)
  );
  const seen = new Set<string>();
  const duplicates = new Set<File>();
  for (const file of files) {
    const read = readings.get(file);
    if (!read?.digest || read.error || read.duplicate) continue;
    if (read.rejected || (read.queued && retries.has(read.digest))) continue;
    if (seen.has(read.digest)) duplicates.add(file);
    seen.add(read.digest);
  }
  return duplicates;
}

export async function readDrop(file: File, id: string): Promise<Reading> {
  const detail = await sourceFilesAPI.get(id, { retry: dropRetry });
  const previous = detail.ingested_source;
  const row = {
    id,
    digest: detail.sha256,
    failedRun: previous?.status === 'failed' ? previous.run_id : undefined,
  };
  if (/\.zip$/i.test(file.name))
    return { ...row, error: 'Upload this ambr station package separately to confirm its clock.' };
  if (previous && previous.status !== 'failed')
    return { ...row, duplicate: previous.run_id, processing: previous.status === 'processing' };
  const header = /\.(txt|csv)$/i.test(file.name)
    ? await uploadAPI.inferFileKind(file, { retry: dropRetry })
    : null;
  if (header?.reader && isAssayReader(header.reader)) {
    return { ...row, kind: header.reader };
  }
  const plain = header?.file_kind && /\.csv$/i.test(file.name) ? header.file_kind : undefined;
  let inspection: SourceFileInspection;
  try {
    inspection = await sourceFilesAPI.inspect(
      id,
      { sheet: null, headerRow: null },
      { retry: dropRetry }
    );
  } catch (error) {
    if (!plain || !isAPIError(error) || error.status !== 413) throw error;
    return { ...row, kind: plain };
  }
  const matched = inspection.matches.length || inspection.library?.length;
  const unmapped = plain === 'timeseries' && inspection.has_resolved_metric === false;
  const kind = matched || unmapped || header?.suggestion ? 'layout' : (plain ?? 'layout');
  const error = !matched && !header?.suggestion && !plain ? inspection.refusal?.message : undefined;
  return { ...row, inspection, kind, suggestion: header?.suggestion ?? undefined, error };
}
