'use client';

import { createColumnHelper, tableFeatures, useTable } from '@tanstack/react-table';
import { useMemo } from 'react';
import { clockLabel, type RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import type { CohortPanel } from '@/features/comparison/lib/compare-cohort';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { formatUnitSymbol } from '@/lib/units';

/**
 * The most rows the sheet lists.
 *
 * A cohort panel is six decimated series; a table of every point across all of them is not
 * read, it is scrolled past. The cap is stated in the sheet rather than applied silently,
 * and the CSV export is the way to get all of them.
 */
const MAX_TABLE_ROWS = 500;

const features = tableFeatures({});

/** One t, and every run's value at it — the same shape the hover card shows, frozen. */
interface CohortTableRow {
  hours: number;
  values: Record<string, number | null>;
}

const helper = createColumnHelper<typeof features, CohortTableRow>();

interface CohortTableSheetProps {
  panel: CohortPanel | null;
  xMode: RunTimeAxisMode;
  runStartMs: number | null;
  onOpenChange: (open: boolean) => void;
}

/**
 * The rows a cohort panel's table shows: one per distinct t, one column per run.
 *
 * A row per (run, point) would be six thousand rows of one metric and would put the runs
 * *under* each other, which is the one arrangement that cannot be compared. The union of
 * the times, with a column per run, is the figure written down.
 */
export function cohortTableRows(panel: CohortPanel): CohortTableRow[] {
  const byHour = new Map<number, Record<string, number | null>>();
  for (const entry of panel.series) {
    for (const sample of entry.samples) {
      const row = byHour.get(sample.hours) ?? {};
      row[entry.runId] = sample.value;
      byHour.set(sample.hours, row);
    }
  }
  return [...byHour.entries()]
    .sort(([left], [right]) => left - right)
    .map(([hours, values]) => ({ hours, values }));
}

/**
 * One panel's numbers, in a table.
 *
 * A right Sheet over the grid rather than a route of its own: the reader wants the figures
 * behind one panel while they keep looking at the others.
 *
 * The unit lives in the sheet's title, never in a cell — a column of `7.05 pH` repeated
 * three hundred times is three hundred copies of one fact.
 */
export function CohortTableSheet({
  panel,
  xMode,
  runStartMs,
  onOpenChange,
}: CohortTableSheetProps) {
  const all = useMemo(() => (panel ? cohortTableRows(panel) : []), [panel]);
  const rows = useMemo(() => all.slice(0, MAX_TABLE_ROWS), [all]);
  const unit = formatUnitSymbol(panel?.unit ?? null);

  const columns = useMemo(
    () =>
      helper.columns([
        helper.accessor('hours', {
          id: 't',
          header: () => <span className="font-mono">{xMode === 'clock' ? 'time' : 't h'}</span>,
          cell: ({ getValue }) =>
            xMode === 'clock' && runStartMs !== null
              ? clockLabel(getValue(), runStartMs)
              : getValue().toFixed(1),
        }),
        ...(panel?.series ?? []).map((entry) =>
          helper.accessor((row) => row.values[entry.runId] ?? null, {
            id: entry.runId,
            header: () => <span className="whitespace-nowrap">{entry.runName}</span>,
            cell: ({ getValue }) => {
              const value = getValue();
              return value === null ? NO_VALUE : formatMeasurementValue(value);
            },
          })
        ),
      ]),
    [panel, xMode, runStartMs]
  );

  const table = useTable({ features, columns, data: rows });

  return (
    <Sheet open={panel !== null} onOpenChange={onOpenChange}>
      <SheetContent
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
        data-testid="cohort-table-sheet"
      >
        <SheetHeader>
          <SheetTitle>
            {panel?.name}
            {unit && <span className="ml-1.5 font-mono text-sm font-normal">{unit}</span>}
          </SheetTitle>
          <SheetDescription>
            {all.length > rows.length
              ? `First ${rows.length.toLocaleString()} of ${all.length.toLocaleString()} times, across ${panel?.series.length ?? 0} runs. Export the panel as CSV for all of them.`
              : `${all.length.toLocaleString()} times, across ${panel?.series.length ?? 0} runs, as plotted.`}
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
          <table className="w-full border-collapse text-sm">
            <thead>
              {table.getHeaderGroups().map((headerGroup) => (
                <tr key={headerGroup.id}>
                  {headerGroup.headers.map((header) => (
                    <th
                      key={header.id}
                      scope="col"
                      className="sticky top-0 bg-background py-1.5 pr-3 text-left font-medium shadow-[inset_0_-1px_0_var(--border)]"
                    >
                      <table.FlexRender header={header} />
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id} className="border-b last:border-b-0">
                  {row.getAllCells().map((cell) => (
                    <td
                      key={cell.id}
                      className="py-1 pr-3 font-mono text-[13px] tabular-nums first:w-20"
                    >
                      <table.FlexRender cell={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SheetContent>
    </Sheet>
  );
}
