import { IconX } from '@tabler/icons-react';
import { useMemo } from 'react';
import { ColumnValue } from '@/components/column-value';
import { Button } from '@/components/ui/button';
import { countLabel } from '@/lib/count-label';
import { decimalPlaces, NO_VALUE } from '@/lib/format-measurement';
import { exclusionReasonLabels } from '@/lib/treatment-exclusions';
import { formatUnitSymbol } from '@/lib/units';
import { anchorEventName } from '../lib/compare-alignment';
import type { CohortPanel } from '../lib/compare-cohort';
import { type CompareColumn, columnKey } from '../lib/compare-summary';
import {
  type TreatmentComparison,
  type TreatmentSpread,
  type TreatmentStatistics,
  treatmentText,
} from '../lib/treatment-statistics';
import {
  type TreatmentExclusionGroup,
  type TreatmentSummaryMetric,
  treatmentExclusionGroups,
  treatmentSummaryColumns,
} from '../lib/treatment-summary';
import { AddColumnPopover } from './add-column-popover';

function TreatmentStatisticsCell({
  statistics,
  text,
  places,
  rowCount,
  unit,
}: {
  statistics?: TreatmentStatistics;
  text?: ReturnType<typeof treatmentText>;
  places: number;
  rowCount: number;
  unit?: string | null;
}) {
  const count = statistics?.n;
  const details = [text?.note, count !== undefined && count !== rowCount ? `n = ${count}` : null]
    .filter(Boolean)
    .join(' · ');
  const symbol = formatUnitSymbol(unit ?? null);
  return (
    <>
      <ColumnValue text={text?.mean ?? NO_VALUE} places={places} />
      {symbol && statistics?.mean != null && ` ${symbol}`}
      {details && <span className="block text-xs text-muted-foreground">{details}</span>}
    </>
  );
}

function TreatmentExclusionNotice({ groups }: { groups: readonly TreatmentExclusionGroup[] }) {
  if (groups.length === 0) return null;
  const runs = new Set(groups.flatMap((group) => group.runs.map(({ run_id }) => run_id)));
  return (
    <details className="border-t px-3 py-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer font-medium">
        {countLabel(runs.size, 'run')} excluded from some treatment results
      </summary>
      <ul className="mt-2 space-y-1">
        {groups.map(({ id, result, scope, treatment, runs }) => (
          <li key={id}>
            {result} · {treatment} · {scope}:{' '}
            {runs
              .map(({ run_name, reason }) => `${run_name} (${exclusionReasonLabels[reason]})`)
              .join(', ')}
          </li>
        ))}
      </ul>
    </details>
  );
}

interface TreatmentSummaryTableProps {
  comparison: TreatmentComparison;
  panels: readonly CohortPanel[];
  metrics: readonly TreatmentSummaryMetric[];
  columns: readonly CompareColumn[];
  /** Absent on a saved comparison, whose columns cannot change. */
  onColumnsChange?: (columns: readonly CompareColumn[]) => void;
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
  const summary = useMemo(
    () => treatmentSummaryColumns(comparison, panels, columns, metrics),
    [comparison, panels, columns, metrics]
  );
  const exclusions = useMemo(
    () => treatmentExclusionGroups(comparison, panels, summary, metrics),
    [comparison, panels, summary, metrics]
  );
  const displayed = useMemo(
    () =>
      summary.map((entry) => {
        const texts = new Map(
          Array.from(entry.cells, ([treatment, { statistics }]) => [
            treatment,
            treatmentText(statistics, spread, comparison.t_quantiles),
          ])
        );
        const places = Array.from(texts.values(), ({ mean }) => decimalPlaces(mean));
        return { ...entry, texts, places: Math.max(0, ...places) };
      }),
    [comparison.t_quantiles, summary, spread]
  );
  return (
    <section className="mt-4 rounded-lg border bg-card" aria-label="Treatment summary">
      <header className="flex h-10 items-center justify-between gap-2 border-b px-3">
        <h2 className="text-sm font-medium">Treatment summary</h2>
        {onColumnsChange && (
          <AddColumnPopover
            metrics={metrics}
            columns={columns}
            anchorEvent={anchorEventName(comparison)}
            onAdd={(column) => onColumnsChange([...columns, column])}
          />
        )}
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
                    {onColumnsChange && (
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
                    )}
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
                {displayed.map(({ id: columnId, column, cells, texts, places }) => {
                  const cell = cells.get(id);
                  return (
                    <td
                      key={columnId}
                      className="px-2.5 py-1.5 text-right font-mono whitespace-nowrap"
                    >
                      <TreatmentStatisticsCell
                        statistics={cell?.statistics}
                        text={texts.get(id)}
                        places={places}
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
      <TreatmentExclusionNotice groups={exclusions} />
    </section>
  );
}
