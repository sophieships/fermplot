import { createColumnHelper } from '@tanstack/react-table';
import { useMemo } from 'react';
import { clockLabel, type RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import {
  MAX_TABLE_ROWS,
  PanelTableSheet,
  panelTableFeatures,
} from '@/components/charts/panel-table-sheet';
import { cohortSampleLabel } from '@/features/comparison/lib/compare-assay-series';
import type { CohortPanel } from '@/features/comparison/lib/compare-cohort';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { observationOriginLabel } from '@/lib/series-identity';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { ObservationOrigin } from '@/lib/validation/series.schema';

interface CohortTableRow {
  hours: number;
  seriesId: string;
  seriesName: string;
  value: number | null;
  quality?: Quality;
  sampleLabel?: string;
  observationOrigin?: ObservationOrigin;
}

const helper = createColumnHelper<typeof panelTableFeatures, CohortTableRow>();

interface CohortTableSheetProps {
  panel: CohortPanel | null;
  xMode: RunTimeAxisMode;
  clockOriginMs: number | null;
  csvAvailable?: boolean;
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
        sampleLabel: cohortSampleLabel(sample),
        observationOrigin: sample.observationOrigin,
      }))
    )
    .sort((left, right) => left.hours - right.hours);
}

export function CohortTableSheet({
  panel,
  xMode,
  clockOriginMs,
  csvAvailable = true,
  onOpenChange,
}: CohortTableSheetProps) {
  const all = useMemo(() => (panel ? cohortTableRows(panel) : []), [panel]);
  const rows = useMemo(() => all.slice(0, MAX_TABLE_ROWS), [all]);
  const unit = formatUnitSymbol(panel?.unit ?? null);
  const offline = panel?.offline;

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
        ...(offline ? [helper.accessor('sampleLabel', { id: 'sample', header: 'Sample' })] : []),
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
          cell: ({ getValue }) => {
            const origin = getValue();
            return origin ? observationOriginLabel(origin) : null;
          },
        }),
      ]),
    [xMode, clockOriginMs, offline]
  );

  return (
    <PanelTableSheet
      open={panel !== null}
      onOpenChange={onOpenChange}
      testId="cohort-table-sheet"
      title={
        <>
          {panel?.name}
          {unit && <span className="ml-1.5 font-mono text-sm font-normal">{unit}</span>}
        </>
      }
      description={
        all.length > rows.length
          ? `First ${formatCount(rows.length)} of ${formatCount(all.length)} observations, across ${panel?.series.length ?? 0} independent series.${csvAvailable ? ' Export the panel as CSV for all of them.' : ''}`
          : `${formatCount(all.length)} observations, across ${panel?.series.length ?? 0} independent series, as plotted.`
      }
      columns={columns}
      data={rows}
    />
  );
}
