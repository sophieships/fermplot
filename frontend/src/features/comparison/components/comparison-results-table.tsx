'use client';

import { Badge } from '@/components/ui/badge';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { ChartTheme } from '@/lib/chart-theme';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { comparisonSeriesTableRows } from '../lib/comparison-chart-options';
import { runColor } from '../lib/run-color-slots';

/** One row per returned series: what was plotted, from how much, and how it was flagged. */

export function MissingSeriesSummary({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
}) {
  if (comparison.missing_series.length === 0) return null;

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-t px-4 py-3 text-xs text-muted-foreground"
      data-testid="missing-series-list"
    >
      <span className="font-medium text-foreground">
        {comparison.missing_series.length} missing series
      </span>
      {comparison.missing_series.map((item) => (
        <Badge key={`${item.run_id}-${item.variable_name}`} variant="outline" className="text-xs">
          {runNames.get(item.run_id) ?? item.run_id}: {item.variable_name}
        </Badge>
      ))}
    </div>
  );
}

export function ComparisonResultsTable({
  comparison,
  runNames,
  runSlots,
  theme,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
  runSlots: ReadonlyMap<string, number>;
  theme: ChartTheme;
}) {
  const rows = comparisonSeriesTableRows(comparison, runNames);

  return (
    <div className="overflow-x-auto" data-testid="comparison-series-table">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Metric</TableHead>
            <TableHead>Unit</TableHead>
            <TableHead className="text-right">Plotted</TableHead>
            <TableHead className="text-right">Raw</TableHead>
            <TableHead className="text-right">Latest</TableHead>
            <TableHead>Quality</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.key}>
              <TableCell className="max-w-56 font-medium">
                <span className="flex min-w-0 items-center gap-2">
                  {/* The run's chart colour, so a row can be matched to a curve. */}
                  <span
                    aria-hidden="true"
                    data-testid={`comparison-run-swatch-${row.runId}`}
                    className="size-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: runColor(theme, runSlots, row.runId) }}
                  />
                  <span className="truncate">{row.runName}</span>
                </span>
              </TableCell>
              <TableCell>{row.metricName}</TableCell>
              <TableCell>{row.unit ?? '--'}</TableCell>
              <TableCell className="text-right">{row.plottedPoints}</TableCell>
              <TableCell className="text-right">{row.rawPoints}</TableCell>
              <TableCell className="text-right">{row.latestLabel}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {row.qualitySummary}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
