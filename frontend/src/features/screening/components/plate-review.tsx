'use client';

import { cn } from '@/lib/utils';
import type { CultureWellState, PlateCell, PlateFormat } from '@/lib/validation/screening.schema';
import {
  countWellStates,
  WELL_STATE_CLASS,
  WELL_STATE_GLYPH,
  WELL_STATE_LABEL,
  WELL_STATE_ORDER,
  WELL_STATE_SHORT,
} from '../lib/screening-plate';
import { PlateGrid, type PlateEntry } from './plate-grid';

const NOT_IN_FILE = 'not named by this file';

export function WellStateLegend({ counts }: { counts: Record<CultureWellState, number> }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs" data-testid="plate-legend">
      {WELL_STATE_ORDER.map((state) => (
        <li key={state} className="flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className={cn(
              'flex size-4 items-center justify-center rounded-[3px] border text-[10px] leading-none',
              WELL_STATE_CLASS[state]
            )}
          >
            {WELL_STATE_GLYPH[state]}
          </span>
          <span>{WELL_STATE_LABEL[state]}</span>
          <span className="text-muted-foreground font-mono tabular-nums">{counts[state]}</span>
        </li>
      ))}
    </ul>
  );
}

/** One row per position the file names, in reading order: the plate map without the grid. */
function PlateList({
  caption,
  columns,
  rows,
}: {
  caption: string;
  columns: readonly string[];
  rows: readonly { key: string; cells: readonly string[] }[];
}) {
  return (
    <div className="overflow-x-auto rounded-md border">
      <table className="w-full min-w-[32rem] text-sm">
        <caption className="text-muted-foreground px-3 py-2 text-left text-xs">{caption}</caption>
        <thead>
          <tr className="border-b text-left">
            {columns.map((column) => (
              <th key={column} scope="col" className="px-3 py-2 font-medium">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} className="border-b last:border-b-0">
              {row.cells.map((cell, index) => (
                <td
                  key={columns[index]}
                  className={cn('px-3 py-2', index > 0 && 'font-mono text-xs')}
                >
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function byPlate<T extends { plate_key: string }>(items: readonly T[]): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const group = groups.get(item.plate_key);
    if (group) group.push(item);
    else groups.set(item.plate_key, [item]);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

/**
 * The culture plate as the study holds it. Every state comes from the preview, which derives
 * it from the design and the current execution; the view never infers one from a coordinate.
 */
export function CulturePlateReview({
  format,
  cells,
}: {
  format: PlateFormat;
  cells: readonly PlateCell[];
}) {
  if (cells.length === 0) return null;
  return (
    <section aria-labelledby="culture-plate-heading" className="space-y-3">
      <h3 id="culture-plate-heading" className="text-sm font-medium">
        Culture plate map
      </h3>
      <p className="text-muted-foreground text-sm">
        Only a planned, unexecuted well can take an import. Positions this file does not name
        are shown as {NOT_IN_FILE}.
      </p>
      <WellStateLegend counts={countWellStates(cells)} />
      {byPlate(cells).map(([plateKey, plateCells]) => {
        const entries = new Map<string, PlateEntry>(
          plateCells.map((cell) => [
            cell.well,
            {
              text: WELL_STATE_LABEL[cell.state],
              glyph: WELL_STATE_GLYPH[cell.state],
              className: WELL_STATE_CLASS[cell.state],
            },
          ])
        );
        return (
          <div key={plateKey} className="space-y-2">
            <h4 className="font-mono text-xs">{plateKey}</h4>
            <PlateGrid
              format={format}
              plateKey={plateKey}
              entries={entries}
              emptyText={NOT_IN_FILE}
            />
            <PlateList
              caption={`Plate ${plateKey}: every position this file names, as a table.`}
              columns={['Well', 'State', 'Planned unit', 'Execution']}
              rows={[...plateCells]
                .sort((a, b) => a.well.localeCompare(b.well))
                .map((cell) => ({
                  key: cell.well,
                  cells: [
                    cell.well,
                    WELL_STATE_SHORT[cell.state],
                    cell.unit_id ?? '—',
                    cell.run_id ?? '—',
                  ],
                }))}
            />
          </div>
        );
      })}
    </section>
  );
}

export interface AssayWellRow {
  line: number;
  plate_key: string;
  well: string;
  sample: string;
  replicate: string;
}

/**
 * The assay plate as the reviewed file declares it. An assay well is an acquisition of an
 * existing sample, so a cell carries that sample and its technical replicate and nothing
 * else: no run is created here, and a well is never counted as a replicate of a run.
 */
export function AssayPlateReview({
  format,
  rows,
}: {
  format: PlateFormat;
  rows: readonly AssayWellRow[];
}) {
  if (rows.length === 0) return null;
  return (
    <section aria-labelledby="assay-plate-heading" className="space-y-3">
      <h3 id="assay-plate-heading" className="text-sm font-medium">
        Assay plate map
      </h3>
      <p className="text-muted-foreground text-sm">
        Each well is one technical acquisition of an existing sample. Committing this file
        creates no run and no condition, and these wells are not executions of the study.
      </p>
      {byPlate(rows).map(([plateKey, plateRowsForKey]) => {
        const entries = new Map<string, PlateEntry>();
        for (const row of plateRowsForKey) {
          const existing = entries.get(row.well);
          const text = `sample ${row.sample}, technical replicate ${row.replicate}`;
          entries.set(row.well, {
            text: existing ? `${existing.text}; ${text}` : text,
            glyph: '◆',
            className: 'border-info/40 bg-info-bg text-info',
          });
        }
        return (
          <div key={plateKey} className="space-y-2">
            <h4 className="font-mono text-xs">{plateKey}</h4>
            <PlateGrid
              format={format}
              plateKey={plateKey}
              entries={entries}
              emptyText={NOT_IN_FILE}
            />
            <PlateList
              caption={`Plate ${plateKey}: every acquisition this file declares, as a table.`}
              columns={['Row', 'Well', 'Sample', 'Technical replicate']}
              rows={plateRowsForKey.map((row) => ({
                key: `${row.line}`,
                cells: [String(row.line), row.well, row.sample, row.replicate],
              }))}
            />
          </div>
        );
      })}
    </section>
  );
}
