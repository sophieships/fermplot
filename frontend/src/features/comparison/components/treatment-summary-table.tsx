import { IconX } from '@tabler/icons-react';
import { useMemo } from 'react';
import { Button } from '@/components/ui/button';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { formatUnitSymbol } from '@/lib/units';
import type { CohortPanel } from '../lib/compare-cohort';
import { type CompareColumn, columnKey } from '../lib/compare-summary';
import {
  formatTreatmentValue,
  type TreatmentQuantiles,
  type TreatmentSpread,
  type TreatmentStatistics,
  treatmentSpreadText,
} from '../lib/treatment-statistics';
import { type TreatmentSummaryMetric, treatmentSummaryColumns } from '../lib/treatment-summary';
import { AddColumnPopover } from './add-column-popover';

function TreatmentStatisticsCell({
  statistics,
  spread,
  quantiles,
  rowCount,
  unit,
}: {
  statistics?: TreatmentStatistics;
  spread: TreatmentSpread;
  quantiles: TreatmentQuantiles;
  rowCount: number;
  unit?: string | null;
}) {
  const note = statistics && treatmentSpreadText(statistics, spread, quantiles);
  const count = statistics?.n;
  const details = [note, count !== undefined && count !== rowCount ? `n = ${count}` : null]
    .filter(Boolean)
    .join(' · ');
  const symbol = formatUnitSymbol(unit ?? null);
  return (
    <>
      {formatTreatmentValue(statistics?.mean)}
      {symbol && statistics?.mean != null && ` ${symbol}`}
      {details && <span className="block text-xs text-muted-foreground">{details}</span>}
    </>
  );
}

interface TreatmentSummaryTableProps {
  comparison: RunComparisonResponse;
  panels: readonly CohortPanel[];
  metrics: readonly TreatmentSummaryMetric[];
  columns: readonly CompareColumn[];
  onColumnsChange: (columns: readonly CompareColumn[]) => void;
  spread: TreatmentSpread;
}

export function TreatmentSummaryTable({
  comparison,
  panels,
  metrics,
  columns,
  onColumnsChange,
  spread,
}: TreatmentSummaryTableProps) {
  const displayed = useMemo(
    () => treatmentSummaryColumns(comparison, panels, columns, metrics),
    [comparison, panels, columns, metrics]
  );
  return (
    <section className="mt-4 rounded-lg border bg-card" aria-label="Treatment summary">
      <header className="flex h-10 items-center justify-between gap-2 border-b px-3">
        <h2 className="text-sm font-medium">Treatment summary</h2>
        <AddColumnPopover
          metrics={metrics}
          columns={columns}
          onAdd={(column) => onColumnsChange([...columns, column])}
        />
      </header>
      <div className="overflow-auto">
        <table className="w-full border-separate border-spacing-0 text-sm">
          <thead>
            <tr className="text-xs text-muted-foreground">
              <th scope="col" className="border-b px-2.5 py-2 text-left font-medium">
                Treatment
              </th>
              <th scope="col" className="border-b px-2.5 py-2 text-right font-medium">
                n
              </th>
              {displayed.map(({ id, heading, column }) => (
                <th key={id} scope="col" className="border-b px-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1 whitespace-nowrap">
                    {heading}
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-5"
                      aria-label={`Remove ${heading}`}
                      onClick={() =>
                        onColumnsChange(
                          columns.filter((entry) => columnKey(entry) !== columnKey(column))
                        )
                      }
                    >
                      <IconX aria-hidden="true" />
                    </Button>
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(comparison.treatments ?? []).map(({ id, label, run_ids }) => (
              <tr key={id} className="border-b">
                <th scope="row" className="px-2.5 py-1.5 text-left font-medium whitespace-nowrap">
                  {label}
                </th>
                <td className="px-2.5 py-1.5 text-right font-mono">{run_ids.length}</td>
                {displayed.map(({ id: columnId, column, cells }) => {
                  const cell = cells.get(id);
                  return (
                    <td
                      key={columnId}
                      className="px-2.5 py-1.5 text-right font-mono whitespace-nowrap"
                    >
                      <TreatmentStatisticsCell
                        statistics={cell?.statistics}
                        spread={spread}
                        quantiles={comparison.t_quantiles}
                        rowCount={run_ids.length}
                        unit={column.aggregation === 'at_t' ? cell?.unit : null}
                      />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
