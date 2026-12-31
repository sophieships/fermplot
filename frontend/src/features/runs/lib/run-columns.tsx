import { Link } from '@tanstack/react-router';
import {
  columnSizingFeature,
  createColumnHelper,
  metaHelper,
  rowSelectionFeature,
  rowSortingFeature,
  tableFeatures,
} from '@tanstack/react-table';
import { StatusBadge } from '@/components/ui/badge';
import { formatDate, timestampTitle } from '@/lib/format-timestamp';
import type { RunsDensity, RunView } from '@/lib/run-types';
import { formatDuration } from '@/lib/run-utils';
import type { GroupedRow } from './grouping';

export interface RunsColumnMeta {
  align?: 'right';
  unit?: string;
  aggregation?: string;
  pinned?: 'select' | 'name';
  width: number;
  fullLabel?: string;
  droppable?: boolean;
  onRemove?: () => void;
}

// No sorted, filtered, grouped or paginated row model: the server does all four.
export const runsTableFeatures = tableFeatures({
  rowSelectionFeature,
  rowSortingFeature,
  columnSizingFeature,
  columnMeta: metaHelper<RunsColumnMeta>(),
});

export const helper = createColumnHelper<typeof runsTableFeatures, GroupedRow>();

export function buildOwnColumns(density: RunsDensity, onCompareRun: (run: RunView) => void) {
  const leading = helper.columns([
    helper.display({
      id: 'select',
      size: 36,
      meta: { width: 36, pinned: 'select' },
      header: () => null,
      cell: () => null,
    }),
    helper.accessor((row) => row.data?.name, {
      id: 'name',
      header: 'Run',
      size: 204,
      meta: { width: 204, pinned: 'name' },
      cell: ({ row }) => {
        const run = row.original.data;
        if (!run) return null;
        const second = [run.program, run.site].filter(Boolean).join(' · ');
        return (
          <>
            <Link
              to="/runs/$id"
              params={{ id: run.id }}
              className="block truncate leading-tight font-medium outline-none hover:underline focus-visible:underline"
              onClick={(event) => event.stopPropagation()}
            >
              {run.name}
            </Link>
            {density === 'comfortable' && second ? (
              <span className="text-muted-foreground mt-px block truncate text-xs leading-tight">
                {second}
              </span>
            ) : null}
          </>
        );
      },
    }),
    helper.accessor((row) => row.data?.status, {
      id: 'status',
      header: 'Status',
      size: 92,
      meta: { width: 92 },
      cell: ({ row }) => {
        const status = row.original.data?.status;
        return status ? <StatusBadge status={status} size="sm" /> : null;
      },
    }),
  ]);
  const timing = helper.columns([
    helper.accessor((row) => row.data?.startTime, {
      id: 'start_time',
      header: 'Started',
      size: 112,
      meta: { width: 112 },
      cell: ({ row }) => {
        const startTime = row.original.data?.startTime;
        return (
          <span className="font-mono text-mono tabular-nums" title={timestampTitle(startTime)}>
            {formatDate(startTime)}
          </span>
        );
      },
    }),
    helper.accessor((row) => row.data?.durationHours, {
      id: 'duration_hours',
      header: 'Duration',
      size: 88,
      meta: { width: 88 },
      cell: ({ row }) => (
        <span className="font-mono text-mono tabular-nums">
          {formatDuration(row.original.data?.durationHours)}
        </span>
      ),
    }),
  ]);
  const actions = helper.display({
    id: 'actions',
    size: 100,
    meta: { width: 100, align: 'right' },
    header: () => <span className="sr-only">Row actions</span>,
    cell: ({ row }) => {
      const run = row.original.data;
      if (!run) return null;
      return (
        // hover *and* focus-within, never hover-only: keyboard focus must reveal the actions too.
        <span className="flex justify-end gap-0.5 opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
          <Link
            to="/runs/$id"
            params={{ id: run.id }}
            onClick={(event) => event.stopPropagation()}
            className="text-primary hover:bg-accent focus-visible:ring-ring flex h-[22px] items-center rounded px-1.5 text-xs font-medium outline-none focus-visible:ring-2"
          >
            Open
          </Link>
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              onCompareRun(run);
            }}
            className="text-primary hover:bg-accent focus-visible:ring-ring flex h-[22px] items-center rounded px-1.5 text-xs font-medium outline-none focus-visible:ring-2"
          >
            Compare
          </button>
        </span>
      );
    },
  });
  const recorded = helper.columns(
    (
      [
        ['strain', 'strain', 'Strain', 144],
        ['medium', 'medium', 'Medium', 144],
        ['experiment_name', 'experimentName', 'Experiment', 180],
      ] as const
    ).map(([id, key, header, width]) =>
      helper.accessor((row) => row.data?.[key], {
        id,
        header,
        size: width,
        meta: { width },
        cell: ({ row }) => {
          const text = row.original.data?.[key];
          return <span title={text}>{text ?? '—'}</span>;
        },
      })
    )
  );
  return { leading, timing, recorded, actions };
}
