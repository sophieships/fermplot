import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { OptionSelect } from '@/components/option-select';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { type PcaRequest, type PcaResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { MAX_TREATMENT_RUNS } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { AddRunsSheet } from './add-runs-sheet';
import { PcaResults } from './pca-results';

type Scaling = NonNullable<PcaRequest['scaling']>;
type Missing = NonNullable<PcaRequest['missing']>;

function Gaps({ data }: { data: PcaResponse }) {
  const policy = data.request.missing;
  const dropped = new Set(
    data.gaps.map((gap) =>
      policy === 'drop_runs'
        ? data.runs[gap.run_id]
        : (data.options[gap.variable]?.label ?? gap.variable)
    )
  );
  return (
    <section className="rounded-md border p-3 text-sm" aria-label="Missing values">
      <h3 className="font-medium">
        {policy === 'review'
          ? 'Missing values'
          : `Dropped ${policy === 'drop_runs' ? 'runs' : 'variables'} · ${[...dropped].join(', ')}`}
      </h3>
      <ul className="max-h-40 overflow-auto">
        {data.gaps.map((gap) => (
          <li key={gap.run_id + gap.variable}>
            {data.runs[gap.run_id]} · {data.options[gap.variable]?.label ?? gap.variable} —{' '}
            {gap.reason}
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function ComparePca({
  initialRuns,
  onClose,
}: {
  initialRuns: string[];
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [open, setOpen] = useState(false);
  const [ids, setIds] = useState(initialRuns);
  const [variables, setVariables] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const [scaling, setScaling] = useState<Scaling>('unit_variance');
  const [missing, setMissing] = useState<Missing>('review');
  const [submitted, setSubmitted] = useState<PcaRequest>();
  const catalog = useQuery({
    queryKey: ['pca-variables', scopeKey, ids],
    queryFn: ({ signal }) => runsAPI.pca({ run_ids: ids }, { signal }),
    enabled: ids.length > 0,
    gcTime: 0,
    retry: false,
  });
  const query = useQuery({
    queryKey: ['comparison-pca', scopeKey, catalog.data?.fingerprint, submitted],
    queryFn: ({ signal }) => runsAPI.pca(submitted!, { signal }),
    enabled: !!submitted && !!catalog.data,
    gcTime: 0,
    retry: false,
  });
  const data = query.data ?? catalog.data;
  const cohort = ids.map((id, slot) => ({
    id,
    slot,
    name: data?.runs[id] ?? id,
    dash: 0,
    condition: null,
  }));
  const current =
    submitted &&
    submitted.variables === variables &&
    submitted.missing === missing &&
    submitted.scaling === scaling;
  const shown = current && !query.error && !catalog.error ? query.data : undefined;
  const options = Object.entries(data?.options ?? {}).filter(
    ([, option]) =>
      option.numeric !== false && option.label.toLowerCase().includes(search.trim().toLowerCase())
  );
  return (
    <div className="min-w-0 space-y-4 px-4 py-5 lg:px-6 2xl:px-8">
      <PageHeader
        title="Compare · Principal component analysis"
        actions={
          <Button variant="secondary" onClick={onClose}>
            Back to time series
          </Button>
        }
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" onClick={() => setOpen(true)}>
          Choose runs
        </Button>
        <span className="text-sm">
          {countLabel(ids.length, 'run')} of {MAX_TREATMENT_RUNS}
        </span>
        {data && (
          <div className="text-sm text-muted-foreground">
            {ids.map((id) => data.runs[id]).join(' · ')}
          </div>
        )}
      </div>
      {open && (
        <AddRunsSheet
          open
          onOpenChange={setOpen}
          cohort={cohort}
          cap={MAX_TREATMENT_RUNS}
          onApply={(next) => {
            setIds([...next]);
            setSubmitted(undefined);
            setMissing('review');
          }}
        />
      )}
      {catalog.error && <LoadError error={catalog.error} onRetry={() => void catalog.refetch()} />}
      {current && query.error && (
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      )}
      {(catalog.isFetching || query.isFetching) && <output>Reading run values…</output>}
      {ids.length < 3 && <output>Choose at least three runs for PCA.</output>}
      {data && ids.length >= 3 && (
        <>
          <section className="space-y-3 rounded-lg border bg-card p-4">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="text-sm font-medium">Variables ({variables.length} of 32)</h2>
              <Input
                className="max-w-xs"
                type="search"
                aria-label="Find variables"
                placeholder="Find variables"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              <Button size="sm" variant="ghost" onClick={() => setVariables([])}>
                Clear selection
              </Button>
            </div>
            <div className="grid max-h-52 grid-cols-1 gap-2 overflow-auto p-1 sm:grid-cols-2 xl:grid-cols-3">
              {[
                ...variables
                  .filter((key) => !data.options[key])
                  .map((key) => [key, { label: key }] as const),
                ...options,
              ].map(([key, option]) => {
                const checked = variables.includes(key);
                return (
                  <label key={key} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      checked={checked}
                      disabled={!checked && variables.length >= 32}
                      onCheckedChange={() =>
                        setVariables(
                          checked ? variables.filter((v) => v !== key) : [...variables, key]
                        )
                      }
                    />
                    {option.label}
                  </label>
                );
              })}
              {!options.length && (
                <output>
                  {search
                    ? 'No matching variables. Clear the search.'
                    : 'No numeric variables. Choose runs with results, conditions or time series.'}
                </output>
              )}
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <div className="space-y-1 text-xs">
                Scaling
                <OptionSelect<Scaling>
                  aria-label="Scaling"
                  value={scaling}
                  onChange={setScaling}
                  options={[
                    { value: 'unit_variance', label: 'Unit variance' },
                    { value: 'center', label: 'Center only' },
                  ]}
                />
              </div>
              <div className="space-y-1 text-xs">
                Missing values
                <OptionSelect<Missing>
                  aria-label="Missing values"
                  value={missing}
                  onChange={setMissing}
                  options={[
                    { value: 'review', label: 'Review first' },
                    { value: 'drop_runs', label: 'Drop incomplete runs' },
                    { value: 'drop_variables', label: 'Drop incomplete variables' },
                  ]}
                />
              </div>
              <Button
                onClick={() => {
                  if (current) void query.refetch();
                  else setSubmitted({ run_ids: ids, variables, scaling, missing });
                }}
                disabled={query.isFetching}
              >
                Calculate PCA
              </Button>
            </div>
          </section>
          {shown && shown.gaps.length > 0 && <Gaps data={shown} />}
          {shown?.message && <output className="block text-sm">{shown.message}</output>}
          {shown?.fit && <PcaResults key={shown.fingerprint} data={shown} fit={shown.fit} />}
        </>
      )}
    </div>
  );
}
