import { isAssayReader, type ReadAs, readAsLabel } from '@/features/upload';
import {
  type AssayReaderName,
  type SourceFileInspection,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';

export interface Reading {
  id: string;
  digest: string;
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
  const exact = inspection?.matches.filter((item) => item.kind === 'exact') ?? [];
  if (exact.length === 1) return exact[0].profile.name;
  if (exact.length > 1) return 'Several saved layouts';
  const builtIn = inspection?.library?.[0];
  if (builtIn) return builtIn.name + (builtIn.exact ? '' : ' (possible match)');
  if (suggestion) return readAsLabel(suggestion) + ' (possible match)';
  if (kind) return readAsLabel(kind);
  return inspection?.matches[0]?.profile.name ?? 'Unknown layout';
}

export function fileProblem(error: unknown) {
  if (isAPIError(error)) {
    const code = problemCode(error.body);
    if (code) return importText(code);
    if (error.status === 413) return importText('upload_too_large');
  }
  return getApiErrorMessage(error);
}

export function duplicateFiles(files: File[], readings: Map<File, Reading>) {
  const seen = new Set<string>();
  const duplicates = new Set<File>();
  for (const file of files) {
    const read = readings.get(file);
    if (!read?.digest || read.error || read.duplicate) continue;
    if (seen.has(read.digest)) duplicates.add(file);
    seen.add(read.digest);
  }
  return duplicates;
}

export async function readDrop(file: File, id: string): Promise<Reading> {
  const detail = await sourceFilesAPI.get(id);
  const previous = detail.ingested_source;
  const row = {
    id,
    digest: detail.sha256,
    failedRun: previous?.status === 'failed' ? previous.run_id : undefined,
  };
  if (previous && previous.status !== 'failed')
    return { ...row, duplicate: previous.run_id, processing: previous.status === 'processing' };
  const header = /\.(txt|csv)$/i.test(file.name) ? await uploadAPI.inferFileKind(file) : null;
  if (header?.reader && isAssayReader(header.reader)) {
    return { ...row, kind: header.reader };
  }
  const plain = header?.file_kind && /\.csv$/i.test(file.name) ? header.file_kind : undefined;
  let inspection: SourceFileInspection;
  try {
    inspection = await sourceFilesAPI.inspect(id, { sheet: null, headerRow: null });
  } catch (error) {
    if (!plain || !isAPIError(error) || error.status !== 413) throw error;
    return { ...row, kind: plain };
  }
  const matched = inspection.matches.length || inspection.library?.length;
  const kind = matched || header?.suggestion ? 'layout' : (plain ?? 'layout');
  const error =
    !matched && !header?.suggestion && !plain && inspection.refusal
      ? importText(inspection.refusal.code)
      : undefined;
  return { ...row, inspection, kind, suggestion: header?.suggestion ?? undefined, error };
}
