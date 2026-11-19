'use client';

import { createColumnHelper } from '@tanstack/react-table';
import { useMemo } from 'react';
import { clockLabel } from '@/components/charts/metric-panel-option';
import {
  MAX_TABLE_ROWS,
  PanelTableSheet,
  panelTableFeatures,
} from '@/components/charts/panel-table-sheet';
import type { MetricPanelSpec } from '@/features/runs/components/metric-panel-grid';
import { formatAssayValue, NO_VALUE } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { observationOriginLabel } from '@/lib/series-identity';
import type { ObservationOrigin } from '@/lib/validation/series.schema';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { Censoring } from '@/lib/validation/samples.schema';

interface MetricTableRow {
  observationOrigin: ObservationOrigin;
  hours: number;
  value: number | null;
  quality?: Quality;
  censoring?: Censoring;
  reported?: { value: number; unit: string | null };
}

const helper = createColumnHelper<typeof panelTableFeatures, MetricTableRow>();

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
    censoring: point.censoring,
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
          cell: ({ getValue, row }) => formatAssayValue(getValue(), row.original.censoring),
        }),
        ...(showReported
          ? [
              helper.accessor('reported', {
                id: 'reported',
                header: 'Reported',
                cell: ({ getValue, row }) => {
                  const reported = getValue();
                  if (!reported) return NO_VALUE;
                  const reportedUnit = formatUnitSymbol(reported.unit);
                  return `${formatAssayValue(reported.value, row.original.censoring)}${
                    reportedUnit ? ` ${reportedUnit}` : ''
                  }`;
                },
              }),
            ]
          : []),
        helper.accessor('observationOrigin', {
          id: 'origin',
          header: 'Observation origin',
          cell: ({ getValue }) => observationOriginLabel(getValue()),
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

  return (
    <PanelTableSheet
      open={panel !== null}
      onOpenChange={onOpenChange}
      testId="metric-table-sheet"
      title={panel?.name}
      description={
        total > rows.length
          ? `First ${formatCount(rows.length)} of ${formatCount(total)} points. Export the panel for all of them.`
          : `${formatCount(total)} points, as plotted.`
      }
      columns={columns}
      data={rows}
    />
  );
}
