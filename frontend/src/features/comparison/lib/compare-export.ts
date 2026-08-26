import { formatUnitSymbol } from '@/lib/units';
import { type CompareAlignment, compareAlignmentOption } from './compare-alignment';
import type { CohortPanel, CohortSample } from './compare-cohort';

/**
 * Cohort numbers as CSV: one panel on its own, or the whole cohort as a single file.
 *
 * The per-panel table is the same arrangement the "View as table" sheet shows, because
 * they answer the same question — the sheet is capped at 500 rows and this is the way to
 * the rest, so the two must not disagree about what a row *is*. The bundle is every panel
 * joined on time, which is the only shape a browser will actually deliver in one click.
 */

/** RFC 4180 quoting, applied only where it is needed. A run name may hold a comma. */
function csvCell(value: string): string {
  return /[",\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value;
}

const MS_PER_HOUR = 3_600_000;

/** How the first column is written: what it is called, and what an hour becomes in it. */
interface CsvTimeColumn {
  header: string;
  format: (hours: number) => string;
}

/**
 * The time column, named by what its hours are measured from.
 *
 * `sample.hours` is not one quantity. Under an alignment it is elapsed hours from that
 * run's own anchor event; under Clock time it is hours since the Unix epoch, because the
 * axis keeps its hours and moves the origin (`compare-cohort.ts`, `clockHours`). A column
 * headed `t_hours` therefore printed `496012.5` for a wall-clock export — a true number
 * under a name that makes it unreadable — so clock mode gets the ISO timestamp it
 * actually is, and an aligned mode names the anchor in the header.
 *
 * The axis mode is read off the alignment rather than passed beside it: they are one
 * decision, and two arguments could disagree about which column this is. The alignment
 * with no anchor event *is* the clock one (`alignmentAxisMode`), so the anchor answers
 * both questions at once — which shape the hours are, and what to call them.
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

/** One column of a CSV table: what its header says, and the readings it prints. */
interface CsvColumn {
  header: string;
  samples: readonly CohortSample[];
}

/**
 * Columns joined on the times they share, as one CSV.
 *
 * Every column contributes its own hours to the row keys, so a cohort whose runs were
 * sampled on different schedules still comes out as one table rather than as a diagonal.
 * A cell is empty, never zero, where a column has no reading at that t: a run that stopped
 * before this hour has no value here, and a 0 would be read as one.
 */
function csvTable(time: CsvTimeColumn, columns: readonly CsvColumn[]): string {
  const hours = new Set<number>();
  const byColumn = columns.map((column) => {
    const values = new Map<number, number | null>();
    for (const sample of column.samples) {
      values.set(sample.hours, sample.value);
      hours.add(sample.hours);
    }
    return values;
  });

  const rows = [...hours]
    .sort((left, right) => left - right)
    .map((hour) => [
      time.format(hour),
      ...byColumn.map((values) => {
        const value = values.get(hour);
        return value === undefined || value === null ? '' : String(value);
      }),
    ]);

  return [[time.header, ...columns.map((column) => column.header)], ...rows]
    .map((row) => row.map(csvCell).join(','))
    .join('\n');
}

export function cohortPanelCsv(panel: CohortPanel, alignment: CompareAlignment): string {
  const unit = formatUnitSymbol(panel.unit);
  return csvTable(
    csvTimeColumn(alignment),
    panel.series.map((entry) => ({
      // The unit rides in the header, once per column, rather than beside every number.
      header: unit ? `${entry.runName} (${unit})` : entry.runName,
      samples: entry.samples,
    }))
  );
}

/**
 * The whole cohort as one table: a column per metric × run, rows keyed by time.
 *
 * The header carries the metric *and* the run because a bundle mixes both, and the unit
 * rides there too — once per column rather than beside every number, and omitted entirely
 * for a metric that has no unit by nature.
 */
export function cohortBundleCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment
): string {
  return csvTable(
    csvTimeColumn(alignment),
    panels.flatMap((panel) => {
      const unit = formatUnitSymbol(panel.unit);
      return panel.series.map((entry) => ({
        header: `${panel.name}${unit ? ` (${unit})` : ''} — ${entry.runName}`,
        samples: entry.samples,
      }));
    })
  );
}

/**
 * Lowercase ASCII-and-dashes, so the filename survives every OS the app runs on;
 * a name with no ASCII left to keep falls back to `cohort`.
 */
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

export function downloadCohortPanelCsv(panel: CohortPanel, alignment: CompareAlignment): void {
  downloadCsv(cohortPanelCsv(panel, alignment), csvFilename(panel.name));
}

/**
 * The cohort's numbers as **one** download.
 *
 * A file per panel is not a bundle any browser will hand over: Chrome and Safari block
 * programmatic downloads after the first unless the site already holds the "multiple
 * downloads" permission, so a four-panel cohort arrived as one CSV and three silent
 * drops — the worst possible failure for an action whose only success signal is a file
 * appearing somewhere else. One table of every panel is the same numbers in something a
 * spreadsheet opens, and needs no zip dependency to get there.
 */
export function downloadCohortBundleCsv(
  panels: readonly CohortPanel[],
  alignment: CompareAlignment,
  label: string
): void {
  downloadCsv(cohortBundleCsv(panels, alignment), csvFilename(label));
}
