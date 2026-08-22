import { logError } from '@/lib/error-utils';
import type { ExportOptions, RunView } from '../types';

// A spreadsheet reads a cell starting with =, +, - or @ as a formula. TAB and CR are
// escaped too because a reader that trims them hands the trigger behind them straight to
// the parser. LF is deliberately absent: it is not on the OWASP list and no spreadsheet
// evaluates a cell whose text starts with a newline.
const FORMULA_TRIGGERS = new Set(['=', '+', '-', '@', '\t', '\r']);
const ESCAPE_PREFIX = "'";
// A signed or exponent-bearing number is data, not a formula: escaping it would corrupt
// the value the escaping exists to protect. Deliberately strict, so anything a spreadsheet
// would not read as a plain number — "-1,000", "-inf" — is still ticked.
const NUMERIC = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/**
 * Render one CSV cell so neither a spreadsheet nor a parser can misread it.
 *
 * The escaping half mirrors `safe_cell` (`backend/app/services/csv_safety.py`) so a run
 * named `=cmd|'/c calc'!A1` does not travel differently depending on which button produced
 * the file. The quoting half mirrors what `SafeCsvWriter` gets from `csv.writer`'s
 * QUOTE_MINIMAL, which quotes on the delimiter, the quote character, and either half of
 * its `\r\n` line terminator. The prefix goes on before the quoting, so a cell that needs
 * both gets both.
 */
export function sanitizeCsvCell(cell: string): string {
  // Leading spaces do not stop a spreadsheet from evaluating what follows, so the trigger
  // is looked for behind them. Only the leading spaces are ignored, never a strip of the
  // whole cell: "\t-5" leads with a trigger even though the digits behind it look like a
  // number. Trailing whitespace is dropped for the numeric test alone, so "-5  " reads as
  // the number it is.
  const probe = cell.replace(/^ +/, '');
  const escaped =
    FORMULA_TRIGGERS.has(probe.slice(0, 1)) && !NUMERIC.test(probe.trimEnd())
      ? `${ESCAPE_PREFIX}${cell}`
      : cell;

  // `\r` belongs here as much as `\n`: a bare CR inside an unquoted field ends the record
  // for RFC 4180 parsers and for Excel, so the row splits and every column after it
  // shifts. It is already a formula trigger above — leaving it out of the quoting turned
  // one neutralised cell into a broken table.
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

/** How long an object URL outlives its click before the blob is released. */
const OBJECT_URL_TTL_MS = 60_000;

/**
 * Hand a blob to the browser as a download.
 *
 * The anchor is appended before it is clicked because a detached one does not fire the
 * download in every browser. The object URL is revoked on a timer rather than in the same
 * tick: revoking synchronously after `click()` cancels the download in WebKit before the
 * browser has committed to it, and it does so most readily on the large blobs that made
 * releasing the memory look urgent — a run bundle being exactly that. Deferring costs one
 * blob held for a minute; not deferring costs the file.
 */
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

  try {
    const content = isCSV ? runsToCSV(runs) : runsToJSON(runs);
    const filename = `bioprocess-runs-${timestamp}.${isCSV ? 'csv' : 'json'}`;
    const mimeType = isCSV ? 'text/csv' : 'application/json';

    downloadBlob(new Blob([content], { type: mimeType }), filename);
  } catch (err) {
    logError(err);
    throw err;
  }
}
