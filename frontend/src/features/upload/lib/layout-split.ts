import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import type { SourceFileSplitBody, SplitRowBody } from '@/lib/validation/source-file-splits.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { REJECTION_MESSAGES } from './upload-destination';

export const SPLIT_OPERATION = 'source_files.split';
export const SPLIT_DUPLICATE_MESSAGE = 'This file matches an ingested source';

export interface ChosenRun {
  id: string;
  name: string;
}

interface ChosenUnit {
  experimentId: string;
  unitId: string;
  label: string;
  etag: string;
}

export type SplitPlace =
  | { kind: 'none' }
  | { kind: 'new'; name: string }
  | { kind: 'run'; run: ChosenRun | null }
  | { kind: 'unit'; unit: ChosenUnit | null };

export interface SplitRow {
  label: string;
  rowCount: number;
  place: SplitPlace;
}

export const SPLIT_ROW_MESSAGES: Readonly<Record<string, string>> = {
  ...REJECTION_MESSAGES,
  series_not_in_file: 'This series is not in the file.',
  series_repeated: 'Another row reads this series.',
  run_repeated: 'Another row reads into this run.',
  unit_repeated: 'Another row reads into this planned unit.',
  run_name_repeated: 'Another row names this new run.',
  run_name_taken: 'A run already has this name.',
  run_name_invalid: 'Name the new run.',
};

function isRecord(value: unknown): value is LayoutFields {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** The settled profile with no series selected, or null when it names no series to split by. */
export function splitLayout(profile: LayoutFields): LayoutFields | null {
  const columns = Array.isArray(profile.columns) ? profile.columns : [];
  const keyed = columns.some(
    (role) => isRecord(role) && (role.role === 'series_key' || typeof role.series === 'string')
  );
  return profile.target === 'timeseries' && (keyed || profile.blocks)
    ? { ...profile, series: null }
    : null;
}

export function splitSheets(
  profile: LayoutFields,
  inspection: SourceFileInspection
): LayoutFields | null {
  const { container, groups, sheets } = inspection;
  if (
    container?.kind !== 'workbook' ||
    profile.target !== 'timeseries' ||
    profile.unread_rows ||
    profile.series ||
    splitLayout(profile)
  )
    return null;
  const header = isRecord(profile.header) ? profile.header : null;
  if (!header || header.unnamed || header.repeat || typeof header.across === 'number') return null;
  const names = groups.find((group) => group.includes(container.sheet));
  const read = sheets
    .filter(
      (sheet) => names?.includes(sheet.name) && !sheet.hidden && !sheet.unlikely && !sheet.refusal
    )
    .map((sheet) => ({ marker: sheet.name }));
  return read.length > 1 && read.some((item) => item.marker === container.sheet)
    ? { ...profile, series: null, blocks: { source: 'sheets', read } }
    : null;
}

export function skippedSheets(profile: LayoutFields, inspection: SourceFileInspection) {
  if (!isRecord(profile.blocks) || profile.blocks.source !== 'sheets') return [];
  const included = new Set(
    Array.isArray(profile.blocks.read)
      ? profile.blocks.read.map((part: unknown) => (isRecord(part) ? part.marker : null))
      : []
  );
  return inspection.sheets
    .filter((sheet) => !included.has(sheet.name))
    .map((sheet) => ({
      name: sheet.name,
      reason: sheet.hidden
        ? 'Hidden sheet'
        : (sheet.refusal?.message ??
          (sheet.unlikely ? 'No matching table' : 'Different columns or units')),
    }));
}

function placeKey(place: SplitPlace, runsShared: boolean): string | null {
  if (place.kind === 'new') return `new:${place.name.trim()}`;
  if (place.kind === 'run') return runsShared ? null : place.run && `run:${place.run.id}`;
  if (place.kind === 'unit') return place.unit && `unit:${place.unit.unitId}`;
  return null;
}

function ownProblem(place: SplitPlace): string | null {
  if (place.kind === 'new' && place.name.trim() === '') return SPLIT_ROW_MESSAGES.run_name_invalid;
  if (place.kind === 'run' && place.run === null) return 'Choose a run.';
  if (place.kind === 'unit' && place.unit === null) return 'Choose a planned unit.';
  return null;
}

const REPEATED: Readonly<Record<SplitPlace['kind'], string>> = {
  none: '',
  new: SPLIT_ROW_MESSAGES.run_name_repeated,
  run: SPLIT_ROW_MESSAGES.run_repeated,
  unit: SPLIT_ROW_MESSAGES.unit_repeated,
};

const STUDY_CHANGED = 'This study changed between choices. Choose its units again.';

/** The revision tags each study's chosen units were read at. */
function studyTags(places: readonly SplitPlace[]): ReadonlyMap<string, ReadonlySet<string>> {
  const tags = new Map<string, Set<string>>();
  for (const place of places) {
    if (place.kind !== 'unit' || !place.unit) continue;
    const { experimentId, etag } = place.unit;
    tags.set(experimentId, (tags.get(experimentId) ?? new Set()).add(etag));
  }
  return tags;
}

/** The one tag of each placed unit's study. Throws when a study's units were read at several. */
export function experimentEtags(places: readonly SplitPlace[]): Record<string, string> {
  return Object.fromEntries(
    [...studyTags(places)].map(([experimentId, tags]) => {
      const [etag, ...others] = tags;
      if (others.length > 0) throw new Error(STUDY_CHANGED);
      return [experimentId, etag];
    })
  );
}

/**
 * What keeps each row from being sent: an unfinished place, one another row also names, or a unit
 * of a study whose chosen units were read at different revisions.
 * With `runsShared`, several rows may read into one existing run.
 */
export function placeProblems(
  rows: readonly Pick<SplitRow, 'label' | 'place'>[],
  runsShared = false
): ReadonlyMap<string, string> {
  const named = new Map<string, number>();
  for (const { place } of rows) {
    const key = placeKey(place, runsShared);
    if (key !== null) named.set(key, (named.get(key) ?? 0) + 1);
  }
  const tags = studyTags(rows.map(({ place }) => place));
  const problems = new Map<string, string>();
  for (const { label, place } of rows) {
    const key = placeKey(place, runsShared);
    const repeated = key !== null && (named.get(key) ?? 0) > 1;
    const study = place.kind === 'unit' && place.unit ? tags.get(place.unit.experimentId) : null;
    const problem =
      ownProblem(place) ??
      (repeated ? REPEATED[place.kind] : null) ??
      (study && study.size > 1 ? STUDY_CHANGED : null);
    if (problem !== null) problems.set(label, problem);
  }
  return problems;
}

/** The split command's body: each row with a place, in file order, and its studies' tags. */
export function splitRequest(
  rows: readonly SplitRow[],
  profile: LayoutFields,
  timezone: string | null
): SourceFileSplitBody {
  const sent = rows.flatMap(({ label: series, place }): SplitRowBody[] => {
    if (place.kind === 'new') return [{ series, new_run_name: place.name.trim() }];
    if (place.kind === 'run' && place.run) return [{ series, run_id: place.run.id }];
    if (place.kind !== 'unit' || !place.unit) return [];
    const { experimentId, unitId } = place.unit;
    return [{ series, destination: { experiment_id: experimentId, unit_id: unitId } }];
  });
  return {
    layout_profile: profile,
    timezone,
    rows: sent,
    experiment_etags: experimentEtags(rows.map(({ place }) => place)),
  };
}
