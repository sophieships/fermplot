import { logError } from '@/lib/error-utils';
import type { ExportOptions, RunView } from '../types';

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

  const escapeCell = (cell: string): string => {
    if (cell.includes(',') || cell.includes('"') || cell.includes('\n')) {
      return `"${cell.replace(/"/g, '""')}"`;
    }
    return cell;
  };

  return [headers.join(','), ...rows.map((row) => row.map(escapeCell).join(','))].join('\n');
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

    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  } catch (err) {
    logError(err);
    throw err;
  }
}
