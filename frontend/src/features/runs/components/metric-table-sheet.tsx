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
import { observationOriginLabel } from '@/lib/series-identity';
import type { ObservationOrigin } from '@/lib/validation/series.schema';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

const MAX_TABLE_ROWS = 500;

interface MetricTableRow {
  observationOrigin: ObservationOrigin;
  hours: number;
  value: number | null;
  quality?: Quality;
  reported?: { value: number; unit: string | null };
}

const features = tableFeatures({});
const helper = createColumnHelper<typeof features, MetricTableRow>();

interface MetricTableSheetProps {
  panel: MetricPanelSpec | null;
  clockOriginMs: number | null;
  onOpenChange: (open: boolean) => void;
}

function tableRows(panel: MetricPanelSpec): MetricTableRow[] {
  if (panel.points.length > 0) {
    return panel.points.map(([hours, value], index) => ({
      observationOrigin: panel.observationOrigins[index],
      hours,
      value,
      quality: panel.qualities[index],
    }));
  }
  return panel.assayPoints.map((point, index) => ({
    observationOrigin: panel.observationOrigins[index],
    hours: point.hours,
    value: point.value,
    quality: point.quality,
    reported: point.reported,
  }));
}

export function MetricTableSheet({ panel, clockOriginMs, onOpenChange }: MetricTableSheetProps) {
  const rows = useMemo(() => (panel ? tableRows(panel).slice(0, MAX_TABLE_ROWS) : []), [panel]);
  const total = panel ? tableRows(panel).length : 0;
  const unit = formatUnitSymbol(panel?.unit ?? null);
  const showQuality = rows.some((row) => row.quality !== undefined);
  const showReported = rows.some(
    (row) => row.reported !== undefined && formatUnitSymbol(row.reported.unit) !== unit
  );

  // `helper.columns`, not a bare array: the accessors return different types and only the
  // helper keeps that list assignable to the table.
  const columns = useMemo(
    () =>
      helper.columns([
        helper.accessor('hours', {
          id: 't',
          header: () => <span className="font-mono">t h</span>,
          cell: ({ getValue }) => getValue().toFixed(1),
        }),
        ...(clockOriginMs !== null
          ? [
              helper.accessor('hours', {
                id: 'clock',
                header: 'Clock time',
                cell: ({ getValue }) => clockLabel(getValue(), clockOriginMs),
              }),
            ]
          : []),
        helper.accessor('value', {
          id: 'value',
          header: () => (
            <>
              {panel?.name ?? 'Value'}
              {unit && <span className="ml-1 font-mono font-normal">{unit}</span>}
            </>
          ),
          cell: ({ getValue }) => formatMeasurementValue(getValue()),
        }),
        ...(showReported
          ? [
              helper.accessor('reported', {
                id: 'reported',
                header: 'Reported',
                cell: ({ getValue }) => {
                  const reported = getValue();
                  if (!reported) return NO_VALUE;
                  const reportedUnit = formatUnitSymbol(reported.unit);
                  return `${formatMeasurementValue(reported.value)}${
                    reportedUnit ? ` ${reportedUnit}` : ''
                  }`;
                },
              }),
            ]
          : []),
        helper.accessor('observationOrigin', {
          id: 'origin',
          header: 'Observation origin',
          cell: ({ getValue }) => (
            <span title={JSON.stringify(getValue())}>{observationOriginLabel(getValue())}</span>
          ),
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
    [panel?.name, unit, clockOriginMs, showQuality, showReported]
  );

  const table = useTable({ features, columns, data: rows });

  return (
    <Sheet open={panel !== null} onOpenChange={onOpenChange}>
      <SheetContent
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
        data-testid="metric-table-sheet"
      >
        <SheetHeader>
          <SheetTitle>{panel?.name}</SheetTitle>
          <SheetDescription>
            {total > rows.length
              ? `First ${rows.length.toLocaleString()} of ${total.toLocaleString()} points. Export the panel for all of them.`
              : `${total.toLocaleString()} points, as plotted.`}
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
          <details className="mb-3 text-xs">
            <summary className="cursor-pointer">Series identity and coordinate evidence</summary>
            <pre className="mt-2 max-w-full overflow-x-auto rounded border p-2">
              {JSON.stringify(
                {
                  series_id: panel?.code.startsWith('acquisition-v1:') ? panel.code : null,
                  descriptor: panel?.descriptor,
                },
                null,
                2
              )}
            </pre>
          </details>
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
