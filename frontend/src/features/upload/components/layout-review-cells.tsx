import type { SourceFileInspection } from '@/lib/validation/source-files.schema';
import { cn } from '@/lib/utils';

function rowLabel(row: number, header: number, units: number | null): string | null {
  if (row === header) return 'Header';
  return row === units ? 'Units' : null;
}

/** The file's own first rows, with the header and units rows and the time columns marked. */
export function LayoutReviewCells({
  sample,
  headerRow,
  unitsRow,
  timeColumns,
}: {
  sample: SourceFileInspection['sample'];
  headerRow: number | null;
  unitsRow: number | null;
  timeColumns: ReadonlySet<number>;
}) {
  const header = sample[0];
  if (!header) return null;
  const preamble = (headerRow ?? header.row) - 1;
  return (
    <div className="max-h-96 overflow-auto rounded-md border">
      <table className="w-full border-collapse font-mono text-xs">
        <tbody>
          {preamble > 0 && (
            <tr className="text-muted-foreground/60">
              <th scope="row" className="px-2 py-1 text-right font-normal">
                {preamble > 1 ? `1–${preamble}` : '1'}
              </th>
              <td colSpan={header.cells.length} className="px-2 py-1 italic">
                Preamble
              </td>
            </tr>
          )}
          {sample.map((line) => {
            const label = rowLabel(line.row, header.row, unitsRow);
            return (
              <tr key={line.row} className={cn('border-t', label && 'bg-muted font-semibold')}>
                <th scope="row" className="text-muted-foreground px-2 py-1 text-right font-normal">
                  {label ?? line.row}
                </th>
                {line.cells.map((cell, position) => (
                  <td
                    // biome-ignore lint/suspicious/noArrayIndexKey: a cell is its column position
                    key={position}
                    className={cn(
                      'whitespace-nowrap px-2 py-1',
                      timeColumns.has(position) && 'bg-primary/10'
                    )}
                  >
                    {cell}
                    {label === 'Header' && timeColumns.has(position) && (
                      <span className="text-primary ml-1 font-sans">Time</span>
                    )}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
