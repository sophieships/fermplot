import type {
  LayoutProposal,
  LayoutQuestion,
  PreviewSeries,
  SourceFileInspection,
} from '@/lib/api/endpoints/source-files';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

export type LayoutAnswers = Readonly<Record<string, string>>;
type FieldValue = LayoutFields[string];

/** `profile` is null until every question has an answer grammar 1 can read. */
export interface LayoutDraft {
  fields: LayoutFields;
  profile: LayoutFields | null;
  unreadable: string | null;
  unknownQuestion: boolean;
}

export interface ElapsedSpan {
  firstRow: number;
  lastRow: number;
  length: number;
}

const QUESTION_HEADINGS: Readonly<Record<LayoutQuestion['kind'], string>> = {
  table: 'Table',
  decimal: 'Decimal separator',
  time_encoding: 'Time encoding',
  date_order: 'Date order',
  elapsed_unit: 'Elapsed time unit',
  time_column: 'Time column',
  identifier: 'Constant column',
  series: 'Series',
  shape: 'Table shape',
  sample_result: 'Which row counts for this sample?',
  unread_rows: 'Rows with no time',
};

const TIME_KINDS: ReadonlySet<LayoutQuestion['kind']> = new Set([
  'time_encoding',
  'date_order',
  'elapsed_unit',
]);
export const UNIT_HOURS: ReadonlyMap<string, number> = new Map([
  ['s', 1 / 3600],
  ['min', 1 / 60],
  ['h', 1],
  ['d', 24],
]);
const SPAN_UNITS: readonly [string, number][] = [
  ['d', 24],
  ['h', 1],
  ['min', 1 / 60],
];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const NUMERIC_DATE = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?:[ T]+(.+))?$/;

export function asRecord(value: FieldValue | undefined): LayoutFields | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

function columnRole(fields: LayoutFields, position: number): LayoutFields | null {
  return asRecord(
    Array.isArray(fields.columns) ? fields.columns[position] : fields[`columns.${position}`]
  );
}

export function answerSlots(question: LayoutQuestion): (number | null)[] {
  return question.per_column ? question.columns : [null];
}

export function questionHeading(kind: LayoutQuestion['kind']): string | undefined {
  return Object.hasOwn(QUESTION_HEADINGS, kind) ? QUESTION_HEADINGS[kind] : undefined;
}

export function answerKey(question: LayoutQuestion, column: number | null): string {
  return column === null ? question.id : `${question.id}:${column}`;
}

/** A per-column slot drops the options that set other columns only; an unreadable one stays. */
export function slotOptions(question: LayoutQuestion, column: number | null) {
  if (column === null) return question.options;
  return question.options.filter(
    (option) =>
      Object.hasOwn(option.sets, `columns.${column}`) || Object.keys(option.sets).length === 0
  );
}

export function applies(question: LayoutQuestion, fields: LayoutFields) {
  return (
    question.kind !== 'sample_result' ||
    question.evidence.every(
      (cell) =>
        columnRole(fields, cell.column)?.role !== 'series_key' ||
        asRecord(fields.series)?.select === cell.text
    )
  );
}

function profileDocument(fields: LayoutFields): LayoutFields {
  const document: LayoutFields = {};
  const nested: Record<string, LayoutFields> = {};
  for (const [path, value] of Object.entries(fields)) {
    const dot = path.indexOf('.');
    const head = dot < 0 ? path : path.slice(0, dot);
    if (dot < 0) document[head] = value;
    else if (head !== 'columns') nested[head] = { ...nested[head], [path.slice(dot + 1)]: value };
  }
  const find = fields['header.find'];
  const width = Array.isArray(find) ? find.length : 0;
  const columns = Array.from(
    { length: width },
    (_, position) => fields[`columns.${position}`] ?? null
  );
  if (fields['header.unnamed']) {
    const clock = columns.findIndex((role) => asRecord(role)?.role === 'time');
    return {
      ...document,
      ...nested,
      columns: columns.map((role) => role ?? { role: 'value', time_column: clock }),
    };
  }
  return { ...document, ...nested, columns };
}

