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
import {
  type TreatmentPanelData,
  type TreatmentSpread,
  treatmentPointRows,
  treatmentText,
} from '../lib/treatment-statistics';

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
  spread?: TreatmentSpread;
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

export function CohortTableSheet(props: CohortTableSheetProps) {
  return props.panel?.treatment ? (
    <TreatmentTableSheet
      panel={props.panel}
      treatment={props.panel.treatment}
      spread={props.spread ?? 'sd'}
      onOpenChange={props.onOpenChange}
    />
  ) : (
    <RunTableSheet {...props} />
  );
}

type TreatmentRow = ReturnType<typeof treatmentPointRows>[number];

function missingRunsText({ statistics, seriesCount, exclusions }: TreatmentRow): string {
  const absent = seriesCount - statistics.n;
  return [
    exclusions.length > 0 && `${formatCount(exclusions.length)} whole series`,
    absent > 0 && `${formatCount(absent)} at this time`,
  ]
    .filter(Boolean)
    .join(' · ');
}

const treatmentHelper = createColumnHelper<typeof panelTableFeatures, TreatmentRow>();

function TreatmentTableSheet({
  panel,
  treatment,
  spread,
  onOpenChange,
}: {
  panel: CohortPanel;
  treatment: TreatmentPanelData;
  spread: TreatmentSpread;
  onOpenChange: CohortTableSheetProps['onOpenChange'];
}) {
  const all = useMemo(() => treatmentPointRows(treatment), [treatment]);
  const rows = useMemo(() => all.slice(0, MAX_TABLE_ROWS), [all]);
  const hasMissingRuns = useMemo(() => all.some(missingRunsText), [all]);
  const columns = useMemo(() => {
    const text = ({ statistics }: TreatmentRow) =>
      treatmentText(statistics, spread, treatment.quantiles, formatMeasurementValue);
    return treatmentHelper.columns([
      treatmentHelper.accessor('time', {
        header: panel.coordinateLabel,
        cell: ({ getValue }) => formatMeasurementValue(getValue()),
      }),
      treatmentHelper.accessor('treatment', { header: 'Treatment' }),
      treatmentHelper.accessor('statistics.n', { header: 'n' }),
      treatmentHelper.accessor('statistics.mean', {
        header: 'Mean',
        cell: ({ row }) => text(row.original).mean,
      }),
      treatmentHelper.accessor('statistics', {
        header: 'Spread',
        cell: ({ row }) => text(row.original).note ?? NO_VALUE,
      }),
      ...(hasMissingRuns
        ? [
            treatmentHelper.display({
              id: 'missing',
              header: 'Missing runs',
              cell: ({ row }) => missingRunsText(row.original),
            }),
          ]
        : []),
    ]);
  }, [panel.coordinateLabel, spread, treatment.quantiles, hasMissingRuns]);
  return (
    <PanelTableSheet
      open
      onOpenChange={onOpenChange}
      testId="cohort-table-sheet"
      title={
        <>
          <PanelTableTitle panel={panel} /> · Bracketed linear interpolation
        </>
      }
      description={
        all.length > rows.length
          ? `First ${formatCount(rows.length)} of ${formatCount(all.length)} rows. Export the panel as CSV for all of them.`
          : ''
      }
      columns={columns}
      data={rows}
    />
  );
}

function PanelTableTitle({ panel }: { panel: CohortPanel | null }) {
  const unit = formatUnitSymbol(panel?.unit ?? null);
  return (
    <>
      {panel?.name}
      {unit && <span className="ml-1.5 font-mono text-sm font-normal">{unit}</span>}
    </>
  );
}

function RunTableSheet({ panel, xMode, clockOriginMs, onOpenChange }: CohortTableSheetProps) {
  const all = useMemo(() => (panel ? cohortTableRows(panel) : []), [panel]);
  const rows = useMemo(() => all.slice(0, MAX_TABLE_ROWS), [all]);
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
      title={<PanelTableTitle panel={panel} />}
      description={
        all.length > rows.length
          ? `First ${formatCount(rows.length)} of ${formatCount(all.length)} observations, across ${panel?.series.length ?? 0} independent series. Export the panel as CSV for all of them.`
          : `${formatCount(all.length)} observations, across ${panel?.series.length ?? 0} independent series, as plotted.`
      }
      columns={columns}
      data={rows}
    />
  );
}
