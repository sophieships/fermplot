'use client';

import { StatusBadge } from '@/components/ui/badge';
import { compareHref } from '@/features/experiments/lib/experiment-utils';
import { formatDuration } from '@/features/runs/lib/run-utils';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { formatDate, timestampTitle } from '@/lib/format-timestamp';
import { Link } from '@/lib/navigation';
import { cn } from '@/lib/utils';

interface Column {
  id: string;
  label: string;
  width: number;
  align?: 'right';
  srOnly?: boolean;
}

const COLUMNS: readonly Column[] = [
  { id: 'name', label: 'Run', width: 260 },
  { id: 'status', label: 'Status', width: 96 },
  { id: 'started', label: 'Started', width: 112 },
  { id: 'duration', label: 'Duration', width: 88, align: 'right' },
  { id: 'actions', label: 'Row actions', width: 112, align: 'right', srOnly: true },
];

const MIN_WIDTH = COLUMNS.reduce((total, column) => total + column.width, 0);

const CELL_CLASS =
  'h-inherit truncate border-b px-2.5 py-0 align-middle bg-card group-hover/row:bg-accent/55';
const ROW_LINK_CLASS =
  'text-primary hover:bg-accent focus-visible:ring-ring flex h-[22px] items-center rounded px-1.5 text-xs font-medium outline-none focus-visible:ring-2';

interface ExperimentRunsTableProps {
  runs: readonly RunSummary[];
  loading?: boolean;
  emptyBody?: React.ReactNode;
  footer?: React.ReactNode;
  assignmentAction?: (run: RunSummary) => React.ReactNode;
}

export function ExperimentRunsTable({
  runs,
  loading = false,
  emptyBody,
  footer,
  assignmentAction,
}: ExperimentRunsTableProps) {
  const columns = assignmentAction
    ? [...COLUMNS, { id: 'assignment', label: 'Assignment', width: 120 }]
    : COLUMNS;
  return (
    <div className="bg-card flex min-h-0 flex-col overflow-hidden rounded-lg border">
      <div data-slot="table-container" className="min-h-0 overflow-auto">
        <table
          aria-label="Runs in this experiment"
          aria-busy={loading}
          className="w-full table-fixed border-separate border-spacing-0 text-sm"
          style={{ minWidth: MIN_WIDTH + (assignmentAction ? 120 : 0) }}
        >
          <colgroup>
            {columns.map((column) => (
              <col key={column.id} style={{ width: column.width }} />
            ))}
          </colgroup>
          <thead>
            <tr className="h-[46px]">
              {columns.map((column) => (
                <th
                  key={column.id}
                  scope="col"
                  className={cn(
                    'bg-card text-muted-foreground sticky top-0 z-2 h-[46px] px-2.5 pt-0 pb-2 align-bottom text-xs font-medium',
                    'shadow-[inset_0_-1px_0_var(--border)]',
                    column.align === 'right' ? 'text-right' : 'text-left'
                  )}
                >
                  {column.srOnly ? <span className="sr-only">{column.label}</span> : column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs.length === 0 && emptyBody ? (
              <tr>
                <td colSpan={columns.length} className="p-0">
                  {emptyBody}
                </td>
              </tr>
            ) : (
              runs.map((run) => {
                const second = [run.program, run.site].filter(Boolean).join(' · ');
                return (
                  <tr key={run.id} className="group/row h-[38px]">
                    <td className={CELL_CLASS}>
                      <Link
                        href={`/runs/${run.id}`}
                        // prefetch={false}: there is no loading.tsx above /runs/[id], so Next would
                        // fetch the whole RSC payload for every visible row and the origin sheds
                        // them with 503s.
                        prefetch={false}
                        className="block truncate leading-tight font-medium outline-none hover:underline focus-visible:underline"
                      >
                        {run.name}
                      </Link>
                      {second ? (
                        <span className="text-muted-foreground mt-px block truncate text-xs leading-tight">
                          {second}
                        </span>
                      ) : null}
                    </td>
                    <td className={CELL_CLASS}>
                      <StatusBadge status={run.status} className="h-5 px-2 py-0" />
                    </td>
                    <td className={CELL_CLASS}>
                      <span
                        className="font-mono text-[13px] tabular-nums"
                        title={timestampTitle(run.run_start_ts_utc)}
                      >
                        {formatDate(run.run_start_ts_utc)}
                      </span>
                    </td>
                    <td className={cn(CELL_CLASS, 'text-right font-mono text-[13px] tabular-nums')}>
                      {formatDuration(run.duration_hours ?? undefined)}
                    </td>
                    <td className={cn(CELL_CLASS, 'text-right')}>
                      {/* hover *and* focus-within, never hover-only: keyboard focus must reveal the
                          actions too. */}
                      <span className="flex justify-end gap-0.5 opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
                        <Link href={`/runs/${run.id}`} prefetch={false} className={ROW_LINK_CLASS}>
                          Open
                        </Link>
                        <Link
                          href={compareHref([run.id])}
                          className={ROW_LINK_CLASS}
                          aria-label={`Compare ${run.name}`}
                        >
                          Compare
                        </Link>
                      </span>
                    </td>
                    {assignmentAction && <td className={CELL_CLASS}>{assignmentAction(run)}</td>}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      {footer ? (
        <div className="bg-card flex min-h-11 shrink-0 items-center gap-2.5 border-t px-3">
          {footer}
        </div>
      ) : null}
    </div>
  );
}
