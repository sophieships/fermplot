'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useResponseMetricPage, useSelectedResponseMetrics } from '../hooks/use-response-metrics';
import { designSelectClass } from '../lib/design-utils';

export function ResponseMetricPicker({
  id,
  value,
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const page = useResponseMetricPage(search, offset, !disabled);
  const selected = useSelectedResponseMetrics(value ? [value] : []);
  const data = !page.error && !page.isFetching ? page.data : undefined;
  const current = selected.data.find((row) => row.id === value);
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>Metric</Label>
      <Input
        aria-label="Search metrics"
        value={search}
        maxLength={200}
        disabled={disabled}
        onChange={(event) => {
          setSearch(event.target.value);
          setOffset(0);
        }}
      />
      <select
        id={id}
        className={designSelectClass}
        value={value}
        disabled={disabled || !data}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">
          {page.error ? 'Metrics unavailable' : !data ? 'Loading metrics…' : 'Choose a metric'}
        </option>
        {value && !data?.metrics.some((row) => row.id === value) && (
          <option value={value}>
            {current
              ? `${current.display_name} (${current.code})${current.is_active ? '' : ' · Inactive'}`
              : `${selected.loading ? 'Loading selected metric' : 'Selected metric unavailable'} · ${value}`}
          </option>
        )}
        {data?.metrics.map((row) => (
          <option key={row.id} value={row.id}>
            {row.display_name} ({row.code}){row.is_active ? '' : ' · Inactive'}
          </option>
        ))}
      </select>
      {(page.error || selected.error) && (
        <p role="alert" className="text-xs">
          Could not load metric labels.{' '}
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              void page.refetch();
              void selected.refetch();
            }}
          >
            Retry metrics
          </Button>
        </p>
      )}
      {(offset > 0 || (data?.total ?? 0) > 50) && (
        <nav aria-label="Metric pages" className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={disabled || !data || offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 50))}
          >
            Previous metrics
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={disabled || !data || offset + 50 >= data.total}
            onClick={() => setOffset(offset + 50)}
          >
            Next metrics
          </Button>
        </nav>
      )}
    </div>
  );
}