/** The profile the proposal's settled fields and the chosen options give, as `answer()` builds it. */
export function draftLayout(proposal: LayoutProposal, answers: LayoutAnswers): LayoutDraft {
  const fields: LayoutFields = { ...proposal.fields };
  let unanswered = false;
  let unreadable: string | null = null;
  let unknownQuestion = false;
  let clock: number | null = null;
  for (const decision of proposal.defaults ?? []) {
    const option = decision.options.find((item) => item.id === answers[decision.id]);
    if (!option) continue;
    Object.assign(fields, option.sets);
    if (decision.kind === 'time_column') {
      clock = decision.columns.find((p) => columnRole(fields, p)?.role === 'time') ?? null;
    }
  }
  for (const question of proposal.questions) {
    if (!applies(question, fields)) continue;
    if (question.options[0]?.id === 'unplaced' && !fields.series) continue;
    if (questionHeading(question.kind) === undefined) {
      unknownQuestion = true;
      continue;
    }
    for (const column of answerSlots(question)) {
      const chosen = answers[answerKey(question, column)];
      const option = question.options.find((candidate) => candidate.id === chosen);
      if (!option) {
        unanswered = true;
        continue;
      }
      const path = `columns.${column}`;
      const sets =
        column === null
          ? option.sets
          : Object.hasOwn(option.sets, path)
            ? { [path]: option.sets[path] }
            : {};
      if (Object.keys(sets).length === 0) unreadable ??= option.label;
      for (const [path, value] of Object.entries(sets)) {
        const role = asRecord(value);
        fields[path] =
          path.startsWith('columns.') && role?.series
            ? { ...asRecord(fields[path]), ...role }
            : value;
      }
    }
  }
  if (clock !== null) {
    for (const [path, value] of Object.entries(fields)) {
      const role = asRecord(value);
      if (path.startsWith('columns.') && role?.role === 'value') {
        fields[path] = { ...role, time_column: clock };
      }
    }
  }
  const profile =
    unknownQuestion || unanswered || unreadable !== null ? null : profileDocument(fields);
  return { fields, profile, unreadable, unknownQuestion };
}

export function timeColumns(draft: LayoutDraft, proposal: LayoutProposal): ReadonlySet<number> {
  const asked = proposal.questions.filter((question) => TIME_KINDS.has(question.kind));
  const marked = new Set(asked.flatMap((question) => question.columns));
  for (const position of marked) {
    const role = columnRole(draft.fields, position);
    if (role !== null && role.role !== 'time') marked.delete(position);
  }
  const find = draft.fields['header.find'];
  const width = Array.isArray(find) ? find.length : 0;
  for (let position = 0; position < width; position += 1) {
    if (columnRole(draft.fields, position)?.role === 'time') marked.add(position);
  }
  return marked;
}

/** A numeric date read day first or month first, with the month named so the two differ. */
export function readDate(text: string, optionId: string): string | null {
  const match = NUMERIC_DATE.exec(text.trim());
  if (!match) return null;
  const [day, month, yearPart] =
    optionId === 'year_first'
      ? [match[3], match[2], match[1]]
      : optionId === 'day_first'
        ? [match[1], match[2], match[3]]
        : [match[2], match[1], match[3]];
  const name = MONTHS[Number(month) - 1];
  if (!name || Number(day) < 1) return null;
  const year = yearPart.length === 2 ? (Number(yearPart) < 30 ? '20' : '19') + yearPart : yearPart;
  return `${Number(day)} ${name} ${year}${match[4] ? `, ${match[4]}` : ''}`;
}

function readNumber(text: string, decimal: string): number | null {
  const trimmed = text.trim();
  if (trimmed === '' || (decimal === ',' && trimmed.includes('.'))) return null;
  const value = Number(decimal === ',' ? trimmed.replace(',', '.') : trimmed);
  return Number.isFinite(value) ? value : null;
}

/** The span of a column's numbers in the sampled rows, in the column's own unit. */
export function sampleSpan(
  sample: SourceFileInspection['sample'],
  column: number,
  fields: LayoutFields
): ElapsedSpan | null {
  const [header, ...rows] = sample;
  if (!header) return null;
  const unitsRow = fields.units === 'row_below_header' ? header.row + 1 : null;
  const decimal = fields['number.decimal'] === ',' ? ',' : '.';
  const read = rows.flatMap((line) => {
    const value = line.row === unitsRow ? null : readNumber(line.cells[column] ?? '', decimal);
    return value === null ? [] : [{ row: line.row, value }];
  });
  if (read.length < 2) return null;
  const values = read.map((cell) => cell.value);
  return {
    firstRow: read[0].row,
    lastRow: read[read.length - 1].row,
    length: Math.max(...values) - Math.min(...values),
  };
}

/** The whole file's span on an elapsed clock, in its own unit, from a preview read under `fields`. */
export function previewSpan(
  series: PreviewSeries[],
  column: number,
  fields: LayoutFields
): ElapsedSpan | null {
  const time = asRecord(columnRole(fields, column)?.time);
  const hours = typeof time?.unit === 'string' ? UNIT_HOURS.get(time.unit) : undefined;
  const own = series.filter(
    (candidate) => columnRole(fields, candidate.column_position)?.time_column === column
  );
  if (hours === undefined || own.length === 0) return null;
  const first = own.map((one) => one.first).reduce((a, b) => (b.time_hours < a.time_hours ? b : a));
  const last = own.map((one) => one.last).reduce((a, b) => (b.time_hours > a.time_hours ? b : a));
  return {
    firstRow: first.row,
    lastRow: last.row,
    length: (last.time_hours - first.time_hours) / hours,
  };
}

export function formatSpan(hours: number): string {
  const [unit, size] = SPAN_UNITS.find(([, size]) => hours >= 2 * size) ?? ['s', 1 / 3600];
  return `${formatMeasurementValue(hours / size)} ${unit}`;
}
