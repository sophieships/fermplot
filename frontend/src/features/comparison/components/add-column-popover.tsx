import { IconPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  AGGREGATION_LABEL,
  COMPARE_AGGREGATIONS,
  type CompareAggregation,
  type CompareColumn,
  columnKey,
} from '@/features/comparison/lib/compare-summary';
import { formatUnitSymbol } from '@/lib/units';
import { COMPARISON_HOUR_LIMIT, MAX_COMPARISON_AT_TIMES } from '@/lib/validation/runs.schema';

interface AddColumnPopoverProps {
  metrics: readonly { code: string; name: string; unit: string | null }[];
  columns: readonly CompareColumn[];
  anchorEvent: string | null;
  onAdd: (column: CompareColumn) => void;
}

export function AddColumnPopover({ metrics, columns, anchorEvent, onAdd }: AddColumnPopoverProps) {
  const [open, setOpen] = useState(false);
  const [metricCode, setMetricCode] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [atHours, setAtHours] = useState('0');
  const atTimeLimit =
    columns.filter((column) => column.aggregation === 'at_t').length >= MAX_COMPARISON_AT_TIMES;

  const metric = metrics.find((entry) => entry.code === metricCode) ?? null;
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? metrics.filter(
        (entry) =>
          entry.name.toLowerCase().includes(needle) || entry.code.toLowerCase().includes(needle)
      )
    : metrics;

  function reset(next: boolean) {
    if (next) {
      setMetricCode(null);
      setQuery('');
    }
    setOpen(next);
  }

  function add(aggregation: CompareAggregation) {
    if (!metricCode) return;
    const hours = Number(atHours);
    const column: CompareColumn = {
      metricCode,
      aggregation,
      ...(aggregation === 'at_t' && Number.isFinite(hours) ? { atHours: hours } : {}),
    };
    if (columns.some((entry) => columnKey(entry) === columnKey(column))) {
      setOpen(false);
      return;
    }
    onAdd(column);
    setOpen(false);
  }

  return (
    <Popover open={open} onOpenChange={reset}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-sm border border-dashed border-border bg-transparent px-1.75 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          data-testid="add-column-button"
        >
          <IconPlus aria-hidden="true" className="size-3" />
          Add column
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-[300px] p-0" align="end" data-testid="add-column-popover">
        {metric === null ? (
          <>
            <div className="border-b px-2.5 pb-2">
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={`Search ${metrics.length} metrics`}
                aria-label="Search metrics"
              />
            </div>
            <div className="max-h-[260px] overflow-y-auto py-1">
              {matches.length === 0 && (
                <p className="px-3 py-4 text-sm text-muted-foreground">
                  {needle ? `No metrics match “${query}”.` : 'No metrics available.'}
                </p>
              )}
              {matches.map((entry) => (
                <button
                  key={entry.code}
                  type="button"
                  onClick={() => setMetricCode(entry.code)}
                  className="flex h-7 w-full items-center gap-2 px-3 text-left text-sm transition-colors hover:bg-accent"
                >
                  <span className="truncate">{entry.name}</span>
                  <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">
                    {formatUnitSymbol(entry.unit)}
                  </span>
                </button>
              ))}
            </div>
          </>
        ) : (
          <div className="p-2.5">
            <p className="pb-2 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">{metric.name}</span>
              {formatUnitSymbol(metric.unit) && (
                <span className="ml-1 font-mono">{formatUnitSymbol(metric.unit)}</span>
              )}{' '}
              — read as
            </p>
            <div className="flex flex-wrap gap-1.5">
              {COMPARE_AGGREGATIONS.filter((entry) => entry !== 'at_t').map((aggregation) => (
                <Button
                  key={aggregation}
                  variant="outline"
                  size="xs"
                  onClick={() => add(aggregation)}
                >
                  <span className="capitalize">{AGGREGATION_LABEL[aggregation]}</span>
                </Button>
              ))}
            </div>
            <div className="mt-2.5 flex items-center gap-1.5 border-t pt-2.5">
              <span className="text-xs text-muted-foreground">At t</span>
              <Input
                type="number"
                step="any"
                min={-COMPARISON_HOUR_LIMIT}
                max={COMPARISON_HOUR_LIMIT}
                value={atHours}
                onChange={(event) => setAtHours(event.target.value)}
                className="h-[26px] w-20 font-mono tabular-nums"
                aria-label={anchorEvent ? `Hours after ${anchorEvent}` : 'Elapsed hours'}
              />
              <span className="font-mono text-xs text-muted-foreground">h</span>
              {anchorEvent && (
                <span className="text-xs text-muted-foreground">after {anchorEvent}</span>
              )}
              <span className="flex-1" />
              <Button
                size="xs"
                disabled={
                  atTimeLimit || !atHours || !(Math.abs(Number(atHours)) <= COMPARISON_HOUR_LIMIT)
                }
                onClick={() => add('at_t')}
              >
                Add
              </Button>
            </div>
            <Button
              variant="ghost"
              size="xs"
              className="mt-1.5 w-full"
              onClick={() => setMetricCode(null)}
            >
              Back to metrics
            </Button>
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}
