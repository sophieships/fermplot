import type { ExportOptions, Run } from '../types';
import { formatDuration } from './mock-data';

// Convert runs to CSV format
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

  // Add measurement headers if requested
  if (options.includeMeasurements) {
    const measurementCodes = options.measurementCodes || [
      'od_600',
      'do',
      'ph',
      'glucose',
      'product_concentration',
    ];

    measurementCodes.forEach((code) => {
      headers.push(`${code} (Latest)`);
    });
  }

  // Add metadata headers if requested
  if (options.includeMetadata) {
    headers.push('Operator', 'Notes', 'Tags');
  }

  // Build CSV rows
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

    // Add measurement values
    if (options.includeMeasurements) {
      const measurementCodes = options.measurementCodes || [
        'od_600',
        'do',
        'ph',
        'glucose',
        'product_concentration',
      ];

      measurementCodes.forEach((code) => {
        const measurement = run.measurements.find((m) => m.code === code);
        row.push(measurement?.latestValue?.toString() || '');
      });
    }

    // Add metadata
    if (options.includeMetadata) {
      row.push(
        run.metadata?.operator || '',
        run.metadata?.notes || '',
        run.metadata?.tags?.join('; ') || ''
      );
    }

    return row;
  });

  // Combine headers and rows
  const csvContent = [
    headers.join(','),
    ...rows.map((row) =>
      row
        .map((cell) => {
          // Escape commas and quotes in cell values
          if (typeof cell === 'string' && (cell.includes(',') || cell.includes('"'))) {
            return `"${cell.replace(/"/g, '""')}"`;
          }
          return cell;
        })
        .join(',')
    ),
  ].join('\n');

  return csvContent;
}

// Convert runs to JSON format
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

// Main export function
export async function exportRuns(runs: Run[], options: ExportOptions): Promise<void> {
  if (runs.length === 0) {
    alert('No runs to export');
    return;
  }

  let content: string;
  let filename: string;
  let mimeType: string;

  const timestamp = new Date().toISOString().split('T')[0];

  if (options.format === 'csv') {
    content = runsToCSV(runs, options);
    filename = `bioprocess-runs-${timestamp}.csv`;
    mimeType = 'text/csv';
  } else {
    content = runsToJSON(runs, options);
    filename = `bioprocess-runs-${timestamp}.json`;
    mimeType = 'application/json';
  }

  // Create blob and download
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
