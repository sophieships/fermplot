'use client';

import { IconPlus, IconSearch } from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { MAX_PLOTTED_METRICS } from '@/features/runs/lib/metric-presets';
import {
  filterMetrics,
  groupMetricsByCategory,
  type PlottableMetric,
} from '@/features/runs/lib/plottable-metrics';
import { formatUnitSymbol } from '@/lib/units';

interface MetricPickerProps {
  /** Every metric this run carries, in the order the run delivered them. */
  metrics: readonly PlottableMetric[];
  /** The codes currently plotted. */
  selected: readonly string[];
  onApply: (codes: string[]) => void;
  /** What the search box is searching. Defaults to "Search N metrics". */
  searchLabel?: string;
}

/**
 * The way a metric is added to the grid.
 *
 * A Popover with a draft selection rather than a menu of instant toggles: adding four
 * metrics one at a time would rebuild the grid four times, and a menu cannot hold a search
 * box — Radix menu content prevents Tab and feeds every character to its own typeahead.
 * Nothing changes until "Plot selected".
 */
export function MetricPicker({ metrics, selected, onApply, searchLabel }: MetricPickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [draft, setDraft] = useState<readonly string[]>(selected);

  const groups = useMemo(
    () => groupMetricsByCategory(filterMetrics(metrics, query)),
    [metrics, query]
  );
  const atCap = draft.length >= MAX_PLOTTED_METRICS;

  function openWith(next: boolean) {
    // The draft starts from what is on screen every time it opens, so a cancelled edit
    // leaves nothing behind.
    if (next) {
      setDraft(selected);
      setQuery('');
    }
    setOpen(next);
  }

  function toggle(code: string, checked: boolean) {
    setDraft((current) =>
      checked ? [...current, code] : current.filter((entry) => entry !== code)
    );
  }

  return (
    <Popover open={open} onOpenChange={openWith}>
      <PopoverTrigger asChild>
        <button
          type="button"
          // Dashed, per the design's rule that a dashed border means "add": the button is
          // an invitation, not one more plotted metric.
          className="inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border border-dashed border-border bg-transparent px-2 text-xs font-medium text-primary transition-colors hover:border-primary hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          data-testid="add-metric-button"
        >
          <IconPlus className="size-3.5" aria-hidden="true" />
          Add metric
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-[344px] p-0" data-testid="metric-picker">
        <div className="border-b px-2.5 pb-2">
          <div className="relative">
            <IconSearch
              aria-hidden="true"
              className="pointer-events-none absolute top-2 left-2 size-4 text-muted-foreground"
            />
            <Input
              className="pl-7"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={searchLabel ?? `Search ${metrics.length} metrics`}
              aria-label="Search metrics"
            />
          </div>
        </div>
        <div className="max-h-[296px] overflow-y-auto py-1">
          {groups.length === 0 && (
            <p className="px-3 py-4 text-sm text-muted-foreground">
              No metric on this run matches “{query}”.
            </p>
          )}
          {groups.map((group) => (
            <div key={group.label}>
              <p className="flex items-baseline gap-1.5 px-3 pt-2 pb-0.5 text-xs font-medium text-muted-foreground">
                {group.label}
                <span className="font-mono font-normal tabular-nums">{group.metrics.length}</span>
              </p>
              {group.metrics.map((metric) => {
                const checked = draft.includes(metric.code);
                const unit = formatUnitSymbol(metric.unit);
                return (
                  // eslint-disable-next-line jsx-a11y/label-has-associated-control -- the
                  // control is the Checkbox rendered inside it.
                  <label
                    key={metric.code}
                    className="flex h-7 cursor-pointer items-center gap-2 px-3 text-sm transition-colors hover:bg-accent"
                  >
                    <Checkbox
                      checked={checked}
                      // The cap is a property of the grid, so it stops new selections
                      // rather than hiding metrics: an unchecked row past the cap says
                      // "not while twelve are plotted", which is the true reason.
                      disabled={!checked && atCap}
                      onCheckedChange={(next) => toggle(metric.code, next === true)}
                    />
                    <span className="truncate">{metric.name}</span>
                    <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">
                      {/* Empty, not a dash: pH and OD are dimensionless by nature, which
                          is not the same as a unit nobody recorded. The chip and the panel
                          title print nothing for them, and this row is read beside both. */}
                      {unit}
                    </span>
                  </label>
                );
              })}
            </div>
          ))}
        </div>
        <div className="flex items-center gap-2 border-t px-2.5 py-2">
          <p className="text-xs whitespace-nowrap text-muted-foreground">
            <span className="font-mono tabular-nums">{draft.length}</span> of{' '}
            <span className="font-mono tabular-nums">{metrics.length}</span> plotted · max{' '}
            <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span>
          </p>
          <span className="flex-1" />
          <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            size="sm"
            onClick={() => {
              onApply([...draft]);
              setOpen(false);
            }}
          >
            Plot selected
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
