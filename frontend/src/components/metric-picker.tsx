'use client';

import { IconChevronDown } from '@tabler/icons-react';
import { useState } from 'react';
import { useDebounce } from 'use-debounce';
import { LoadError } from '@/components/load-error';
import { type PickerItem, PickerList } from '@/components/picker-list';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  METRIC_PAGE_SIZE,
  type MetricSearchFilter,
  useMetricPage,
} from '@/hooks/use-metric-search';
import type { MetricListItem } from '@/lib/api/endpoints/metrics';
import { cn } from '@/lib/utils';

interface MetricSearchListProps {
  /** Item ids must be the metric ids. */
  toItems: (metrics: readonly MetricListItem[]) => PickerItem[];
  onSelect: (metric: MetricListItem) => void;
  multiple?: boolean;
  placeholder?: string;
  filter?: MetricSearchFilter;
}

export function MetricSearchList({
  toItems,
  onSelect,
  multiple = false,
  placeholder = 'Search by name or alternative name',
  filter,
}: MetricSearchListProps) {
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search, 250);
  const [offset, setOffset] = useState(0);
  const page = useMetricPage(debouncedSearch, offset, true, filter);
  const paging = page.isFetching || search !== debouncedSearch;
  const role = filter?.analysis_role;
  const metrics = (page.data?.metrics ?? []).filter(
    (metric) => role === undefined || metric.analysis_role === role
  );
  const total = page.data?.total ?? 0;

  return (
    <PickerList
      searchLabel="Search metrics"
      placeholder={placeholder}
      multiple={multiple}
      search={{
        value: search,
        onChange: (value) => {
          setSearch(value);
          setOffset(0);
        },
      }}
      emptyLabel={
        page.error
          ? 'Metrics unavailable.'
          : page.isPending
            ? 'Loading metrics…'
            : debouncedSearch.trim()
              ? 'No metric matches.'
              : 'No metrics in the catalog.'
      }
      items={toItems(metrics)}
      onSelect={(metricId) => {
        const metric = metrics.find((row) => row.id === metricId);
        if (metric) onSelect(metric);
      }}
      footer={
        page.error ? (
          <div className="border-t px-3 py-2">
            <LoadError error={page.error} onRetry={() => void page.refetch()} />
          </div>
        ) : offset > 0 || total > METRIC_PAGE_SIZE ? (
          <nav
            aria-label="Metric pages"
            className="flex items-center justify-between gap-2 border-t px-3 py-2"
          >
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={paging || offset === 0}
              onClick={() => setOffset(Math.max(0, offset - METRIC_PAGE_SIZE))}
            >
              Previous
            </Button>
            <span className="text-muted-foreground text-xs">
              {Math.min(offset + 1, total)}–{Math.min(offset + METRIC_PAGE_SIZE, total)} of {total}
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={paging || offset + METRIC_PAGE_SIZE >= total}
              onClick={() => setOffset(offset + METRIC_PAGE_SIZE)}
            >
              Next
            </Button>
          </nav>
        ) : null
      }
    />
  );
}

interface MetricPickerProps {
  id?: string;
  label: string | undefined;
  placeholder: string;
  ariaLabel?: string;
  disabled?: boolean;
  selectedIds?: readonly string[];
  multiple?: boolean;
  className?: string;
  filter?: MetricSearchFilter;
  onSelect: (metric: MetricListItem) => void;
}

export function MetricPicker({
  id,
  label,
  placeholder,
  ariaLabel,
  disabled = false,
  selectedIds = [],
  multiple = false,
  className,
  filter,
  onSelect,
}: MetricPickerProps) {
  const [open, setOpen] = useState(false);

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          id={id}
          type="button"
          aria-label={ariaLabel}
          aria-haspopup="listbox"
          disabled={disabled}
          className={cn(
            'border-input focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 dark:hover:bg-input/50 flex h-9 w-full min-w-0 items-center justify-between gap-2 rounded-md border bg-transparent px-3 py-2 text-left text-sm shadow-xs transition-[color,box-shadow] outline-none focus-visible:ring-[3px] disabled:cursor-not-allowed disabled:opacity-50',
            className
          )}
        >
          <span className={cn('truncate', !label && 'text-muted-foreground')}>
            {label ?? placeholder}
          </span>
          <IconChevronDown aria-hidden="true" className="text-muted-foreground size-4 shrink-0" />
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-(--radix-popover-trigger-width) min-w-72 p-0" align="start">
        {open && !disabled && (
          <MetricSearchList
            key={
              filter &&
              `${filter.quantity_kind}:${filter.species ?? ''}:${filter.analysis_role ?? ''}`
            }
            filter={filter}
            multiple={multiple}
            toItems={(metrics) =>
              metrics.map((metric) => ({
                id: metric.id,
                label: metric.display_name,
                note: metric.code,
                selected: selectedIds.includes(metric.id),
              }))
            }
            onSelect={(metric) => {
              onSelect(metric);
              if (!multiple) setOpen(false);
            }}
          />
        )}
      </PopoverContent>
    </Popover>
  );
}
