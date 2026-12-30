import { z } from 'zod';
import { plannedUnitLabel } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import type { SplitPlace } from '@/features/upload/lib/layout-split';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { type Experiment, experimentsAPI } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { loadRunIndex, placeForRun } from './batch-rows';

const PAGE = 200;
const NOWHERE: SplitPlace = { kind: 'none' };

const FillRowSchema = z.object({
  file: z.string().trim().min(1),
  run: z.string().trim().min(1),
  study: z.string().trim().min(1).nullable(),
});

export type FillRow = z.infer<typeof FillRowSchema>;

interface StudyUnits {
  experimentId: string;
  name: string;
  etag: string;
  units: PlannedUnit[];
}

/**
 * RFC 4180 records: a quoted field may hold commas, doubled quotes and line breaks. A quote left
 * open swallows the records after it, so text after a closing quote is refused as well.
 */
export function parseCsv(text: string): string[][] | string {
  const records: string[][] = [];
  let record: string[] = [];
  let cell = '';
  let quoted = false;
  let closed = false;
  const misquoted = () => `Row ${records.length + 1} of the CSV has a missing or misplaced quote.`;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quoted && char === '"' && text[index + 1] === '"') {
      cell += '"';
      index += 1;
    } else if (char === '"' && (quoted || (cell.trim() === '' && !closed))) {
      if (!quoted) cell = '';
      closed = quoted;
      quoted = !quoted;
    } else if (!quoted && (char === ',' || char === '\n' || char === '\r')) {
      record.push(cell);
      cell = '';
      closed = false;
      if (char !== ',') {
        records.push(record);
        record = [];
        if (char === '\r' && text[index + 1] === '\n') index += 1;
      }
    } else if (closed && char.trim() !== '') {
      return misquoted();
    } else {
      cell += char;
    }
  }
  if (quoted) return misquoted();
  if (cell !== '' || record.length > 0) records.push([...record, cell]);
  return records;
}

/** The CSV's `file name, run[, study]` records after an optional header, or why they cannot fill. */
export function fillRows(text: string): FillRow[] | string {
  const records = parseCsv(text.replace(/^\uFEFF/, ''));
  if (typeof records === 'string') return records;
  const skip = records[0]?.[0]?.trim().toLowerCase() === 'file name' ? 1 : 0;
  const rows: FillRow[] = [];
  const named = new Map<string, number[]>();
  for (let index = skip; index < records.length; index += 1) {
    const [file = '', run = '', study = ''] = records[index];
    if (!file.trim() && !run.trim() && !study.trim()) continue;
    const parsed = FillRowSchema.safeParse({ file, run, study: study.trim() || null });
    if (!parsed.success) return `Row ${index + 1} of the CSV needs a file name and a run.`;
    rows.push(parsed.data);
    named.set(parsed.data.file, [...(named.get(parsed.data.file) ?? []), index + 1]);
  }
  for (const [file, at] of named) {
    if (at.length > 1) return `Rows ${at.join(', ')} of the CSV name the same file: ${file}.`;
  }
  return rows.length > 0 ? rows : 'The CSV has no rows.';
}

/** The studies of that exact name: all of them, or the first two or more found. */
async function studiesNamed(name: string): Promise<Experiment[]> {
  const found: Experiment[] = [];
  let total: number | null = null;
  for (let offset = 0; ; offset += PAGE) {
    const page = await experimentsAPI.list({ search: name, limit: PAGE, offset });
    // A match that appears or disappears between pages shifts the rows after it.
    if (total !== null && page.total !== total) {
      throw new Error('Studies changed while they were read. Fill again.');
    }
    total = page.total;
    found.push(...page.experiments.filter((experiment) => experiment.name.trim() === name));
    if (found.length > 1 || page.experiments.length < PAGE || offset + PAGE >= total) return found;
  }
}

async function studyNamed(name: string): Promise<StudyUnits | null> {
  const found = await studiesNamed(name);
  if (found.length !== 1) return null;
  const [study] = found;
  const etag = experimentEtag(study);
  const units: PlannedUnit[] = [];
  for (let offset = 0; ; offset += PAGE) {
    const read = await experimentDesignAPI.units(study.id, { limit: PAGE, offset });
    if (read.etag !== etag) {
      throw new Error('A study changed while its units were read. Fill again.');
    }
    units.push(...read.data.units);
    if (read.data.units.length < PAGE || units.length >= read.data.total) break;
  }
  return { experimentId: study.id, name: experimentDisplayName(study), etag, units };
}

function unitPlace(study: StudyUnits | null | undefined, name: string): SplitPlace {
  const found = study?.units.filter((unit) => unit.label?.trim() === name) ?? [];
  if (!study || found.length !== 1) return NOWHERE;
  const [unit] = found;
  const label = `${study.name} · ${plannedUnitLabel(unit)}`;
  return {
    kind: 'unit',
    unit: { experimentId: study.experimentId, unitId: unit.id, label, etag: study.etag },
  };
}

/** Where each named file goes: a unit of its study when it names one, else as `{run}` resolves. */
export async function csvPlaces(rows: readonly FillRow[]): Promise<Map<string, SplitPlace>> {
  const runs = rows.some((row) => row.study === null) ? await loadRunIndex() : new Map();
  const studies = new Map<string, StudyUnits | null>();
  for (const { study } of rows) {
    if (study !== null && !studies.has(study)) studies.set(study, await studyNamed(study));
  }
  return new Map(
    rows.map(({ file, run, study }) => [
      file,
      study === null ? placeForRun(run, runs) : unitPlace(studies.get(study), run),
    ])
  );
}
