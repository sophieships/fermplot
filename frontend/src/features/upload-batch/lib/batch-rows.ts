import {
  type ChosenRun,
  placeProblems,
  SPLIT_ROW_MESSAGES,
  type SplitPlace,
} from '@/features/upload/lib/layout-split';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { StagedSourceFile } from '@/lib/api/endpoints/source-files';
import type {
  BatchRowBody,
  SourceFileBatchBody,
} from '@/lib/validation/source-file-batches.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

export interface BatchRow {
  file: StagedSourceFile;
  place: SplitPlace;
  zone: string | null;
}

/** Each run of the workspace under its exact name. */
export type RunIndex = ReadonlyMap<string, readonly ChosenRun[]>;

const RUN_PAGE = 200;

export const BATCH_ROW_MESSAGES: Readonly<Record<string, string>> = {
  ...SPLIT_ROW_MESSAGES,
  source_file_repeated: 'Another row reads this file.',
  layout_not_matched: 'This file no longer matches the revision.',
  destination_required: 'Choose a destination.',
  duplicate_ingested: 'Already ingested',
  duplicate_staged: 'Already staged',
  staged_file_missing: 'The staged file is gone.',
};

export function batchHref(profileId: string, revisionId: string, batchId?: string): string {
  const query = new URLSearchParams({
    revision: revisionId,
    ...(batchId ? { batch: batchId } : {}),
  });
  return `/data-library/source-profiles/${encodeURIComponent(profileId)}/batch?${query}`;
}

export function fileStem(name: string): string {
  return name.replace(/\.[^.]+$/, '');
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/**
 * A timestamp column needs a zone: three of its formats never carry an offset, a workbook
 * date never does, and the layout does not say whether an `iso8601` column's cells do.
 */
export function asksTimezone(layout: LayoutFields): boolean {
  const columns = Array.isArray(layout.columns) ? layout.columns : [];
  return columns.some(
    (column) =>
      isRecord(column) &&
      column.role === 'time' &&
      isRecord(column.time) &&
      column.time.kind === 'timestamp'
  );
}

/** Every run of the workspace under its exact name. */
export async function loadRunIndex(): Promise<RunIndex> {
  const index = new Map<string, ChosenRun[]>();
  for (let offset = 0; ; offset += RUN_PAGE) {
    const page = await runsAPI.list({ sort: 'name', order: 'asc', limit: RUN_PAGE, offset });
    for (const { id, name } of page.runs)
      index.set(name, [...(index.get(name) ?? []), { id, name }]);
    if (page.runs.length < RUN_PAGE || offset + RUN_PAGE >= page.total) return index;
  }
}

/** One existing run of that name is that run, none is a new run by it, several are left open. */
export function placeForRun(name: string, runs: RunIndex): SplitPlace {
  const found = runs.get(name) ?? [];
  if (found.length === 1) return { kind: 'run', run: found[0] };
  return found.length === 0 ? { kind: 'new', name } : { kind: 'none' };
}

/** What keeps each file from being sent: no place, or a new run or unit another row names. */
export function rowProblems(rows: readonly BatchRow[]): ReadonlyMap<string, string> {
  const placed = rows.filter((row) => row.file.duplicate === null);
  const named = placed.map(({ file, place }) => ({ label: file.id, place }));
  const problems = new Map(placeProblems(named, true));
  for (const { label, place } of named) {
    if (place.kind === 'none') problems.set(label, 'Choose a destination.');
  }
  return problems;
}

/** Why the batch cannot be ingested yet, said next to the held action, or null. */
export function holdReason(rows: readonly BatchRow[], problems: ReadonlyMap<string, string>) {
  const count = (test: (row: BatchRow, problem: string | undefined) => boolean) =>
    rows.filter((row) => test(row, problems.get(row.file.id))).length;
  const open = count((row, problem) => problem !== undefined && row.place.kind === 'none');
  const shared = count((_, problem) => problem === SPLIT_ROW_MESSAGES.run_name_repeated);
  if (rows.length === 0) return 'No staged file matches this revision.';
  if (rows.every((row) => row.file.duplicate !== null)) {
    return rows.every(({ file }) => file.duplicate === 'ingested' || file.duplicate === 'staged')
      ? 'Every file is already ingested or staged.'
      : 'No files can be ingested.';
  }
  if (open > 0) return `${open} ${open === 1 ? 'file needs' : 'files need'} a destination.`;
  if (shared > 0) return `${shared} files share a new run name.`;
  return problems.size > 0 ? 'Fix the marked rows.' : null;
}

/** The plan command's body: files to ingest in table order, and the tag of each unit's study. */
export function batchRequest(
  revisionId: string,
  rows: readonly BatchRow[],
  zone: string | null
): SourceFileBatchBody {
  const etags: Record<string, string> = {};
  const sent = rows
    .filter(({ file }) => file.duplicate === null)
    .map(({ file, place, zone: own }): BatchRowBody => {
      const row = { source_file_id: file.id, timezone: zone && (own ?? zone) };
      if (place.kind === 'new') return { ...row, new_run_name: place.name.trim() };
      if (place.kind === 'run' && place.run) return { ...row, run_id: place.run.id };
      if (place.kind !== 'unit' || !place.unit) return row;
      const { experimentId, unitId, etag } = place.unit;
      etags[experimentId] = etag;
      return { ...row, destination: { experiment_id: experimentId, unit_id: unitId } };
    });
  return { source_profile_revision_id: revisionId, rows: sent, experiment_etags: etags };
}
