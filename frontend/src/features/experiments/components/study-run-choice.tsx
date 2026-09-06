'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { StatusBadge } from '@/components/ui/badge';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { RunStatus } from '@/features/runs/types';
import { useCurrentUser } from '@/providers/auth-provider';
import { isExperimentAccessError } from '../lib/experiment-utils';
import { runBindingLabel } from '../lib/binding-drafts';
import { DesignPageNav, DesignUnavailable } from './design-controls';

export function StudyRunChoice({
  purpose,
  selectedIds,
  excludeHomeId,
  disabled,
  onSelect,
  onDenied,
}: {
  purpose: 'reference' | 'move';
  selectedIds: readonly string[];
  excludeHomeId?: string;
  disabled: boolean;
  onSelect: (run: RunSummary) => void;
  onDenied: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState(''),
    [submitted, setSubmitted] = useState(''),
    [offset, setOffset] = useState(0);
  const params = {
    search: submitted.trim() || undefined,
    offset,
    limit: 20,
    sort: 'name' as const,
    order: 'asc' as const,
    status: Object.values(RunStatus).filter(
      (status) =>
        purpose === 'reference' || ![RunStatus.RUNNING, RunStatus.ARCHIVED].includes(status)
    ),
  };
  const query = useQuery({
    queryKey: ['study-run-choices', scopeKey, purpose, params],
    queryFn: ({ signal }) => runsAPI.list(params, { signal }),
    retry: false,
  });
  const denied = isExperimentAccessError(query.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  if (denied) return <DesignUnavailable />;
  return (
    <section aria-label={`Choose ${purpose} runs`} className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <Label htmlFor={`study-${purpose}-search`}>Search runs</Label>
          <Input
            id={`study-${purpose}-search`}
            type="search"
            value={search}
            maxLength={255}
            disabled={disabled}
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
      {query.error ? (
        <div role="alert" className="text-sm">
          Could not load runs.{' '}
          <Button type="button" variant="outline" size="sm" onClick={() => void query.refetch()}>
            Retry run choices
          </Button>
        </div>
      ) : query.isPending ? (
        <p role="status" className="text-muted-foreground text-sm">
          Loading runs…
        </p>
      ) : (
        <>
          <p className="text-muted-foreground text-xs">
            {query.data.total} matching runs
            {purpose === 'move'
              ? ' · Running and archived runs are excluded.'
              : ' · A reference does not change the run’s home or conditions.'}
          </p>
          {query.data.runs.length ? (
            <ul className="divide-y rounded-md border">
              {query.data.runs.map((run) => {
                const chosen = selectedIds.includes(run.id),
                  home = Boolean(excludeHomeId && run.experiment_id === excludeHomeId);
                return (
                  <li
                    key={run.id}
                    className="flex flex-wrap items-center justify-between gap-2 p-3"
                  >
                    <div className="min-w-0">
                      <p className="break-words text-sm font-medium">{runBindingLabel(run)}</p>
                      <StatusBadge status={run.status} className="mt-1 text-xs" />
                      {home && (
                        <p className="text-muted-foreground text-xs">
                          Already a home run in this study.
                        </p>
                      )}
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={disabled || chosen || home}
                      aria-label={`${chosen ? 'Selected' : 'Select'} ${runBindingLabel(run)}`}
                      onClick={() => onSelect(run)}
                    >
                      {chosen ? 'Selected' : 'Select'}
                    </Button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="text-muted-foreground text-sm">No matching runs.</p>
          )}
          <DesignPageNav
            offset={offset}
            total={query.data.total}
            disabled={disabled}
            label={`${purpose} run pages`}
            onChange={setOffset}
          />
        </>
      )}
    </section>
  );
}
