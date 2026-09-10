'use client';

import { humanizeCode } from '@/lib/status';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { StatusBadge } from '@/components/ui/badge';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { useUnassignedRuns } from '../hooks/use-binding-reads';
import { useDesignUnits } from '../hooks/use-design-pages';
import { runBindingLabel } from '../lib/binding-drafts';
import { DESIGN_PAGE_SIZE, plannedUnitLabel } from '../lib/design-utils';
import { isExperimentAccessError } from '../lib/experiment-utils';
import { DesignLoadError, DesignPageNav, DesignUnavailable } from './design-controls';

export function BindingRunSelection({
  selectedIds,
  disabled,
  onSelect,
  onDenied,
}: {
  selectedIds: readonly string[];
  disabled: boolean;
  onSelect: (run: RunSummary) => void;
  onDenied: () => void;
}) {
  const [search, setSearch] = useState(''),
    [submitted, setSubmitted] = useState(''),
    [offset, setOffset] = useState(0);
  const query = useUnassignedRuns(submitted, offset, true);
  const denied = isExperimentAccessError(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  useEffect(() => {
    if (query.data && offset >= query.data.total && offset)
      setOffset(Math.max(0, Math.ceil(query.data.total / DESIGN_PAGE_SIZE) - 1) * DESIGN_PAGE_SIZE);
  }, [query.data, offset]);
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label="Choose unassigned runs" className="space-y-3">
      <h3 className="text-sm font-medium">Choose runs</h3>
      <p className="text-muted-foreground text-xs">
        Only runs without an experiment are listed. Running runs can be assigned.
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <Label htmlFor="binding-run-search">Search unassigned runs</Label>
          <Input
            id="binding-run-search"
            value={search}
            disabled={disabled}
            maxLength={255}
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                setSubmitted(search);
                setOffset(0);
              }
            }}
          />
        </div>
        <Button
          type="button"
          variant="outline"
          disabled={disabled}
          onClick={() => {
            setSubmitted(search);
            setOffset(0);
          }}
        >
          Search runs
        </Button>
      </div>
      {Boolean(query.error) && <DesignLoadError retry={() => void query.refetch()} />}
      {query.isPending && !query.error && (
        <p role="status" className="text-muted-foreground text-sm">
          Loading unassigned runs…
        </p>
      )}
      {query.data && (
        <>
          <p className="text-muted-foreground text-xs">
            {query.data.total} matching unassigned runs
          </p>
          {query.data.runs.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.runs.map((run) => {
                const selected = selectedIds.includes(run.id),
                  unavailable = run.experiment_id !== null || run.status === 'archived';
                return (
                  <li
                    key={run.id}
                    className="flex flex-wrap items-center justify-between gap-2 p-3"
                  >
                    <div className="min-w-0">
                      <p className="break-words text-sm font-medium">{runBindingLabel(run)}</p>
                      <StatusBadge status={run.status} className="mt-1 text-xs" />
                      {unavailable && (
                        <p className="text-muted-foreground text-xs">
                          No longer available for assignment.
                        </p>
                      )}
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={disabled || selected || unavailable}
                      aria-label={`${selected ? 'Selected' : 'Select'} ${runBindingLabel(run)}`}
                      onClick={() => onSelect(run)}
                    >
                      {selected ? 'Selected' : 'Select'}
                    </Button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="text-muted-foreground rounded-md border p-4 text-sm">
              {submitted ? 'No matching unassigned runs.' : 'No unassigned runs are available.'}
            </p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.total}
            disabled={disabled}
            label="Unassigned run pages"
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
export function BindingUnitSelection({
  experimentId,
  selected,
  usedIds,
  disabled,
  onSelect,
  onDenied,
  allowOccupiedBy = [],
}: {
  experimentId: string;
  selected: PlannedUnit | null;
  usedIds: readonly string[];
  disabled: boolean;
  onSelect: (unit: PlannedUnit) => void;
  onDenied: () => void;
  allowOccupiedBy?: readonly string[];
}) {
  const [offset, setOffset] = useState(0);
  const query = useDesignUnits(experimentId, offset, false, true);
  const denied = isExperimentAccessError(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label="Choose existing planned unit" className="space-y-3">
      {selected && (
        <p className="text-sm">
          Selected unit: <strong>{plannedUnitLabel(selected)}</strong>
        </p>
      )}
      {Boolean(query.error) && <DesignLoadError retry={() => void query.refetch()} />}
      {query.isPending && !query.error && (
        <p role="status" className="text-muted-foreground text-sm">
          Loading planned units…
        </p>
      )}
      {query.data && (
        <>
          {query.data.data.units.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.data.units.map((unit) => {
                const unavailable = Boolean(
                    (unit.current_run_id && !allowOccupiedBy.includes(unit.current_run_id)) ||
                      unit.retired_at ||
                      usedIds.includes(unit.id)
                  ),
                  chosen = selected?.id === unit.id;
                return (
                  <li
                    key={unit.id}
                    className="flex flex-wrap items-center justify-between gap-2 p-3"
                  >
                    <div className="min-w-0">
                      <p className="break-words text-sm font-medium">{plannedUnitLabel(unit)}</p>
                      <p className="text-muted-foreground text-xs">
                        Order {unit.position} · {humanizeCode(unit.sample_role)}
                        {unit.current_run_id
                          ? allowOccupiedBy.includes(unit.current_run_id)
                            ? ' · Occupied by a selected move'
                            : ' · Already assigned'
                          : usedIds.includes(unit.id)
                            ? ' · Selected for another run'
                            : ''}
                      </p>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={disabled || unavailable || chosen}
                      aria-label={`${chosen ? 'Selected unit' : 'Choose unit'} ${plannedUnitLabel(unit)}`}
                      onClick={() => onSelect(unit)}
                    >
                      {chosen ? 'Selected' : 'Choose unit'}
                    </Button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="text-muted-foreground text-sm">No active planned units.</p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.data.total}
            disabled={disabled}
            label="Binding unit pages"
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
