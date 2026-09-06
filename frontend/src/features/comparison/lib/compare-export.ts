import type { ScientificProvenance } from '@/components/charts/chart-export-provenance';
import { formatUnitSymbol } from '@/lib/units';
import { type CompareAlignment, compareAlignmentOption } from './compare-alignment';
import type { CohortPanel, CohortSample } from './compare-cohort';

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
  samples: readonly CohortSample[];
}

/**
 * Columns joined on the times they share. A cell with no reading is empty, never zero.
 * Every value column is followed by its quality column: the reader gets `suspect` rows in
 * the export, and `docs/contracts/run-data.md` forbids handing them over as ordinary data.
 */
function csvTable(time: CsvTimeColumn, columns: readonly CsvColumn[]): string {
  const hours = new Set<number>();
  const byColumn = columns.map((column) => {
    const cells = new Map<number, CohortSample>();
    for (const sample of column.samples) {
      cells.set(sample.hours, sample);
      hours.add(sample.hours);
    }
    return cells;
  });

  const rows = [...hours]
    .sort((left, right) => left - right)
    .map((hour) => [
      time.format(hour),
      ...byColumn.flatMap((cells) => {
        const sample = cells.get(hour);
        return sample === undefined || sample.value === null
          ? ['', '']
          : [String(sample.value), sample.quality];
      }),
    ]);

  const header = [
    time.header,
    ...columns.flatMap((column) => [column.header, column.qualityHeader]),
  ];
  return [header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n');
}

export function cohortPanelCsv(panel: CohortPanel, alignment: CompareAlignment, provenance?: ScientificProvenance): string {
  const unit = formatUnitSymbol(panel.unit);
  const content = csvTable(
    csvTimeColumn(alignment),
    panel.series.map((entry) => ({
      header: unit ? `${entry.runName} (${unit})` : entry.runName,
      qualityHeader: `${entry.runName} — quality`,
      samples: entry.samples,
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
        header: `${panel.name}${unit ? ` (${unit})` : ''} — ${entry.runName}`,
        qualityHeader: `${panel.name} — ${entry.runName} — quality`,
        samples: entry.samples,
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
    'run_id', 'run_name', 'panel_id', 'metric', 'unit', time.header, 'value', 'quality',
    'gap_after', 'downsampled', 'original_point_count',
  ];
  const rows = panels.flatMap((panel) => panel.series.flatMap((series) =>
    series.samples.map((sample) => [
      series.runId, series.runName, panel.code, panel.name, series.unit ?? '',
      time.format(sample.hours), sample.value === null ? '' : String(sample.value), sample.quality,
      String(sample.gapAfter), String(series.downsampled), String(series.originalPointCount),
    ])
  ));
  return withProvenance([header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n'), provenance);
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
  return provenance ? `# fermplot_provenance,${csvCell(JSON.stringify(provenance))}\n${content}` : content;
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

export function downloadCohortPanelCsv(panel: CohortPanel, alignment: CompareAlignment, provenance?: ScientificProvenance): void {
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
  panels: readonly CohortPanel[], alignment: CompareAlignment, label: string,
  provenance?: ScientificProvenance
): void {
  downloadCsv(cohortBundleLongCsv(panels, alignment, provenance), csvFilename(`${label}-long`));
}
