import { z } from 'zod';
import { asRecord, fileKindOf, isAssayReader } from '@/features/upload';
import {
  type AssayReaderName,
  type SourceFileInspection,
  type SourceProfileMatch,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { readStored, readStoredJson, signedInStorageKey } from '@/lib/storage';
import { fileStem, type RunIndex } from './batch-rows';
import { dropRetry, type Method, type Reading } from './drop-reading';

export interface Assignment {
  file: File;
  read: Reading;
  name: string;
  runId?: string;
  method: Method;
}

const reactor = /^(?:br|[rvf]|run|vessel|reactor)[ _-]?\d+[a-z]?$/i;

export function proposedRun(path: string, inspection: SourceFileInspection | undefined) {
  const parts = path.split('/');
  const stem = fileStem(parts.pop() ?? '');
  const short = stem.replace(
    /[ _.-]+(controller|offline|online|samples?|assay|analy[sz]er|cedex|counts|data|export)([ _.-].*)?$/i,
    ''
  );
  const sheet = inspection?.container?.kind === 'workbook' ? inspection.container.sheet : '';
  const folders = parts
    .map((part) => part.replace(/\.zip$/i, ''))
    .filter((part) => reactor.test(part));
  const direct = [short, sheet].filter((value) => reactor.test(value));
  const vessels = inspection?.vessels ?? [];
  const candidates = new Set([...vessels, ...direct, ...folders]);
  if (candidates.size > 1) return { name: '', folderOnly: false };
  if (vessels.length || direct.length) return { name: vessels[0] ?? direct[0], folderOnly: false };
  if (folders.length) return { name: folders[0], folderOnly: true };
  return { name: short, folderOnly: false, fromFileName: true };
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

export function csvSlot(scope: string, file: File, read: Reading) {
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

export async function resolveReading(file: File, read: Reading, scope: string): Promise<Reading> {
  if (read.duplicate || read.error) return read;
  const slot = csvSlot(scope, file, read);
  const saved = slot && readStored(slot);
  if (saved === 'assay' || saved === 'timeseries')
    return { ...read, kind: saved, method: { kind: saved } };
  if (read.kind === 'assay' || read.kind === 'timeseries')
    return { ...read, method: { kind: read.kind } };
  if (read.kind && isAssayReader(read.kind))
    return { ...read, ...(await analyzerChoice(scope, read.id, read.kind)) };
  const matches = read.inspection?.matches.filter((match) => match.kind === 'exact') ?? [];
  if (matches.length !== 1 || read.inspection?.matches_limited) return read;
  return { ...read, method: await profileMethod(matches[0]) };
}

export async function profileMethod({ profile }: SourceProfileMatch): Promise<Method> {
  const revision = await sourceProfilesAPI.revision(profile.id, profile.revision.id, {
    retry: dropRetry,
  });
  const selected = asRecord(revision.layout.series)?.select;
  return {
    kind: fileKindOf(revision.layout),
    revision: revision.id,
    profileName: profile.name,
    series: typeof selected === 'string' ? selected : undefined,
  };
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
  if (row.method.reader) body.set('assay_reader', JSON.stringify(row.method.reader));
  if (row.method.revision) body.set('source_profile_revision_id', row.method.revision);
  return uploadAPI.plain(body, key, { signal, retry: { times: 5, delay: 5000 } });
}
