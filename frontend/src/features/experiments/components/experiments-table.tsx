'use client';

import { ExperimentStatusBadge } from '@/features/experiments/components/experiment-status-badge';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import { formatCount } from '@/lib/format-number';
import { formatDate, timestampTitle } from '@/lib/format-timestamp';
import { Link } from '@/lib/navigation';
import { cn } from '@/lib/utils';
import type { Experiment } from '@/lib/validation/experiments.schema';

interface Column {
  id: string;
  label: string;
  width: number;
  align?: 'right';
}

const COLUMNS: readonly Column[] = [
  { id: 'name', label: 'Experiment', width: 320 },
  { id: 'status', label: 'Status', width: 96 },
  { id: 'runs', label: 'Runs', width: 72, align: 'right' },
  { id: 'updated', label: 'Updated', width: 112 },
  { id: 'created', label: 'Created', width: 112 },
];

const MIN_WIDTH = COLUMNS.reduce((total, column) => total + column.width, 0);

const CELL_CLASS = 'h-inherit truncate border-b px-2.5 py-0 align-middle bg-card';
const DATE_CLASS = 'font-mono text-[13px] tabular-nums';

interface ExperimentsTableProps {
  experiments: readonly Experiment[];
  loading?: boolean;
  emptyBody?: React.ReactNode;
  footer?: React.ReactNode;
}

export function ExperimentsTable({
  experiments,
  loading = false,
  emptyBody,
  footer,
}: ExperimentsTableProps) {
  return (
    <div className="bg-card flex h-full min-h-0 flex-col overflow-hidden rounded-lg border">
      {/* overflow-auto here: the sticky header resolves against the nearest scroll container, so
          this box must be the one that scrolls. */}
      <div data-slot="table-container" className="h-full min-h-0 flex-1 overflow-auto">
        <table
          aria-label="Experiment library"
          aria-busy={loading}
          className="w-full table-fixed border-separate border-spacing-0 text-sm"
          style={{ minWidth: MIN_WIDTH }}
        >
          <colgroup>
            {COLUMNS.map((column) => (
              <col key={column.id} style={{ width: column.width }} />
            ))}
          </colgroup>
          <thead>
            <tr className="h-[46px]">
              {COLUMNS.map((column) => (
                <th
                  key={column.id}
                  scope="col"
                  className={cn(
                    'bg-card text-muted-foreground sticky top-0 z-2 h-[46px] px-2.5 pt-0 pb-2 align-bottom text-xs font-medium',
                    // A collapsed border is lost under a sticky cell, so the header draws its own rule.
                    'shadow-[inset_0_-1px_0_var(--border)]',
                    column.align === 'right' ? 'text-right' : 'text-left'
                  )}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {experiments.length === 0 && emptyBody ? (
              <tr>
                <td colSpan={COLUMNS.length} className="p-0">
                  {emptyBody}
                </td>
              </tr>
            ) : (
              experiments.map((experiment) => (
                <tr key={experiment.id} className="group/row h-[46px]">
                  <td className={cn(CELL_CLASS, 'group-hover/row:bg-accent/55')}>
                    <Link
                      href={`/experiments/${experiment.id}`}
                      // prefetch={false}: there is no loading.tsx above /experiments/[id], so Next
                      // would fetch the whole RSC payload for every visible row.
                      prefetch={false}
                      className="block truncate leading-tight font-medium outline-none hover:underline focus-visible:underline"
                    >
                      {experimentDisplayName(experiment)}
                    </Link>
                    {experiment.description ? (
                      <span className="text-muted-foreground mt-px block truncate text-xs leading-tight">
                        {experiment.description}
                      </span>
                    ) : null}
                  </td>
                  <td className={cn(CELL_CLASS, 'group-hover/row:bg-accent/55')}>
                    <ExperimentStatusBadge status={experiment.status} className="h-5 px-2 py-0" />
                  </td>
                  <td
                    className={cn(
                      CELL_CLASS,
                      'group-hover/row:bg-accent/55 text-right font-mono text-[13px] tabular-nums'
                    )}
                  >
                    {formatCount(experiment.run_count)}
                  </td>
                  <td className={cn(CELL_CLASS, 'group-hover/row:bg-accent/55')}>
                    <span className={DATE_CLASS} title={timestampTitle(experiment.updated_at)}>
                      {formatDate(experiment.updated_at)}
                    </span>
                  </td>
                  <td className={cn(CELL_CLASS, 'group-hover/row:bg-accent/55')}>
                    <span className={DATE_CLASS} title={timestampTitle(experiment.created_at)}>
                      {formatDate(experiment.created_at)}
                    </span>
                  </td>
                </tr>
              ))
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
