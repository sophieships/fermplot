import type { PcaResponse, RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { downloadFile } from '@/lib/download';
import { sanitizeCsvCell } from '@/lib/run-export';
import { MS_PER_HOUR } from '@/lib/sample-elapsed-hours';
import type { TreatmentExclusion } from '@/lib/treatment-exclusions';
import { formatUnitSymbol } from '@/lib/units';
import { type CompareAlignment, compareAlignmentOption } from './compare-alignment';
import type { CohortPanel, CohortRunSeries } from './compare-cohort';
import type { ComparisonProvenance } from './comparison-provenance';
import {
  type TreatmentQuantiles,
  type TreatmentSpread,
  type TreatmentStatistics,
  treatmentConfidenceInterval,
  treatmentPointRows,
} from './treatment-statistics';
import type { TreatmentSummaryColumn } from './treatment-summary';

const OBSERVATION_TIME_HEADERS = ['observation_timestamp_utc', 'source_time_hours'];
const SAMPLE_HEADERS = ['sample_id', 'sample_code', 'sample_name'];
const CSV_BLOB_OPTIONS = { type: 'text/csv;charset=utf-8' };
const CSV_URL_GRACE_MS = 1_000;
type PanelSample = CohortRunSeries['samples'][number];

function observationTimeCells(sample: PanelSample | undefined): string[] {
  return [sample?.timestampUtc ?? '', String(sample?.sourceTimeHours ?? '')];
}

function sampleCells(sample: PanelSample | undefined): string[] {
  return [sample?.sampleId ?? '', sample?.sampleCode ?? '', sample?.sampleName ?? ''];
}

interface CsvTimeColumn {
  header: string;
  format: (hours: number) => string;
}

/**
 * The time column. Clock mode carries hours since the Unix epoch, so it prints an ISO
 * timestamp; a relative mode prints elapsed hours and names the anchor, or the run start, in the header.
 */
function csvTimeColumn(alignment: CompareAlignment): CsvTimeColumn {
  const option = compareAlignmentOption(alignment);
  if (option.axis === 'clock') {
    return {
      header: 'timestamp_utc',
      format: (hours) => new Date(hours * MS_PER_HOUR).toISOString(),
    };
  }
  return { header: `t_hours_from_${option.eventAnchor ?? 'start'}`, format: String };
}

interface CsvColumn {
  header: string;
  /** Named without the unit: a quality is a label, and `run_a (g/L) quality` reads as one. */
  qualityHeader: string;
  series: CohortRunSeries;
  coordinateKey: string;
}

/** Values share a row only within one declared coordinate group. Repeated observations keep
 * separate occurrences and origin cells; an empty value is never replaced with zero. */
function csvTable(time: CsvTimeColumn, columns: readonly CsvColumn[]): string {
  const assayColumns = columns.map(
    (column) => column.series.descriptor?.acquisition.source_kind === 'assay'
  );
  const groups = new Map<string, Set<number>>();
  const cells = columns.map((column) => {
    const byHour = new Map<number, PanelSample[]>();
    const hours = groups.get(column.coordinateKey) ?? new Set<number>();
    for (const sample of column.series.samples) {
      byHour.set(sample.hours, [...(byHour.get(sample.hours) ?? []), sample]);
      hours.add(sample.hours);
    }
    groups.set(column.coordinateKey, hours);
    return byHour;
  });
  const rows: string[][] = [];
  for (const [coordinate, hours] of groups) {
    for (const hour of [...hours].sort((left, right) => left - right)) {
      const count = columns.reduce(
        (maximum, column, index) =>
          Math.max(
            maximum,
            column.coordinateKey === coordinate ? (cells[index].get(hour)?.length ?? 0) : 0
          ),
        0
      );
      for (let occurrence = 0; occurrence < count; occurrence += 1) {
        const observations = columns.map((column, index) =>
          column.coordinateKey === coordinate ? cells[index].get(hour)?.[occurrence] : undefined
        );
        rows.push([
          coordinate,
          time.format(hour),
          String(occurrence + 1),
          ...observations.flatMap((sample) =>
            sample
              ? [
                  sample.value === null ? '' : String(sample.value),
                  sample.quality ?? '',
                  JSON.stringify(sample.observationOrigin) ?? '',
                ]
              : ['', '', '']
          ),
          ...observations.flatMap((sample, index) => [
            ...observationTimeCells(sample),
            ...(assayColumns[index] ? sampleCells(sample) : []),
          ]),
        ]);
      }
    }
  }
  const descriptors = columns.map((column) => ({
    series_id: column.series.seriesId,
    acquisition_id: column.series.acquisitionId,
    descriptor: column.series.descriptor,
  }));
  const header = [
    'coordinate_group',
    time.header,
    'occurrence_at_time',
    ...columns.flatMap((column) => [
      column.header,
      column.qualityHeader,
      `${column.series.seriesId} — observation origin`,
    ]),
    ...columns.flatMap((column, index) =>
      [...OBSERVATION_TIME_HEADERS, ...(assayColumns[index] ? SAMPLE_HEADERS : [])].map(
        (header) => `${column.series.seriesId} — ${header}`
      )
    ),
  ];
  return `# fermplot_series,${sanitizeCsvCell(JSON.stringify(descriptors))}\n${[header, ...rows].map((row) => row.map(sanitizeCsvCell).join(',')).join('\n')}`;
}

export function cohortPanelCsv(
  panel: CohortPanel,
  alignment: CompareAlignment,
  provenance?: ComparisonProvenance
): string {
  const unit = formatUnitSymbol(panel.unit);
  const content = csvTable(
    csvTimeColumn(alignment),
    panel.series.map((entry) => ({
      header: `${entry.seriesName}${unit ? ` (${unit})` : ''} · ${entry.seriesId}`,
      qualityHeader: `${entry.seriesId} — quality`,
      series: entry,
      coordinateKey: panel.coordinateKey,
    }))
  );
  return withProvenance(content, provenance);
}

export function cohortBundleCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  provenance?: ComparisonProvenance
): string {
  const content = csvTable(
    csvTimeColumn(alignment),
    panels.flatMap((panel) => {
      const unit = formatUnitSymbol(panel.unit);
      return panel.series.map((entry) => ({
        header: `${panel.name}${unit ? ` (${unit})` : ''} — ${entry.seriesName} · ${entry.seriesId}`,
        qualityHeader: `${entry.seriesId} — quality`,
        series: entry,
        coordinateKey: panel.coordinateKey,
      }));
    })
  );
  return withProvenance(content, provenance);
}

