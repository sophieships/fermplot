'use client';

import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import { IconSearch } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { useDebounce } from 'use-debounce';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  DesignPageNav,
  DesignUnavailable,
} from '@/features/experiments/components/design-controls';
import { ExperimentStatusBadge } from '@/features/experiments/components/experiment-status-badge';
import { useDesignUnits } from '@/features/experiments/hooks/use-design-pages';
import { useExperimentList } from '@/features/experiments/hooks/use-experiment-list';
import {
  DESIGN_PAGE_SIZE,
  plannedUnitLabel,
} from '@/features/experiments/lib/design-utils';
import {
  experimentDisplayName,
} from '@/features/experiments/lib/experiment-utils';
import { experimentAcceptsUploads, unitEligibility } from '../lib/upload-destination';

export interface DestinationSelection {
  experimentId: string | null;
  unitId: string | null;
}

const LIST_CLASS = 'max-h-72 divide-y overflow-y-auto rounded-md border';
const ROW_CLASS =
  'flex items-start gap-2 p-3 text-sm has-[input:disabled]:text-muted-foreground has-[input:checked]:bg-accent/55';

function ExperimentChoices({
  selectedId,
  disabled,
  onSelect,
  onDenied,
}: {
  selectedId: string | null;
  disabled: boolean;
  onSelect: (experimentId: string) => void;
  onDenied: () => void;
}) {
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search.trim(), 300);
  const [offset, setOffset] = useState(0);
  const query = useExperimentList({
    limit: DESIGN_PAGE_SIZE,
    offset,
    ...(debouncedSearch ? { search: debouncedSearch } : {}),
  });
  const denied = isAccessRefusal(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  if (denied) return <DesignUnavailable />;
  const page = query.data;
  const onPage = page?.experiments.some((row) => row.id === selectedId) ?? false;
  return (
    <div className="space-y-2">
      <div className="relative">
        <IconSearch
          aria-hidden="true"
          className="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label="Search studies"
          placeholder="Search studies by name or description"
          value={search}
          disabled={disabled}
          onChange={(event) => {
            setSearch(event.target.value);
            setOffset(0);
          }}
          className="h-8 pl-9"
        />
      </div>
      {selectedId && page && !onPage ? (
        <p className="text-muted-foreground text-xs">The chosen study is on another page.</p>
      ) : null}
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load studies.{' '}
          <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      ) : !page ? (
        <p role="status" className="text-sm">
          Loading studies…
        </p>
      ) : page.experiments.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          {debouncedSearch ? 'No studies match this search.' : 'This workspace has no studies.'}
        </p>
      ) : (
        <ul className={LIST_CLASS} aria-label="Studies">
          {page.experiments.map((experiment) => {
            const open = experimentAcceptsUploads(experiment.status);
            return (
              <li key={experiment.id}>
                <label className={ROW_CLASS}>
                  <input
                    type="radio"
                    name="upload-destination-experiment"
                    className="mt-1 accent-primary"
                    value={experiment.id}
                    checked={experiment.id === selectedId}
                    disabled={disabled || !open}
                    onChange={() => onSelect(experiment.id)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="break-words font-medium">
                        {experimentDisplayName(experiment)}
                      </span>
                      <ExperimentStatusBadge status={experiment.status} className="h-5 px-2 py-0" />
                    </span>
                    <span className="text-muted-foreground block text-xs">
                      <span className="font-mono tabular-nums">{experiment.bound_unit_count}</span>{' '}
                      of{' '}
                      <span className="font-mono tabular-nums">
                        {experiment.planned_unit_count}
                      </span>{' '}
                      planned units have an execution
                      {open ? '' : ' · does not take uploads in this state'}
                    </span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {page ? (
        <DesignPageNav
          offset={offset}
          total={page.total}
          disabled={disabled}
          label="Study choice pages"
          onChange={setOffset}
        />
      ) : null}
    </div>
  );
}

function UnitChoices({
  experimentId,
  selectedId,
  disabled,
  onSelect,
  onDenied,
}: {
  experimentId: string;
  selectedId: string | null;
  disabled: boolean;
  onSelect: (unitId: string) => void;
  onDenied: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const query = useDesignUnits(experimentId, offset, false, true);
  const denied = isAccessRefusal(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  if (denied) return <DesignUnavailable />;
  const page = query.data?.data;
  const onPage = page?.units.some((row) => row.id === selectedId) ?? false;
  return (
    <div className="space-y-2">
      {selectedId && page && !onPage ? (
        <p className="text-muted-foreground text-xs">The chosen unit is on another page.</p>
      ) : null}
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load planned units.{' '}
          <Button type="button" size="sm" variant="outline" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      ) : !page ? (
        <p role="status" className="text-sm">
          Loading planned units…
        </p>
      ) : page.units.length === 0 ? (
        <p className="text-muted-foreground text-sm">This study has no active planned units.</p>
      ) : (
        <ul className={LIST_CLASS} aria-label="Planned units">
          {page.units.map((unit) => {
            const eligibility = unitEligibility(unit);
            return (
              <li key={unit.id}>
                <label className={ROW_CLASS}>
                  <input
                    type="radio"
                    name="upload-destination-unit"
                    className="mt-1 accent-primary"
                    value={unit.id}
                    checked={unit.id === selectedId}
                    disabled={disabled || eligibility !== 'eligible'}
                    onChange={() => onSelect(unit.id)}
                  />
                  <span className="min-w-0">
                    <span className="block break-words font-medium">{plannedUnitLabel(unit)}</span>
                    <span className="text-muted-foreground text-xs">
                      Order {unit.position} · {humanizeCode(unit.sample_role)}
                      {unit.placement ? ` · ${unit.placement}` : ''}
                      {eligibility === 'has_execution' ? ' · Has execution' : ''}
                    </span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {page ? (
        <DesignPageNav
          offset={offset}
          total={page.total}
          disabled={disabled}
          label="Planned unit choice pages"
          onChange={setOffset}
        />
      ) : null}
    </div>
  );
}

export function UploadDestinationPicker({
  selection,
  disabled,
  onChange,
  onDenied,
}: {
  selection: DestinationSelection;
  disabled: boolean;
  onChange: (selection: DestinationSelection) => void;
  onDenied: () => void;
}) {
  return (
    <div className="space-y-4">
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Study</legend>
        <ExperimentChoices
          selectedId={selection.experimentId}
          disabled={disabled}
          onSelect={(experimentId) =>
            onChange(
              experimentId === selection.experimentId ? selection : { experimentId, unitId: null }
            )
          }
          onDenied={onDenied}
        />
      </fieldset>
      {selection.experimentId ? (
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">Planned unit</legend>
          <p className="text-muted-foreground text-xs">
            Only an active unit without an execution can take an upload.
          </p>
          <UnitChoices
            key={selection.experimentId}
            experimentId={selection.experimentId}
            selectedId={selection.unitId}
            disabled={disabled}
            onSelect={(unitId) => onChange({ ...selection, unitId })}
            onDenied={onDenied}
          />
        </fieldset>
      ) : null}
    </div>
  );
}
