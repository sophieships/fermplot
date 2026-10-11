'use client';

import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Input } from '@/components/ui/input';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { useMetricsCatalog } from '@/features/runs/hooks/use-metrics-catalog';
import { useWorkspaceExperiments } from '@/features/runs/hooks/use-workspace-experiments';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';
import { idList, joinIds } from '../lib/artifact-drafts';

interface NamedOption {
  id: string;
  name: string;
}

const RUN_SEARCH_LIMIT = 20;
const RESPONSE_PAGE_LIMIT = 200;

function Checklist({
  legend,
  hint,
  options,
  value,
  onChange,
  search,
  onSearch,
}: {
  legend: string;
  hint?: string;
  options: readonly NamedOption[];
  value: string;
  onChange: (value: string) => void;
  search?: string;
  onSearch?: (search: string) => void;
}) {
  const selected = idList(value);
  const toggle = (id: string) =>
    onChange(
      joinIds(selected.includes(id) ? selected.filter((entry) => entry !== id) : [...selected, id])
    );
  return (
    <fieldset className="min-w-0">
      <legend className="mb-1 text-sm font-medium">{legend}</legend>
      {onSearch ? (
        <Input
          aria-label={`Find ${legend.toLowerCase()}`}
          value={search}
          onChange={(event) => onSearch(event.target.value)}
        />
      ) : null}
      <div className="mt-2 max-h-40 space-y-1 overflow-y-auto">
        {options.map((option) => (
          <label key={option.id} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={selected.includes(option.id)}
              onChange={() => toggle(option.id)}
            />
            <span className="truncate">{option.name}</span>
          </label>
        ))}
      </div>
      {hint ? <p className="text-muted-foreground mt-1 text-xs">{hint}</p> : null}
    </fieldset>
  );
}

export function RunChecklist({
  legend,
  hint,
  value,
  onChange,
}: {
  legend: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState('');
  const ids = idList(value);
  const term = search.trim();
  const chosen = useQuery({
    queryKey: ['artifact-form-runs', scopeKey, ids],
    queryFn: ({ signal }) => runsAPI.list({ ids, limit: ids.length }, { signal }),
    enabled: ids.length > 0,
    placeholderData: keepPreviousData,
  });
  const found = useQuery({
    queryKey: ['artifact-form-run-search', scopeKey, term],
    queryFn: ({ signal }) =>
      runsAPI.list({ search: term || undefined, limit: RUN_SEARCH_LIMIT }, { signal }),
    placeholderData: keepPreviousData,
  });
  const options = new Map<string, string>();
  for (const run of [
    ...(ids.length > 0 ? (chosen.data?.runs ?? []) : []),
    ...(found.data?.runs ?? []),
  ])
    options.set(run.id, run.name);
  return (
    <Checklist
      legend={legend}
      hint={hint}
      options={[...options].map(([id, name]) => ({ id, name }))}
      value={value}
      onChange={onChange}
      search={search}
      onSearch={setSearch}
    />
  );
}

export function MetricChecklist({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const catalog = useMetricsCatalog();
  const [search, setSearch] = useState('');
  const selected = idList(value);
  const term = search.trim().toLowerCase();
  const options = (catalog.data ?? [])
    .filter(
      (metric) => selected.includes(metric.id) || metric.display_name.toLowerCase().includes(term)
    )
    .map((metric) => ({ id: metric.id, name: metric.display_name }));
  return (
    <Checklist
      legend="Metrics"
      options={options}
      value={value}
      onChange={onChange}
      search={search}
      onSearch={setSearch}
    />
  );
}

export function ExperimentSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { experiments } = useWorkspaceExperiments(true);
  return (
    <select
      className={designSelectClass}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">Select experiment</option>
      {experiments.map((experiment) => (
        <option key={experiment.id} value={experiment.id}>
          {experiment.name}
        </option>
      ))}
    </select>
  );
}

export function useExperimentResponses(experimentId: string): NamedOption[] {
  const { scopeKey } = useCurrentUser();
  const responses = useQuery({
    queryKey: ['artifact-form-responses', scopeKey, experimentId],
    queryFn: ({ signal }) =>
      experimentResponsesAPI.list(experimentId, { limit: RESPONSE_PAGE_LIMIT }, { signal }),
    enabled: experimentId !== '',
  });
  return (responses.data?.data.responses ?? []).map((response) => ({
    id: response.id,
    name: response.label,
  }));
}

export function ResponseChecklist({
  responses,
  hint,
  value,
  onChange,
}: {
  responses: readonly NamedOption[];
  hint?: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Checklist
      legend="Responses"
      hint={hint}
      options={responses}
      value={value}
      onChange={onChange}
    />
  );
}

export function ResponseSelect({
  responses,
  emptyLabel,
  value,
  onChange,
}: {
  responses: readonly NamedOption[];
  emptyLabel: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <select
      className={designSelectClass}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">{emptyLabel}</option>
      {responses.map((response) => (
        <option key={response.id} value={response.id}>
          {response.name}
        </option>
      ))}
    </select>
  );
}