/** One retained reading per row, preserving repeated times and each stored-unit panel. */
export function cohortBundleLongCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  provenance?: ComparisonProvenance
): string {
  const time = csvTimeColumn(alignment);
  const header = [
    'run_id',
    'run_name',
    'panel_id',
    'metric',
    'unit',
    time.header,
    ...OBSERVATION_TIME_HEADERS,
    'value',
    'quality',
    'gap_after',
    'downsampled',
    'original_point_count',
    'series_id',
    'acquisition_id',
    'coordinate_group',
    'descriptor',
    'observation_origin',
    ...SAMPLE_HEADERS,
  ];
  const rows = panels.flatMap((panel) =>
    panel.series.flatMap((series) =>
      series.samples.map((sample) => [
        series.runId,
        series.runName,
        panel.code,
        panel.name,
        series.unit ?? '',
        time.format(sample.hours),
        ...observationTimeCells(sample),
        sample.value === null ? '' : String(sample.value),
        sample.quality ?? '',
        String(sample.gapAfter),
        String(series.downsampled),
        String(series.originalPointCount),
        series.seriesId,
        series.acquisitionId ?? '',
        panel.coordinateKey,
        JSON.stringify(series.descriptor) ?? '',
        JSON.stringify(sample.observationOrigin) ?? '',
        ...sampleCells(sample),
      ])
    )
  );
  return withProvenance(
    [header, ...rows].map((row) => row.map(sanitizeCsvCell).join(',')).join('\n'),
    provenance
  );
}

/** Lowercase ASCII and dashes so the filename is portable; falls back to `cohort`. */
function slug(name: string): string {
  return (
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'cohort'
  );
}

function csvFilename(name: string): string {
  return `cohort-${slug(name)}-${new Date().toISOString().slice(0, 10)}.csv`;
}

export function withProvenance(
  content: string,
  provenance?:
    | ComparisonProvenance
    | Pick<
        PcaResponse,
        | 'calculation_version'
        | 'input_revisions'
        | 'catalog_fingerprint'
        | 'fingerprint'
        | 'request'
      >
): string {
  return provenance
    ? `# fermplot_provenance,${sanitizeCsvCell(JSON.stringify(provenance))}\n${content}`
    : content;
}

