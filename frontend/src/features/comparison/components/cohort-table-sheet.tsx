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
import { observationOriginLabel } from '@/lib/series-identity';
import type { ObservationOrigin } from '@/lib/validation/series.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { formatUnitSymbol } from '@/lib/units';

/** Row cap, stated in the sheet; the CSV export has the rest. */
const MAX_TABLE_ROWS = 500;

const features = tableFeatures({});

interface CohortTableRow {
  hours: number;
  seriesId: string;
  seriesName: string;
  value: number | null;
  quality: Quality;
  observationOrigin: ObservationOrigin;
}

const helper = createColumnHelper<typeof features, CohortTableRow>();

interface CohortTableSheetProps {
  panel: CohortPanel | null;
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  onOpenChange: (open: boolean) => void;
}

export function cohortTableRows(panel: CohortPanel): CohortTableRow[] {
  return panel.series
    .flatMap((entry) =>
      entry.samples.map((sample) => ({
        hours: sample.hours,
        seriesId: entry.seriesId,
        seriesName: entry.seriesName,
        value: sample.value,
        quality: sample.quality,
        observationOrigin: sample.observationOrigin,
      }))
    )
    .sort((left, right) => left.hours - right.hours);
}

export function CohortTableSheet({
  panel,
  xMode,
  clockOriginMs,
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
            xMode === 'clock' && clockOriginMs !== null
              ? clockLabel(getValue(), clockOriginMs)
              : getValue().toFixed(1),
        }),
        helper.accessor('seriesName', { id: 'series', header: 'Series' }),
        helper.accessor('value', {
          id: 'value',
          header: 'Value',
          cell: ({ getValue }) =>
            getValue() === null ? NO_VALUE : formatMeasurementValue(getValue()),
        }),
        helper.accessor('quality', { id: 'quality', header: 'Quality' }),
        helper.accessor('observationOrigin', {
          id: 'origin',
          header: 'Observation origin',
          cell: ({ getValue }) => (
            <span title={JSON.stringify(getValue())}>{observationOriginLabel(getValue())}</span>
          ),
        }),
      ]),
    [xMode, clockOriginMs]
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
              ? `First ${rows.length.toLocaleString()} of ${all.length.toLocaleString()} observations, across ${panel?.series.length ?? 0} independent series. Export the panel as CSV for all of them.`
              : `${all.length.toLocaleString()} observations, across ${panel?.series.length ?? 0} independent series, as plotted.`}
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
          <details className="mb-3 text-xs">
            <summary className="cursor-pointer">Series identity and coordinate evidence</summary>
            <pre className="mt-2 max-w-full overflow-x-auto rounded border p-2">
              {JSON.stringify(
                panel?.series.map((entry) => ({
                  series_id: entry.seriesId,
                  acquisition_id: entry.acquisitionId,
                  descriptor: entry.descriptor,
                })),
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
