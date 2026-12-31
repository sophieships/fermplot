import type { SetupFields } from '@/lib/api/endpoints/run-setups';

export const MAX_RUNS = 24;
export const columns = [
  ['temperature_c', 'Temperature (°C)'],
  ['ph', 'pH'],
  ['agitation_rpm', 'Agitation (rpm)'],
  ['medium', 'Medium'],
  ['strain', 'Strain'],
] as const;
type Column = (typeof columns)[number][0];
export type SetupRow = Record<Column, string>;

export function setupRow(fields: SetupFields): SetupRow {
  return {
    temperature_c: String(fields.temperature_c ?? ''),
    ph: String(fields.ph ?? ''),
    agitation_rpm: String(fields.agitation_rpm ?? ''),
    medium: fields.medium ?? '',
    strain: fields.strain ?? '',
  };
}

export function cellError(field: Column, input: string) {
  const value = input.trim();
  if (!value) return null;
  if (field === 'strain' || field === 'medium') {
    const max = field === 'strain' ? 200 : 255;
    return value.length > max ? `Use at most ${max} characters.` : null;
  }
  const number = Number(value);
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value) || !Number.isFinite(number))
    return 'Enter a number without units.';
  if (field === 'temperature_c' && number <= -273.15) return 'Enter more than −273.15 °C.';
  if (field === 'ph' && (number < 0 || number > 14)) return 'Enter 0 to 14.';
  if (field === 'agitation_rpm' && number < 0) return 'Enter 0 or more.';
  return null;
}

export function readFields(row: SetupRow, tags: string[], feeds: string): SetupFields {
  return {
    temperature_c: row.temperature_c.trim() ? Number(row.temperature_c) : null,
    ph: row.ph.trim() ? Number(row.ph) : null,
    agitation_rpm: row.agitation_rpm.trim() ? Number(row.agitation_rpm) : null,
    medium: row.medium.trim() || null,
    strain: row.strain.trim() || null,
    planned_feeds: feeds.trim() || null,
    tags,
  };
}

export function pasteCells(
  rows: SetupRow[],
  base: SetupRow,
  start: number,
  column: number,
  visible: readonly (typeof columns)[number][],
  text: string
) {
  const cells = text
    .replace(/\r\n?/g, '\n')
    .replace(/\n$/, '')
    .split('\n')
    .map((line) => line.split('\t'));
  if (start + cells.length > MAX_RUNS) return 'Paste up to 24 runs at a time.';
  if (cells.some((line) => column + line.length > visible.length))
    return 'Too many columns. Start further left or paste fewer columns.';
  const next = rows.slice();
  for (const [offset, line] of cells.entries()) {
    const row = { ...(rows[start + offset] ?? base) };
    for (const [index, value] of line.entries()) row[visible[column + index][0]] = value.trim();
    next[start + offset] = row;
  }
  return next;
}