function treatmentCsv(
  columns: string[],
  rows: (string | number | null)[][],
  spread: TreatmentSpread,
  provenance?: ComparisonProvenance
): string {
  const header = [
    'time',
    'treatment',
    'n',
    'mean',
    'sd',
    'ci_low',
    'ci_high',
    'min',
    'max',
    ...columns,
  ];
  const body = [header, ...rows]
    .map((row) => row.map((cell) => sanitizeCsvCell(String(cell ?? ''))).join(','))
    .join('\n');
  return withProvenance(`# fermplot_spread,${spread}\n${body}`, provenance);
}

function statisticCells(
  statistics: TreatmentStatistics | undefined,
  quantiles: TreatmentQuantiles
) {
  const interval = statistics && treatmentConfidenceInterval(statistics, quantiles);
  return [
    statistics?.n ?? 0,
    statistics?.mean ?? null,
    statistics?.sd ?? null,
    interval?.low ?? null,
    interval?.high ?? null,
    statistics?.min ?? null,
    statistics?.max ?? null,
  ];
}

function exclusionsCell(exclusions: readonly TreatmentExclusion[] | undefined): string | null {
  return exclusions?.length ? JSON.stringify(exclusions) : null;
}

export function treatmentSeriesCsv(
  panels: readonly CohortPanel[],
  spread: TreatmentSpread,
  provenance?: ComparisonProvenance
): string {
  const rows = panels.flatMap(({ treatment }) =>
    treatment
      ? treatmentPointRows(treatment).map(
          ({ time, treatment: label, statistics, seriesCount, exclusions }) => [
            time,
            label,
            ...statisticCells(statistics, treatment.quantiles),
            treatment.grid.panel_id,
            treatment.grid.panel.metric_code,
            treatment.grid.panel.unit_symbol,
            treatment.grid.panel.frame,
            seriesCount + exclusions.length,
            seriesCount,
            exclusionsCell(exclusions),
          ]
        )
      : []
  );
  return treatmentCsv(
    [
      'panel_id',
      'metric',
      'unit',
      'coordinate_group',
      'treatment_n',
      'series_n',
      'series_exclusions',
    ],
    rows,
    spread,
    provenance
  );
}

export function treatmentSummaryCsv(
  treatments: Readonly<NonNullable<RunComparisonResponse['treatments']>>,
  columns: readonly TreatmentSummaryColumn[],
  spread: TreatmentSpread,
  quantiles: TreatmentQuantiles,
  provenance?: ComparisonProvenance
): string {
  const rows = treatments.flatMap(({ id, label, run_ids }) =>
    columns.map(({ column, panelId, cells }) => {
      const cell = cells.get(id);
      const atTime = column.aggregation === 'at_t';
      const exclusions = exclusionsCell(cell?.exclusions);
      return [
        atTime ? (column.atHours ?? 0) : null,
        label,
        ...statisticCells(cell?.statistics, quantiles),
        panelId ?? null,
        column.metricCode,
        cell?.unit ?? null,
        column.aggregation,
        run_ids.length,
        atTime ? null : exclusions,
        atTime ? exclusions : null,
      ];
    })
  );
  return treatmentCsv(
    [
      'panel_id',
      'metric',
      'unit',
      'aggregation',
      'treatment_n',
      'series_exclusions',
      'time_exclusions',
    ],
    rows,
    spread,
    provenance
  );
}

export function downloadComparisonCsv(content: string, label: string): void {
  downloadFile(new Blob([content], CSV_BLOB_OPTIONS), csvFilename(label), CSV_URL_GRACE_MS);
}

export function downloadCohortPanelCsv(
  panel: CohortPanel,
  alignment: CompareAlignment,
  provenance?: ComparisonProvenance
): void {
  downloadFile(
    new Blob([cohortPanelCsv(panel, alignment, provenance)], CSV_BLOB_OPTIONS),
    csvFilename(panel.name),
    CSV_URL_GRACE_MS
  );
}

/**
 * One CSV for the whole cohort. Chrome and Safari block a second programmatic download
 * without the "multiple downloads" permission, so a file per panel arrived as one file.
 */
export function downloadCohortBundleCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  label: string,
  provenance?: ComparisonProvenance
): void {
  downloadFile(
    new Blob([cohortBundleCsv(panels, alignment, provenance)], CSV_BLOB_OPTIONS),
    csvFilename(label),
    CSV_URL_GRACE_MS
  );
}

export function downloadCohortLongCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  label: string,
  provenance?: ComparisonProvenance
): void {
  downloadFile(
    new Blob([cohortBundleLongCsv(panels, alignment, provenance)], CSV_BLOB_OPTIONS),
    csvFilename(`${label}-long`),
    CSV_URL_GRACE_MS
  );
}
