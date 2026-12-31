import type { SetupFields } from '@/lib/api/endpoints/run-setups';
import { parseCsv } from '@/lib/parse-csv';

export const MAX_RUNS = 24;
export const columns = [
  ['temperature_c', 'Temperature (°C)'],
  ['ph', 'pH'],
  ['agitation_rpm', 'Agitation (rpm)'],
  ['medium', 'Medium'],
  ['strain', 'Strain'],
] as const;
type Column = (typeof columns)[number][0];
export type SetupRow = Record<Column, string> & { pasted?: Partial<Record<Column, boolean>> };

export function setupRow(fields: SetupFields): SetupRow {
  return {
    temperature_c: String(fields.temperature_c ?? ''),
    ph: String(fields.ph ?? ''),
    agitation_rpm: String(fields.agitation_rpm ?? ''),
    medium: fields.medium ?? '',
    strain: fields.strain ?? '',
  };
}

function ambiguous(value: string) {
  return /^[+-]?[1-9]\d{0,2}[.,]\d{3}$/.test(value);
}

export function cellError(field: Column, row: SetupRow) {
  const value = row[field].trim();
  if (!value) return null;
  if (field === 'strain' || field === 'medium') {
    const max = field === 'strain' ? 200 : 255;
    return value.length > max ? `Use at most ${max} characters.` : null;
  }
  if (row.pasted?.[field] && ambiguous(value)) {
    return `Did you mean ${Number(value.replace(',', '.'))} or ${value.replace(/[.,]/, '')}? Retype the number.`;
  }
  if (value.includes(',')) return 'Use a decimal point and no thousands separators.';
  const number = Number(value);
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value) || !Number.isFinite(number))
    return 'Enter a number without units.';
  if (field === 'temperature_c' && number <= -273.15) return 'Enter more than −273.15 °C.';
  if (field === 'ph' && (number < 0 || number > 14)) return 'Enter 0 to 14.';
  if (field === 'agitation_rpm' && number < 0) return 'Enter 0 or more.';
  return null;
}

export function parseTags(tags: string) {
  return tags
    .split('\n')
    .map((tag) => tag.trim())
    .filter(Boolean);
}

export function readFields(
  row: SetupRow,
  tags: string[],
  feeds: string,
  times: string
): SetupFields {
  return {
    temperature_c: row.temperature_c.trim() ? Number(row.temperature_c) : null,
    ph: row.ph.trim() ? Number(row.ph) : null,
    agitation_rpm: row.agitation_rpm.trim() ? Number(row.agitation_rpm) : null,
    medium: row.medium.trim() || null,
    strain: row.strain.trim() || null,
    planned_feeds: feeds.trim() || null,
    ...(times.trim() ? { planned_sampling_times: times.trim() } : {}),
    tags,
  };
}

export function pasteCells(
  rows: SetupRow[],
  base: SetupRow,
  start: number,
  column: number,
  visible: readonly (typeof columns)[number][],
  text: string,
  many: boolean
) {
  const cells = parseCsv(text.replace(/\r\n?/g, '\n'), '\t');
  if (typeof cells === 'string') return cells;
  while (cells.at(-1)?.every((value) => !value.trim())) cells.pop();
  if (!cells.length) return 'Paste at least one value.';
  if (!many && (cells.length !== 1 || cells[0].length !== 1))
    return 'Paste one value or switch to Many runs.';
  const header = cells[0].map((cell) =>
    columns.find(([, label]) =>
      [label, label.split(' (')[0]].some((name) => name.toLowerCase() === cell.trim().toLowerCase())
    )
  );
  const hasHeader = many && header.every((entry) => entry !== undefined);
  const targets = hasHeader ? header : visible.slice(column);
  if (hasHeader) {
    cells.shift();
    if (!cells.length) return 'Paste at least one run below the header.';
    if (new Set(header).size !== header.length) return 'Use each column name once.';
    if (header.some((entry) => !visible.includes(entry)))
      return 'Choose a setup with an organism to set strains.';
  }
  if (start + cells.length > MAX_RUNS) return 'Paste up to 24 runs at a time.';
  if (cells.some((line) => line.length > targets.length))
    return 'Too many columns. Start further left or paste fewer columns.';
  const next = rows.slice();
  for (const [offset, line] of cells.entries()) {
    const row = { ...(rows[start + offset] ?? base) };
    row.pasted = { ...row.pasted };
    for (const [index, raw] of line.entries()) {
      const key = targets[index][0];
      const value = raw.trim();
      row[key] =
        key !== 'medium' &&
        key !== 'strain' &&
        /^[+-]?\d+,\d+(?:e[+-]?\d+)?$/i.test(value) &&
        !ambiguous(value)
          ? value.replace(',', '.')
          : value;
      row.pasted[key] = true;
    }
    next[start + offset] = row;
  }
  return { rows: next, hasHeader, count: cells.length };
}
