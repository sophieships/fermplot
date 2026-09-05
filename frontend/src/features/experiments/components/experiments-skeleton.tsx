import { cn } from '@/lib/utils';

// At the real row height and column widths: nothing may reflow when data arrives.
const COLUMN_WIDTHS = [320, 96, 72, 112, 112] as const;
const CELL_WIDTHS = [180, 60, 28, 84, 84] as const;

function Bar({ className, width }: { className?: string; width: number }) {
  return <span className={cn('bg-muted block h-3 rounded', className)} style={{ width }} />;
}

export function ExperimentsTableSkeleton({ rows = 12 }: { rows?: number }) {
  return (
    <div
      className="bg-card flex h-full min-h-0 flex-col overflow-hidden rounded-lg border"
      data-testid="experiments-table-skeleton"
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
              {CELL_WIDTHS.map((width, index) => (
                <th
                  key={`${width}-${index}`}
                  className="px-2.5 pb-2 align-bottom shadow-[inset_0_-1px_0_var(--border)]"
                >
                  <Bar width={Math.min(width, 64)} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: rows }, (_, row) => (
              <tr key={row} className="h-[46px]">
                {CELL_WIDTHS.map((width, index) => (
                  <td key={`${width}-${index}`} className="border-b px-2.5">
                    <Bar width={width} />
                    {index === 0 ? <Bar className="mt-[5px] h-2.5" width={240} /> : null}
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

export function ExperimentsSkeleton() {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4" data-testid="experiments-skeleton">
      <div className="flex flex-wrap items-center gap-2">
        <Bar className="h-8 rounded-md" width={264} />
        <Bar className="h-8 rounded-md" width={168} />
      </div>
      <div className="min-h-0 flex-1">
        <ExperimentsTableSkeleton />
      </div>
    </div>
  );
}
