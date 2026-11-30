'use client';

import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import { useDesignUnits } from '../hooks/use-design-pages';
import { hasKnownSampleRole, plannedUnitLabel } from '../lib/design-utils';
import { DesignPageNav, DesignUnavailable } from './design-controls';

export function StudyUnitSelection({
  experimentId,
  selectedIds,
  limit,
  disabled,
  includeRetired = false,
  onChange,
  onDenied,
}: {
  experimentId: string;
  selectedIds: readonly string[];
  limit: number;
  disabled: boolean;
  includeRetired?: boolean;
  onChange: (ids: string[]) => void;
  onDenied: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const query = useDesignUnits(experimentId, offset, includeRetired, true);
  const denied = isAccessRefusal(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label="Select planned units" className="space-y-3">
      <p className="text-muted-foreground text-xs">
        {selectedIds.length} selected across pages · maximum {limit}
      </p>
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load units.{' '}
          <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>
            Retry unit choices
          </Button>
        </div>
      ) : !query.data ? (
        <p role="status" className="text-sm">
          Loading planned units…
        </p>
      ) : (
        <>
          {query.data.data.units.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.data.units.map((unit) => (
                <li key={unit.id}>
                  <label className="flex items-start gap-2 p-3 text-sm">
                    <input
                      type="checkbox"
                      className="mt-1 accent-primary"
                      checked={selectedIds.includes(unit.id)}
                      disabled={
                        disabled || (!selectedIds.includes(unit.id) && selectedIds.length >= limit)
                      }
                      onChange={(event) =>
                        onChange(
                          event.target.checked
                            ? [...selectedIds, unit.id]
                            : selectedIds.filter((id) => id !== unit.id)
                        )
                      }
                    />
                    <span className="min-w-0">
                      <span className="block break-words font-medium">
                        {plannedUnitLabel(unit)}
                      </span>
                      <span className="text-muted-foreground text-xs">
                        Order {unit.position} ·{' '}
                        {hasKnownSampleRole(unit) ? humanizeCode(unit.sample_role) : 'Unknown role'}
                        {unit.current_run_id ? ' · Has execution' : ''}
                        {unit.retired_at ? ' · Retired' : ''}
                      </span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground text-sm">No planned units on this page.</p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.data.total}
            disabled={disabled}
            label="Experiment unit selection pages"
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
