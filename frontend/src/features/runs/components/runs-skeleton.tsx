import { cn } from '@/lib/utils';

/**
 * The loading state, which is the loaded grid with its text taken out.
 *
 * Static, and at the real row heights: the spec is explicit that nothing reflows when data
 * arrives, so a pulsing block of a different size is worse than no placeholder at all. The
 * column widths are the table's own, so the header does not jump sideways either.
 */
const COLUMN_WIDTHS = [36, 204, 92, 112, 88, 100] as const;

/** What a bar in each column looks like: width in px, or `full` for the run name. */
const CELL_WIDTHS = [16, 132, 72, 84, 62, 0] as const;

function Bar({ className, width }: { className?: string; width: number }) {
  if (width === 0) return null;
  return <span className={cn('bg-muted block h-3 rounded', className)} style={{ width }} />;
}

export function RunsTableSkeleton({ rows = 12 }: { rows?: number }) {
  return (
    <div
      className="bg-card flex min-h-0 flex-col overflow-hidden rounded-lg border"
      data-testid="runs-table-skeleton"
      aria-busy="true"
    >
      <div className="min-h-0 flex-1 overflow-hidden">
        <table className="w-full table-fixed border-separate border-spacing-0">
          <colgroup>
            {COLUMN_WIDTHS.map((width, index) => (
              <col key={`${width}-${index}`} style={{ width }} />
            ))}
          </colgroup>
          <thead>
            <tr className="h-[46px]">
              {COLUMN_WIDTHS.map((width, index) => (
                <th
                  key={`${width}-${index}`}
                  className="px-2.5 pb-2 align-bottom shadow-[inset_0_-1px_0_var(--border)]"
                >
                  <Bar width={Math.min(CELL_WIDTHS[index], 64)} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: rows }, (_, row) => (
              <tr key={row} className="h-[38px]">
                {CELL_WIDTHS.map((width, index) => (
                  <td key={`${width}-${index}`} className="border-b px-2.5">
                    <Bar width={width} />
                    {index === 1 ? <Bar className="mt-[5px] h-2.5" width={84} /> : null}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="h-11 shrink-0 border-t" />
    </div>
  );
}

/**
 * The chrome and the grid, with their text taken out.
 *
 * Rendered under the real page header rather than instead of it: the route knows its own
 * name before any request answers, and a title that appears a beat after the page did is
 * a page that looks broken.
 */
export function RunsSkeleton() {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4" data-testid="runs-skeleton">
      <div className="shrink-0 space-y-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <Bar className="h-[26px]" width={132} />
          <Bar className="h-[26px]" width={186} />
          <Bar className="h-[26px]" width={150} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Bar className="h-8 rounded-md" width={264} />
          <Bar className="h-8 rounded-md" width={196} />
          <span className="flex-1" />
          <Bar className="h-8 rounded-md" width={124} />
        </div>
      </div>
      <div className="min-h-0 flex-1">
        <RunsTableSkeleton />
      </div>
    </div>
  );
}
