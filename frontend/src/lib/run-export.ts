import { formulaSafe } from '@/lib/csv-safety';
import { downloadFile } from '@/lib/download';
import { seedBankLabel } from '@/lib/run-utils';
import type { ExportOptions, RunView } from './run-types';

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

function linksByRun(train: ExportOptions['seedTrain']) {
  const labels = new Map(train.runs.map((run) => [run.id, run.name + ' (' + run.id + ')']));
  const links = new Map<string, string[]>();
  for (const link of train.links) {
    const source = link.source_run_id ? labels.get(link.source_run_id) : seedBankLabel(link);
    const description = [
      source + ' → ' + labels.get(link.run_id),
      link.volume_ml != null && link.volume_ml + ' mL',
      link.transferred_at,
    ]
      .filter(Boolean)
      .join(' · ');
    for (const id of [link.source_run_id, link.run_id]) {
      if (!id) continue;
      const rows = links.get(id) ?? [];
      rows.push(description);
      links.set(id, rows);
    }
  }
  return links;
}

function runsToCSV(runs: RunView[], links: Map<string, string[]>): string {
  const headers = ['Name', 'Status', 'Start Time', 'End Time', 'Created At', 'Experiment ID'];

  const linked = runs.some((run) => links.has(run.id));
  if (linked) headers.push('Seed links');
  const rows = runs.map((run) => [
    run.name,
    run.status,
    run.startTime?.toISOString() || '',
    run.endTime?.toISOString() || '',
    run.createdAt?.toISOString() || '',
    run.experimentId || '',
    ...(linked ? [links.get(run.id)?.join(' | ') ?? ''] : []),
  ]);

  return [headers.join(','), ...rows.map((row) => row.map(sanitizeCsvCell).join(','))].join('\n');
}

function runsToJSON(runs: RunView[], links: Map<string, string[]>): string {
  const exportData = runs.map((run) => ({
    name: run.name,
    status: run.status,
    startTime: run.startTime,
    endTime: run.endTime,
    createdAt: run.createdAt,
    experimentId: run.experimentId,
    timezone: run.timezone,
    seedLinks: links.get(run.id),
  }));

  return JSON.stringify(exportData, null, 2);
}

export async function exportRuns(runs: RunView[], options: ExportOptions): Promise<void> {
  if (runs.length === 0) {
    throw new Error('No runs to export');
  }

  const timestamp = new Date().toISOString().split('T')[0];
  const isCSV = options.format === 'csv';

  const links = linksByRun(options.seedTrain);
  const content = isCSV ? runsToCSV(runs, links) : runsToJSON(runs, links);
  const filename = `bioprocess-runs-${timestamp}.${isCSV ? 'csv' : 'json'}`;
  const mimeType = isCSV ? 'text/csv' : 'application/json';

  downloadFile(new Blob([content], { type: mimeType }), filename);
}
