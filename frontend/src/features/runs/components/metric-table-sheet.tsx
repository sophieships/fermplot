'use client';

import { createColumnHelper, tableFeatures, useTable } from '@tanstack/react-table';
import { useMemo } from 'react';
import { clockLabel } from '@/components/charts/metric-panel-option';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import type { MetricPanelSpec } from '@/features/runs/components/metric-panel-grid';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

/**
 * The most rows the sheet lists.
 *
 * A decimated series is a thousand points and a table of a thousand rows is not read, it
 * is scrolled past. The cap is stated in the sheet rather than applied silently, and the
 * export is the way to get all of them.
 */
const MAX_TABLE_ROWS = 500;

interface MetricTableRow {
  hours: number;
  value: number | null;
  quality?: Quality;
}

const features = tableFeatures({});
const helper = createColumnHelper<typeof features, MetricTableRow>();

interface MetricTableSheetProps {
  panel: MetricPanelSpec | null;
  runStartMs: number | null;
  onOpenChange: (open: boolean) => void;
}

/** The rows a panel's table shows: its curve, or its offline results when it has no curve. */
function tableRows(panel: MetricPanelSpec): MetricTableRow[] {
  if (panel.points.length > 0) {
    return panel.points.map(([hours, value]) => ({ hours, value }));
  }
  return panel.assayPoints.map((point) => ({
    hours: point.hours,
    value: point.value,
    quality: point.quality,
  }));
}

/**
 * One panel's numbers, in a table.
 *
 * A right Sheet over the grid rather than a route of its own: the reader wants the figures
 * behind one curve while they keep looking at the others, which is the one case the design
 * keeps an inspector for.
 *
 * The unit lives in the value column's header, never in a cell — a column of `7.05 pH`
 * repeated three hundred times is three hundred copies of one fact.
 */
export function MetricTableSheet({ panel, runStartMs, onOpenChange }: MetricTableSheetProps) {
  const rows = useMemo(() => (panel ? tableRows(panel).slice(0, MAX_TABLE_ROWS) : []), [panel]);
  const total = panel ? tableRows(panel).length : 0;
  const unit = formatUnitSymbol(panel?.unit ?? null);
  const showQuality = rows.some((row) => row.quality !== undefined);

  // `helper.columns` rather than a bare array: the accessors return different types, and
  // only the helper keeps that heterogeneous list assignable to the table.
  const columns = useMemo(
    () =>
      helper.columns([
        helper.accessor('hours', {
          id: 't',
          // Mono, per the type scale: `t h` is a symbol and its unit, and the spec puts
          // units in JetBrains Mono wherever they appear -- panel titles, chips, and a
          // table's header. It also sits directly above a mono column of numbers.
          header: () => <span className="font-mono">t h</span>,
          cell: ({ getValue }) => getValue().toFixed(1),
        }),
        ...(runStartMs !== null
          ? [
              helper.accessor('hours', {
                id: 'clock',
                header: 'Clock time',
                cell: ({ getValue }) => clockLabel(getValue(), runStartMs),
              }),
            ]
          : []),
        helper.accessor('value', {
          id: 'value',
          // The name in the UI face, the unit in mono beside it -- the same two slots the
          // panel header uses, so the sheet and the card it opened from read alike.
          header: () => (
            <>
              {panel?.name ?? 'Value'}
              {unit && <span className="ml-1 font-mono font-normal">{unit}</span>}
            </>
          ),
          cell: ({ getValue }) => formatMeasurementValue(getValue()),
        }),
        ...(showQuality
          ? [
              helper.accessor('quality', {
                id: 'quality',
                header: 'Quality',
                cell: ({ getValue }) => {
                  const quality = getValue();
                  if (!quality) return NO_VALUE;
                  const meta = QUALITY_META[quality];
                  // Glyph and label, never colour alone.
                  return (
                    <span className={meta.textClass}>
                      <span aria-hidden="true" className="font-mono font-bold">
                        {meta.glyph}
                      </span>{' '}
                      {meta.label}
                    </span>
                  );
                },
              }),
            ]
          : []),
      ]),
    [panel?.name, unit, runStartMs, showQuality]
  );

  const table = useTable({ features, columns, data: rows });

  return (
    <Sheet open={panel !== null} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 sm:max-w-lg" data-testid="metric-table-sheet">
        <SheetHeader>
          <SheetTitle>{panel?.name}</SheetTitle>
          <SheetDescription>
            {total > rows.length
              ? `First ${rows.length.toLocaleString()} of ${total.toLocaleString()} points. Export the panel for all of them.`
              : `${total.toLocaleString()} points, as plotted.`}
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
