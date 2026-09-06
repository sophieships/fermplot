'use client';

import { cn } from '@/lib/utils';
import type { PlateFormat } from '@/lib/validation/screening.schema';
import { plateColumns, plateRows, wellAt } from '../lib/screening-plate';

export interface PlateEntry {
  /** What this position is, read out with the coordinate; never conveyed by fill alone. */
  text: string;
  glyph: string;
  className: string;
}

/**
 * The spatial reading of one plate. Every cell keeps a 32 px minimum, so a 384 plate is wider
 * than a phone: the grid scrolls inside its own focusable region rather than widening the page,
 * and `PlateList` carries the same positions in a linear table for anyone not reading a grid.
 */
export function PlateGrid({
  format,
  plateKey,
  entries,
  emptyText,
}: {
  format: PlateFormat;
  plateKey: string;
  entries: ReadonlyMap<string, PlateEntry>;
  emptyText: string;
}) {
  const rows = plateRows(format);
  const columns = plateColumns(format);
  return (
    <div
      tabIndex={0}
      role="region"
      aria-label={`Plate ${plateKey} map`}
      data-testid="plate-grid-scroll"
      className="overflow-x-auto rounded-md border focus-visible:ring-ring/50 focus-visible:ring-[3px] focus-visible:outline-none"
    >
      <table className="w-max border-separate border-spacing-[2px] p-2 text-xs">
        <caption className="sr-only">
          {`Plate ${plateKey}, ${format} positions. Each cell names its coordinate and its state.`}
        </caption>
        <thead>
          <tr>
            <th scope="col" className="size-8">
              <span className="sr-only">Row</span>
            </th>
            {columns.map((column) => (
              <th
                key={column}
                scope="col"
                className="text-muted-foreground size-8 min-w-8 font-mono font-normal tabular-nums"
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row}>
              <th
                scope="row"
                className="text-muted-foreground size-8 min-w-8 font-mono font-normal"
              >
                {row}
              </th>
              {columns.map((column) => {
                const well = wellAt(row, column);
                const entry = entries.get(well);
                return (
                  <td key={well} className="p-0">
                    <div
                      data-testid={`plate-cell-${plateKey}-${well}`}
                      data-well-text={entry?.text ?? emptyText}
                      className={cn(
                        'flex size-8 min-h-8 min-w-8 items-center justify-center rounded-[3px] border text-[11px] leading-none',
                        entry?.className ?? 'border-border/60 bg-muted/40 text-muted-foreground/60'
                      )}
                    >
                      <span aria-hidden="true">{entry?.glyph ?? ''}</span>
                      <span className="sr-only">{`${well}: ${entry?.text ?? emptyText}`}</span>
                    </div>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
