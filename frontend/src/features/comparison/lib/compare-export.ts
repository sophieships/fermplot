import type { ScientificProvenance } from '@/components/charts/chart-export-provenance';
import { formatUnitSymbol } from '@/lib/units';
import { type CompareAlignment, compareAlignmentOption } from './compare-alignment';
import type { CohortPanel, CohortSample, CohortRunSeries } from './compare-cohort';

/** RFC 4180 quoting where needed: a run name may hold a comma. */
function csvCell(value: string): string {
  return /[",\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value;
}

const MS_PER_HOUR = 3_600_000;

interface CsvTimeColumn {
  header: string;
  format: (hours: number) => string;
}

/**
 * The time column. Clock mode carries hours since the Unix epoch, so it prints an ISO
 * timestamp; an aligned mode prints elapsed hours and names the anchor in the header.
 */
function csvTimeColumn(alignment: CompareAlignment): CsvTimeColumn {
  const anchor = compareAlignmentOption(alignment).eventAnchor;
  if (anchor === null) {
    return {
      header: 'timestamp_utc',
      format: (hours) => new Date(hours * MS_PER_HOUR).toISOString(),
    };
  }
  return { header: `t_hours_from_${anchor}`, format: String };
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
  const groups = new Map<string, Set<number>>();
  const cells = columns.map((column) => {
    const byHour = new Map<number, CohortSample[]>();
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
        rows.push([
          coordinate,
          time.format(hour),
          String(occurrence + 1),
          ...columns.flatMap((column, index) => {
            const sample =
              column.coordinateKey === coordinate
                ? cells[index].get(hour)?.[occurrence]
                : undefined;
            return sample
              ? [
                  sample.value === null ? '' : String(sample.value),
                  sample.quality,
                  JSON.stringify(sample.observationOrigin),
                ]
              : ['', '', ''];
          }),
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
  ];
  return `# fermplot_series,${csvCell(JSON.stringify(descriptors))}\n${[header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n')}`;
}

export function cohortPanelCsv(
  panel: CohortPanel,
  alignment: CompareAlignment,
  provenance?: ScientificProvenance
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
  provenance?: ScientificProvenance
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
  provenance?: ScientificProvenance
): string {
  const time = csvTimeColumn(alignment);
  const header = [
    'run_id',
    'run_name',
    'panel_id',
    'metric',
    'unit',
    time.header,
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
        sample.value === null ? '' : String(sample.value),
        sample.quality,
        String(sample.gapAfter),
        String(series.downsampled),
        String(series.originalPointCount),
        series.seriesId,
        series.acquisitionId,
        panel.coordinateKey,
        JSON.stringify(series.descriptor),
        JSON.stringify(sample.observationOrigin),
      ])
    )
  );
  return withProvenance(
    [header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n'),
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

/** Grace period before an object URL is released, matching `export-run-chart.ts`. */
const OBJECT_URL_GRACE_MS = 1000;

function withProvenance(content: string, provenance?: ScientificProvenance): string {
  return provenance
    ? `# fermplot_provenance,${csvCell(JSON.stringify(provenance))}\n${content}`
    : content;
}

function downloadCsv(content: string, filename: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
  // Scheduled before the click, so the URL is released even if the click throws.
  setTimeout(() => URL.revokeObjectURL(url), OBJECT_URL_GRACE_MS);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
  }
}

export function downloadCohortPanelCsv(
  panel: CohortPanel,
  alignment: CompareAlignment,
  provenance?: ScientificProvenance
): void {
  downloadCsv(cohortPanelCsv(panel, alignment, provenance), csvFilename(panel.name));
}

/**
 * One CSV for the whole cohort. Chrome and Safari block a second programmatic download
 * without the "multiple downloads" permission, so a file per panel arrived as one file.
 */
export function downloadCohortBundleCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  label: string,
  provenance?: ScientificProvenance
): void {
  downloadCsv(cohortBundleCsv(panels, alignment, provenance), csvFilename(label));
}

export function downloadCohortLongCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  label: string,
  provenance?: ScientificProvenance
): void {
  downloadCsv(cohortBundleLongCsv(panels, alignment, provenance), csvFilename(`${label}-long`));
}
