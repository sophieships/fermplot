import type { ExportOptions, Run } from '../types';
import { formatDuration } from './mock-data';

function runsToCSV(runs: Run[], options: ExportOptions): string {
  const headers = [
    'Run Number',
    'Experiment',
    'Status',
    'Start Time',
    'End Time',
    'Duration',
    'Cell Line',
    'Process Control',
    'Vessel Volume (L)',
  ];

  const defaultMeasurementCodes = ['od_600', 'do', 'ph', 'glucose', 'product_concentration'];

  if (options.includeMeasurements) {
    const codes = options.measurementCodes || defaultMeasurementCodes;
    headers.push(...codes.map((code) => `${code} (Latest)`));
  }

  if (options.includeMetadata) {
    headers.push('Operator', 'Notes', 'Tags');
  }

  const rows = runs.map((run) => {
    const row = [
      run.runNumber,
      run.experimentName,
      run.status,
      run.startTime.toISOString(),
      run.endTime?.toISOString() || '',
      formatDuration(run.duration),
      run.cellLine,
      run.processControl,
      run.vesselVolume.toString(),
    ];

    if (options.includeMeasurements) {
      const codes = options.measurementCodes || defaultMeasurementCodes;
      codes.forEach((code) => {
        const measurement = run.measurements.find((m) => m.code === code);
        row.push(measurement?.latestValue?.toString() || '');
      });
    }

    if (options.includeMetadata) {
      row.push(
        run.metadata?.operator || '',
        run.metadata?.notes || '',
        run.metadata?.tags?.join('; ') || ''
      );
    }

    return row;
  });

  const escapeCell = (cell: string): string => {
    if (cell.includes(',') || cell.includes('"')) {
      return `"${cell.replace(/"/g, '""')}"`;
    }
    return cell;
  };

  return [headers.join(','), ...rows.map((row) => row.map(escapeCell).join(','))].join('\n');
}

function runsToJSON(runs: Run[], options: ExportOptions): string {
  const exportData = runs.map((run) => {
    const exportRun: Record<string, unknown> = {
      runNumber: run.runNumber,
      experimentName: run.experimentName,
      status: run.status,
      startTime: run.startTime,
      endTime: run.endTime,
      duration: formatDuration(run.duration),
      cellLine: run.cellLine,
      processControl: run.processControl,
      vesselVolume: run.vesselVolume,
    };

    if (options.includeMeasurements) {
      exportRun.measurements = run.measurements.map((m) => ({
        code: m.code,
        name: m.displayName,
        latestValue: m.latestValue,
        unit: m.unit,
        category: m.category,
      }));
    }

    if (options.includeMetadata && run.metadata) {
      exportRun.metadata = run.metadata;
    }

    return exportRun;
  });

  return JSON.stringify(exportData, null, 2);
}

export async function exportRuns(runs: Run[], options: ExportOptions): Promise<void> {
  if (runs.length === 0) {
    alert('No runs to export');
    return;
  }

  const timestamp = new Date().toISOString().split('T')[0];
  const isCSV = options.format === 'csv';

  const content = isCSV ? runsToCSV(runs, options) : runsToJSON(runs, options);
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
}
