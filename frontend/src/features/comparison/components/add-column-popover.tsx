'use client';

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

interface AddColumnPopoverProps {
  metrics: readonly { code: string; name: string; unit: string | null }[];
  columns: readonly CompareColumn[];
  onAdd: (column: CompareColumn) => void;
}

/**
 * Metric, then aggregation — the two halves of a column, asked in that order.
 *
 * A flat list of every metric × every aggregation is sixty-odd rows, and a reader picking
 * "titer, at the end" has to scan the whole of it. Two steps is one screen each, and the
 * second step is what says `at t` needs an hour.
 */
export function AddColumnPopover({ metrics, columns, onAdd }: AddColumnPopoverProps) {
  const [open, setOpen] = useState(false);
  const [metricCode, setMetricCode] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [atHours, setAtHours] = useState('0');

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
    // Already on the table: adding it again would be two identical columns with the same
    // header, and no reader would be able to tell which one they sorted.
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
          // Dashed, per the design's rule that a dashed border means "add".
          className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-sm border border-dashed border-border bg-transparent px-[7px] text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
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
                  No metric in this cohort matches “{query}”.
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
                  size="sm"
                  className="h-[26px] px-2 text-xs capitalize"
                  onClick={() => add(aggregation)}
                >
                  {AGGREGATION_LABEL[aggregation]}
                </Button>
              ))}
            </div>
            <div className="mt-2.5 flex items-center gap-1.5 border-t pt-2.5">
              <span className="text-xs text-muted-foreground">At t</span>
              <Input
                type="number"
                value={atHours}
                onChange={(event) => setAtHours(event.target.value)}
                className="h-[26px] w-20 font-mono text-xs tabular-nums"
                aria-label="Elapsed hours"
              />
              <span className="font-mono text-xs text-muted-foreground">h</span>
              <span className="flex-1" />
              <Button size="sm" className="h-[26px] px-2 text-xs" onClick={() => add('at_t')}>
                Add
              </Button>
            </div>
            <Button
              variant="ghost"
              size="sm"
              className="mt-1.5 h-[26px] w-full text-xs"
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
