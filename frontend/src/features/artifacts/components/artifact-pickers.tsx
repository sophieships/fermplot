'use client';

import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { MetricPicker } from '@/components/metric-picker';
import { Input } from '@/components/ui/input';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { useWorkspaceExperiments } from '@/features/runs/hooks/use-workspace-experiments';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { acquisitionDetailLabel } from '@/lib/series-identity';
import { useCurrentUser } from '@/providers/auth-provider';
import { type CitableEvidence, idList, joinIds } from '../lib/artifact-drafts';

interface NamedOption {
  id: string;
  name: string;
}

const RUN_SEARCH_LIMIT = 20;
const RESPONSE_PAGE_LIMIT = 200;
const ACQUISITION_PAGE_LIMIT = 200;
const CITABLE_PAGE_LIMIT = 100;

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

function useChosenRuns(ids: string[]) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['artifact-form-runs', scopeKey, ids],
    queryFn: ({ signal }) => runsAPI.list({ ids, limit: ids.length }, { signal }),
    enabled: ids.length > 0,
    placeholderData: keepPreviousData,
  });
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
  const chosen = useChosenRuns(ids);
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

function useMetricLabel(ids: readonly string[]) {
  const chosen = useSelectedMetrics(ids);
  return (id: string) =>
    chosen.data.find((metric) => metric.id === id)?.display_name ??
    (chosen.loading ? 'Loading metric…' : `Unavailable metric · ${id}`);
}

export function MetricChecklist({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const selected = idList(value);
  const label = useMetricLabel(selected);
  const toggle = (id: string) =>
    onChange(
      joinIds(selected.includes(id) ? selected.filter((entry) => entry !== id) : [...selected, id])
    );
  return (
    <fieldset className="min-w-0">
      <legend className="mb-1 text-sm font-medium">Metrics</legend>
      <MetricPicker
        ariaLabel="Find metrics"
        label={undefined}
        placeholder="Add metrics"
        multiple
        selectedIds={selected}
        onSelect={(metric) => toggle(metric.id)}
      />
      <div className="mt-2 max-h-40 space-y-1 overflow-y-auto">
        {selected.map((id) => (
          <label key={id} className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked onChange={() => toggle(id)} />
            <span className="truncate">{label(id)}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function MetricSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const label = useMetricLabel(value ? [value] : []);
  return (
    <MetricPicker
      label={value ? label(value) : undefined}
      placeholder="Select metric"
      selectedIds={value ? [value] : []}
      onSelect={(metric) => onChange(metric.id)}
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

/** The selected runs' recorded time-series acquisitions. A chosen acquisition whose run is
 *  no longer selected is dropped once every run's list has loaded, so it cannot stay in
 *  the definition unseen. */
export function AcquisitionChecklist({
  runIds,
  value,
  onChange,
}: {
  runIds: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const runs = idList(runIds);
  const names = new Map((useChosenRuns(runs).data?.runs ?? []).map((run) => [run.id, run.name]));
  const pages = useQueries({
    queries: runs.map((runId) => ({
      queryKey: ['artifact-form-acquisitions', scopeKey, runId],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        runsAPI.acquisitions(
          runId,
          { source_kind: 'timeseries', limit: ACQUISITION_PAGE_LIMIT },
          { signal }
        ),
    })),
  });
  const options = runs.flatMap((runId, index) =>
    (pages[index]?.data?.acquisitions ?? []).map((acquisition, position) => ({
      id: acquisition.id,
      name: `${names.get(runId) ?? 'Run'} · ${
        acquisitionDetailLabel(acquisition) ?? `Acquisition ${position + 1}`
      }`,
    }))
  );
  const loaded = pages.every((page) => page.isSuccess);
  const known = options.map((option) => option.id).join(',');

  useEffect(() => {
    if (!loaded) return;
    const available = new Set(known.split(','));
    const selected = idList(value);
    const kept = selected.filter((id) => available.has(id));
    if (kept.length !== selected.length) onChange(joinIds(kept));
  }, [known, loaded, onChange, value]);

  return (
    <Checklist
      legend="Acquisitions"
      hint="Leave empty to keep every acquisition."
      options={options}
      value={value}
      onChange={onChange}
    />
  );
}

/** The workspace's active artifacts that have evidence to cite, by title. */
export function useCitableArtifacts(enabled: boolean): CitableEvidence[] {
  const { scopeKey } = useCurrentUser();
  const artifacts = useQuery({
    queryKey: ['artifact-form-citables', scopeKey],
    queryFn: ({ signal }) =>
      artifactsAPI.list({ state: 'active', limit: CITABLE_PAGE_LIMIT }, { signal }),
    enabled,
  });
  return (artifacts.data?.items ?? []).flatMap((artifact) =>
    artifact.head_materialization_id === null
      ? []
      : [{ materializationId: artifact.head_materialization_id, title: artifact.title }]
  );
}
