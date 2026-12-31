import type { SourceFileInspection, SourceFilePreview } from '@/lib/api/endpoints/source-files';
import { cn } from '@/lib/utils';

const BLOCK_LABELS = { selected: 'Selected', other: 'Other vessel', unread: 'Unread block' };

function columnLetter(column: number): string {
  let name = '';
  for (let i = column; i > 0; i = Math.floor((i - 1) / 26)) {
    name = String.fromCharCode(65 + ((i - 1) % 26)) + name;
  }
  return name;
}

function rowLabel(
  row: number,
  header: number,
  units: number | null,
  unread: ReadonlySet<number>
): string | null {
  if (row === header) return row === 0 ? 'Columns' : 'Header';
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
  across,
  unreadSample,
  timeColumns,
  coordinates = false,
  blocks = [],
}: {
  sample: SourceFileInspection['sample'];
  headerRow: number | null;
  unitsRow: number | null;
  unreadRows: ReadonlySet<number>;
  across?: number;
  unreadSample: SourceFileInspection['sample'];
  timeColumns: ReadonlySet<number>;
  coordinates?: boolean;
  blocks?: NonNullable<SourceFilePreview['accounting']>['block_sample'];
}) {
  if (across !== undefined && sample.length) {
    const [labels, ...points] = sample;
    return (
      <div className="max-h-80 overflow-auto rounded-md border">
        <table
          aria-label="Time across columns"
          className="w-full border-collapse font-mono text-xs"
        >
          <thead>
            <tr className="bg-muted">
              <th className="p-2">Row</th>
              <th className="p-2 text-left">Channel</th>
              {points.map((point) => (
                <th key={point.row} className="p-2 text-right">
                  {columnLetter(point.row)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {labels.cells.map((name, index) => (
              <tr
                key={index}
                className={cn('border-t', index === 0 && 'bg-primary/10 font-semibold')}
              >
                <th scope="row" className="px-2 py-1">
                  {across + index + 1}
                </th>
                <td className="px-2 py-1 whitespace-nowrap">{name}</td>
                {points.map((point) => (
                  <td key={point.row} className="px-2 py-1 text-right whitespace-nowrap">
                    {point.cells[index]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  const lines = blocks.length ? blocks : sample;
  const header = lines[0] ?? unreadSample[0];
  if (!header) return null;
  const preamble = blocks.length || !sample.length ? 0 : (headerRow ?? header.row) - 1;
  const byRow = new Map(blocks.map((line) => [line.row, line]));
  const sampled = new Set(lines.map((line) => line.row));
  const past = unreadSample.filter((line) => !sampled.has(line.row));
  return (
    <div className="max-h-96 overflow-auto rounded-md border">
      <table aria-label="Source rows" className="w-full border-collapse font-mono text-xs">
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
          {[...lines, ...past].map((line) => {
            const inSample = sampled.has(line.row);
            const block = byRow.get(line.row);
            const label = inSample
              ? rowLabel(
                  line.row,
                  blocks.length && headerRow ? headerRow : header.row,
                  unitsRow,
                  unreadRows
                )
              : null;
            const unread = !inSample || label === 'Unread' || (block && block.scope !== 'selected');
            return (
              <tr
                key={line.row}
                className={cn(
                  'border-t',
                  unread ? 'text-muted-foreground italic' : label && 'bg-muted font-semibold'
                )}
              >
                <th
                  scope="row"
                  className={cn(
                    'px-2 py-1 text-right font-normal',
                    !unread && 'text-muted-foreground'
                  )}
                >
                  {coordinates && label && `${line.row} · `}
                  {label ?? line.row}
                  {block && (
                    <span className="block whitespace-nowrap">
                      {block.scope === 'outside'
                        ? 'Outside blocks'
                        : `${BLOCK_LABELS[block.scope]} · ${block.marker}`}
                    </span>
                  )}
                  {!inSample && <span className="sr-only"> Unread</span>}
                </th>
                {line.cells.map((cell, position) => (
                  <td
                    key={position}
                    className={cn(
                      'whitespace-nowrap px-2 py-1',
                      timeColumns.has(position) && !unread && 'bg-primary/10'
                    )}
                  >
                    {cell}
                    {label === 'Header' &&
                      timeColumns.has(position) &&
                      (!coordinates || cell.toLowerCase() !== 'time') && (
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
