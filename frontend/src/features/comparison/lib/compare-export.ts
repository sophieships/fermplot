import type { CohortPanel } from './compare-cohort';

/**
 * One cohort panel as a CSV: a column of t, then a column per run.
 *
 * The same arrangement the "View as table" sheet shows, because they answer the same
 * question — the sheet is capped at 500 rows and this is the way to the rest, so the two
 * must not disagree about what a row *is*.
 */

/** RFC 4180 quoting, applied only where it is needed. A run name may hold a comma. */
function csvCell(value: string): string {
  return /[",\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value;
}

export function cohortPanelCsv(panel: CohortPanel): string {
  const byHour = new Map<number, Map<string, number | null>>();
  for (const entry of panel.series) {
    for (const sample of entry.samples) {
      const row = byHour.get(sample.hours) ?? new Map<string, number | null>();
      row.set(entry.runId, sample.value);
      byHour.set(sample.hours, row);
    }
  }

  const header = [
    't_hours',
    // The unit rides in the header, once per column, rather than beside every number.
    ...panel.series.map((entry) =>
      panel.unit ? `${entry.runName} (${panel.unit})` : entry.runName
    ),
  ];
  const rows = [...byHour.entries()]
    .sort(([left], [right]) => left - right)
    .map(([hours, values]) => [
      String(hours),
      // Empty, not zero: a run that stopped before this t has no reading here, and a 0
      // would be read as one.
      ...panel.series.map((entry) => {
        const value = values.get(entry.runId);
        return value === undefined || value === null ? '' : String(value);
      }),
    ]);

  return [header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n');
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

/** Grace period before an object URL is released, matching `export-run-chart.ts`. */
const OBJECT_URL_GRACE_MS = 1000;

export function downloadCohortPanelCsv(panel: CohortPanel): void {
  const url = URL.createObjectURL(
    new Blob([cohortPanelCsv(panel)], { type: 'text/csv;charset=utf-8' })
  );
  // Scheduled before the click, so the URL is released even if the click throws.
  setTimeout(() => URL.revokeObjectURL(url), OBJECT_URL_GRACE_MS);
  const link = document.createElement('a');
  link.href = url;
  link.download = `cohort-${slug(panel.name)}-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
  }
}
