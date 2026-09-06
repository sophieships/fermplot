import type { CultureWellState, PlateFormat } from '@/lib/validation/screening.schema';

const PLATE_GEOMETRY: Record<PlateFormat, { rows: string; columns: number }> = {
  '96': { rows: 'ABCDEFGH', columns: 12 },
  '384': { rows: 'ABCDEFGHIJKLMNOP', columns: 24 },
};

export function plateRows(format: PlateFormat): string[] {
  return [...PLATE_GEOMETRY[format].rows];
}

export function plateColumns(format: PlateFormat): number[] {
  return Array.from({ length: PLATE_GEOMETRY[format].columns }, (_, index) => index + 1);
}

/**
 * `A1`, `a01` and `A01` are one coordinate, as `_canonical_well` reads them. Returns null
 * for anything that is not a letter and one or two digits; whether a coordinate exists on
 * the declared format is the server's verdict, not this function's.
 */
export function canonicalWell(raw: string): string | null {
  const match = /^([A-Za-z])(\d{1,2})$/.exec(raw.trim());
  if (!match) return null;
  return `${match[1].toUpperCase()}${match[2].padStart(2, '0')}`;
}

export function wellAt(row: string, column: number): string {
  return `${row}${String(column).padStart(2, '0')}`;
}

/** The state text a cell announces. Never the fill alone: every cell also carries a glyph. */
export const WELL_STATE_LABEL: Record<CultureWellState, string> = {
  unoccupied: 'Unoccupied — no active planned unit sits here',
  planned_unexecuted: 'Planned, not executed — this is the only importable state',
  executed_no_result: 'Executed, no assay result yet',
  executed_with_result: 'Executed, with an assay result',
};

export const WELL_STATE_SHORT: Record<CultureWellState, string> = {
  unoccupied: 'Unoccupied',
  planned_unexecuted: 'Planned',
  executed_no_result: 'Executed',
  executed_with_result: 'Result',
};

export const WELL_STATE_GLYPH: Record<CultureWellState, string> = {
  unoccupied: '·',
  planned_unexecuted: '○',
  executed_no_result: '◐',
  executed_with_result: '●',
};

export const WELL_STATE_CLASS: Record<CultureWellState, string> = {
  unoccupied: 'border-dashed border-muted-foreground/50 text-muted-foreground',
  planned_unexecuted: 'border-info/40 bg-info-bg text-info',
  executed_no_result: 'border-status-running/40 bg-status-running-bg text-status-running',
  executed_with_result: 'border-success/40 bg-success-bg text-success',
};

export const WELL_STATE_ORDER: CultureWellState[] = [
  'planned_unexecuted',
  'unoccupied',
  'executed_no_result',
  'executed_with_result',
];

export function countWellStates(
  cells: readonly { state: CultureWellState }[]
): Record<CultureWellState, number> {
  const counts: Record<CultureWellState, number> = {
    unoccupied: 0,
    planned_unexecuted: 0,
    executed_no_result: 0,
    executed_with_result: 0,
  };
  for (const cell of cells) counts[cell.state] += 1;
  return counts;
}
