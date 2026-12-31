import { z } from 'zod';
import { asRecord, fileKindOf, isAssayReader, type ReviewFile } from '@/features/upload';
import {
  type AssayReaderName,
  type SourceFileInspection,
  type SourceProfileMatch,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import { readStored, readStoredJson, signedInStorageKey } from '@/lib/storage';
import { type RunIndex } from './batch-rows';
import {
  acceptsCsv,
  dropRetry,
  fileProblem,
  type Method,
  type Reading,
  type TrackDrop,
} from './drop-reading';

export interface Assignment {
  file: ReviewFile;
  read: Reading;
  name: string;
  key: string;
  runId?: string;
  method: Method;
}

export function freshName(name: string, runs: RunIndex) {
  for (let number = 2; ; number++) {
    const suffix = ' (' + number + ')';
    const candidate = name.slice(0, 255 - suffix.length) + suffix;
    if (!runs.has(candidate)) return candidate;
  }
}

const storedAnalytes = z.record(z.string(), z.string().min(1).nullable());

export async function analyzerChoice(scope: string, id: string, reader: AssayReaderName) {
  const { keys } = await sourceFilesAPI.assayReaderKeys(id, reader, { retry: dropRetry });
  const signature = JSON.stringify([reader, keys.map(({ key, unit }) => [key, unit]).sort()]);
  const slot = signedInStorageKey(scope, 'analyzer.' + signature);
  const saved = storedAnalytes.safeParse(readStoredJson(slot)).data;
  const valid =
    saved &&
    keys.length === Object.keys(saved).length &&
    keys.every(({ key }) => Object.hasOwn(saved, key)) &&
    Object.values(saved).some(Boolean);
  const method: Method | undefined = valid
    ? { kind: 'assay', reader: { reader, analytes: saved } }
    : undefined;
  return { slot, method };
}

export function csvSlot(scope: string, file: ReviewFile, read: Reading) {
  const fingerprint = read.inspection?.layout_fingerprint;
  if (
    !fingerprint ||
    !/\.csv$/i.test(file.name) ||
    read.suggestion ||
    read.inspection?.matches.length ||
    read.inspection?.library?.length
  )
    return null;
  return signedInStorageKey(scope, 'csv-reader.' + fingerprint);
}

export async function resolveReading(
  file: ReviewFile,
  read: Reading,
  scope: string,
  timezone: string,
  track: TrackDrop
): Promise<Reading> {
  if (read.duplicate || read.error) return read;
  if (
    read.inspection?.has_resolved_metric === false &&
    read.kind === 'layout' &&
    !read.inspection.matches.length
  )
    return read;
  const slot = csvSlot(scope, file, read);
  const saved = slot && readStored(slot);
  if ((saved === 'assay' || saved === 'timeseries') && acceptsCsv(read, saved))
    return { ...read, kind: saved, method: { kind: saved } };
  if ((read.kind === 'assay' || read.kind === 'timeseries') && acceptsCsv(read, read.kind))
    return { ...read, method: { kind: read.kind } };
  if (read.kind && isAssayReader(read.kind))
    return { ...read, ...(await analyzerChoice(scope, read.id, read.kind)) };
  const matches = read.inspection?.matches.filter((match) => match.kind === 'exact') ?? [];
  if (matches.length !== 1 || read.inspection?.matches_limited) return read;
  const { method, verify } = await profileMethod(matches[0], timezone, track);
  const failure = await verify(read.id);
  if (failure) return { ...read, failure };
  const inspection = await methodInspection(read.id, read.inspection, method, track);
  return { ...read, inspection, method };
}

export async function methodInspection(
  id: string,
  inspection: SourceFileInspection | undefined,
  method: Method,
  track: TrackDrop
) {
  if (
    !method.sheet ||
    (inspection?.container?.kind === 'workbook' && inspection.container.sheet === method.sheet)
  )
    return inspection;
  return sourceFilesAPI.inspect(
    id,
    { sheet: method.sheet, headerRow: null },
    { retry: dropRetry },
    track(id, 'inspection', method.sheet)
  );
}

export async function profileMethod(
  { profile, sheet }: SourceProfileMatch,
  timezone: string,
  track: TrackDrop
) {
  const revision = await sourceProfilesAPI.revision(profile.id, profile.revision.id, {
    retry: dropRetry,
  });
  const selected = asRecord(revision.layout.series)?.select;
  const method: Method = {
    kind: fileKindOf(revision.layout),
    revision: revision.id,
    profileName: profile.name,
    sheet,
    series: typeof selected === 'string' ? selected : undefined,
  };
  async function verify(id: string) {
    try {
      const preview = await sourceFilesAPI.preview(
        id,
        {
          layout_profile: revision.layout,
          channels: revision.channels,
          timezone: timezone || null,
        },
        { retry: dropRetry },
        track(id, 'preview', revision.id, timezone)
      );
      return preview.refusal?.message;
    } catch (error) {
      logError(error, { operation: 'previewDropLayout' });
      return fileProblem(error);
    }
  }
  return { method, verify };
}

export async function importRow(
  row: Assignment,
  timezone: string,
  key: string,
  signal: AbortSignal
) {
  const body = new FormData();
  body.set('staged_file_id', row.read.id);
  body.set('timezone', timezone);
  body.set('file_kind', row.method.kind);
  if (row.runId) body.set('run_id', row.runId);
  else body.set('new_run_name', row.name);
  if (row.runId && row.runId === row.read.failedRun) body.set('force_reprocess', 'true');
  if (row.method.reader) body.set('assay_reader', JSON.stringify(row.method.reader));
  if (row.method.revision) body.set('source_profile_revision_id', row.method.revision);
  return uploadAPI.plain(body, key, { signal, retry: { times: 5, delay: 5000 } });
}
