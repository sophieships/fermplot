import { metricColumnParam, type RunSummaryEntry, runsAPI } from '@/lib/api/endpoints/runs';
import type { MetricColumn } from '@/lib/metric-columns';
import type { ExportOptions, RunView } from '@/lib/run-types';
import { RUNS_PAGE_SIZE } from '../hooks/use-runs-list';
import { summaryUnavailableLabel } from './summary-availability';

function metricCells(metric: RunSummaryEntry['metrics'][number]) {
  const notes = [];
  const tied = (metric.tie_count ?? 0) > 1;
  if (metric.unavailable_reason) {
    notes.push(summaryUnavailableLabel(metric.unavailable_reason, metric.series_count));
  } else if (tied) {
    notes.push(`${metric.tie_count} readings share the final time.`);
  } else if (metric.value === null) {
    notes.push(metric.aggregation === 'last' ? 'Last reading missing.' : 'No value.');
  }
  if (metric.skipped_readings) notes.push(`${metric.skipped_readings} skipped.`);
  if (metric.excluded_observation_count) {
    notes.push(`${metric.excluded_observation_count} observations withheld by eligibility.`);
  }
  // The column unit is null for a mixed page. Keep the actual unit beside every value.
  return [
    metric.unavailable_reason || tied ? '' : (metric.value ?? ''),
    metric.unit ?? '',
    notes.join(' '),
  ];
}

export async function exportMetricColumns(
  runs: readonly RunView[],
  selected: readonly MetricColumn[],
  signal: AbortSignal
): Promise<ExportOptions['metrics']> {
  if (!selected.length) return;
  const columns = selected.map(({ code, aggregation }) => metricColumnParam(code, aggregation));
  const values = new Map<string, (string | number)[]>();
  const headers: string[] = [];
  for (let offset = 0; offset < runs.length; offset += RUNS_PAGE_SIZE) {
    const ids = runs.slice(offset, offset + RUNS_PAGE_SIZE).map((run) => run.id);
    const page = await runsAPI.summary({ ids, columns }, { signal });
    if (offset === 0) {
      for (const column of selected) {
        const match = page.columns.find(
          (item) => item.code === column.code && item.aggregation === column.aggregation
        );
        if (!match) throw new Error('The requested metric column is unavailable.');
        const name = `${match.name} · ${column.aggregation}`;
        headers.push(name, `${name} · unit`, `${name} · notes`);
      }
    }
    for (const entry of page.runs) {
      const row = selected.flatMap(({ code, aggregation }) => {
        const metric = entry.metrics.find(
          (item) => item.code === code && item.aggregation === aggregation
        );
        if (!metric) throw new Error('The run summary is incomplete.');
        return metricCells(metric);
      });
      values.set(entry.run_id, row);
    }
  }
  return {
    headers,
    cellsFor(id) {
      const cells = values.get(id);
      if (!cells) throw new Error('A run is no longer available. Refresh the list and try again.');
      return cells;
    },
  };
}
