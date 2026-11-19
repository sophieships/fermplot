import type { SourceFileInspection } from '@/lib/validation/source-files.schema';
import { cn } from '@/lib/utils';

function rowLabel(
  row: number,
  header: number,
  units: number | null,
  unread: ReadonlySet<number>
): string | null {
  if (row === header) return 'Header';
  if (row === units) return 'Units';
  return unread.has(row) ? 'Unread' : null;
}

/**
 * The file's own first rows, with the header, units and unread rows and the time columns marked,
 * then each unread row past them under its row number.
 */
export function LayoutReviewCells({
  sample,
  headerRow,
  unitsRow,
  unreadRows,
  unreadSample,
  timeColumns,
}: {
  sample: SourceFileInspection['sample'];
  headerRow: number | null;
  unitsRow: number | null;
  unreadRows: ReadonlySet<number>;
  unreadSample: SourceFileInspection['sample'];
  timeColumns: ReadonlySet<number>;
}) {
  const header = sample[0];
  if (!header) return null;
  const preamble = (headerRow ?? header.row) - 1;
  const sampled = new Set(sample.map((line) => line.row));
  const past = unreadSample.filter((line) => !sampled.has(line.row));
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
          {[...sample, ...past].map((line) => {
            const inSample = sampled.has(line.row);
            const label = inSample ? rowLabel(line.row, header.row, unitsRow, unreadRows) : null;
            const unread = !inSample || label === 'Unread';
            return (
              <tr
                key={line.row}
                className={cn(
                  'border-t',
                  unread ? 'text-muted-foreground/60 italic' : label && 'bg-muted font-semibold'
                )}
              >
                <th
                  scope="row"
                  className={cn(
                    'px-2 py-1 text-right font-normal',
                    !unread && 'text-muted-foreground'
                  )}
                >
                  {label ?? line.row}
                  {!inSample && <span className="sr-only"> Unread</span>}
                </th>
                {line.cells.map((cell, position) => (
                  <td
                    // biome-ignore lint/suspicious/noArrayIndexKey: a cell is its column position
                    key={position}
                    className={cn(
                      'whitespace-nowrap px-2 py-1',
                      timeColumns.has(position) && !unread && 'bg-primary/10'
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
