import { formulaSafe } from '@/lib/csv-safety';
import type { ExportOptions, RunView } from '../types';

// Adds `csv.writer`'s QUOTE_MINIMAL on top of the formula prefix, so a cell needing both gets both.
export function sanitizeCsvCell(cell: string): string {
  const escaped = formulaSafe(cell);

  // `\r` too: a bare CR inside an unquoted field ends the record for RFC 4180 parsers and
  // Excel, so every column after it shifts.
  if (/[,"\n\r]/.test(escaped)) {
    return `"${escaped.replace(/"/g, '""')}"`;
  }
  return escaped;
}

function runsToCSV(runs: RunView[]): string {
  const headers = ['Name', 'Status', 'Start Time', 'End Time', 'Created At', 'Experiment ID'];

  const rows = runs.map((run) => [
    run.name,
    run.status,
    run.startTime?.toISOString() || '',
    run.endTime?.toISOString() || '',
    run.createdAt?.toISOString() || '',
    run.experimentId || '',
  ]);

  return [headers.join(','), ...rows.map((row) => row.map(sanitizeCsvCell).join(','))].join('\n');
}

function runsToJSON(runs: RunView[]): string {
  const exportData = runs.map((run) => ({
    name: run.name,
    status: run.status,
    startTime: run.startTime,
    endTime: run.endTime,
    createdAt: run.createdAt,
    experimentId: run.experimentId,
    timezone: run.timezone,
  }));

  return JSON.stringify(exportData, null, 2);
}

const OBJECT_URL_TTL_MS = 60_000;

// Revoking the object URL in the same task as `click()` aborts the download on some browsers.
export const OBJECT_URL_GRACE_MS = 1000;

// The anchor is appended before click(): a detached one does not fire in every browser.
// The object URL is revoked on a timer: revoking synchronously after click() cancels the
// download in WebKit, most readily on large blobs.
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), OBJECT_URL_TTL_MS);
}

export async function exportRuns(runs: RunView[], options: ExportOptions): Promise<void> {
  if (runs.length === 0) {
    throw new Error('No runs to export');
  }

  const timestamp = new Date().toISOString().split('T')[0];
  const isCSV = options.format === 'csv';

  const content = isCSV ? runsToCSV(runs) : runsToJSON(runs);
  const filename = `bioprocess-runs-${timestamp}.${isCSV ? 'csv' : 'json'}`;
  const mimeType = isCSV ? 'text/csv' : 'application/json';

  downloadBlob(new Blob([content], { type: mimeType }), filename);
}
