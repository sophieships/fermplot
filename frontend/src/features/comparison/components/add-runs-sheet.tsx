import { IconSearch } from '@tabler/icons-react';
import { useQueries } from '@tanstack/react-query';
import { useMemo, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useRunFacetOptions } from '@/features/comparison/hooks/use-run-facet-options';
import { RUN_LIBRARY_PAGE_SIZE, useRunLibrary } from '@/features/comparison/hooks/use-run-library';
import { useWorkspaceExperiments } from '@/hooks/use-workspace-experiments';
import { experimentTreatmentsQueryOptions } from '@/lib/api/endpoints/experiment-treatments';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { countLabel } from '@/lib/count-label';
import { formatCount } from '@/lib/format-number';
import { formatDuration } from '@/lib/run-utils';
import { RUN_STATUS_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import {
  type ComparisonGroup,
  MAX_TREATMENTS,
  RunStatusSchema,
  TREATMENT_COMPARISON_LIMIT_MESSAGE,
} from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { CohortTreatment } from '../lib/compare-treatments';
import type { CohortRun } from './cohort-strip';

/** A Radix Select item may not hold the empty string, so "no filter" is a word. */
const ANY = 'any';

const UNGROUPED = 'No experiment';

interface FilterState {
  status: RunListItem['status'] | typeof ANY;
  seedSource: string;
  program: string;
  site: string;
  experiment: string;
}

const NO_FILTERS: FilterState = {
  status: ANY,
  seedSource: ANY,
  program: ANY,
  site: ANY,
  experiment: ANY,
};

interface ExperimentGroup {
  key: string | null;
  label: string;
  runs: RunListItem[];
}

interface AddRunsSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  cohort: readonly CohortRun[];
  cap: number;
  group?: ComparisonGroup;
  experimentId?: string;
  treatments?: readonly CohortTreatment[];
  onApply: (runIds: readonly string[]) => void;
}

export function AddRunsSheet({
  open,
  onOpenChange,
  cohort,
  cap,
  group = 'run',
  experimentId,
  treatments = [],
  onApply,
}: AddRunsSheetProps) {
  const { scopeKey } = useCurrentUser();
  const cohortIds = useMemo(() => cohort.map((run) => run.id), [cohort]);
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS);
  const [draft, setDraft] = useState<readonly string[]>(cohortIds);
  const [pendingAdd, setPendingAdd] = useState<RunListItem | null>(null);
  const [leftOut, setLeftOut] = useState(0);
  const [refused, setRefused] = useState(false);
  const byTreatment = group === 'treatment';
  const resultsRef = useRef<HTMLDivElement>(null);

  const query = useMemo(
    () => ({
      ...(filters.status === ANY ? {} : { status: [filters.status] }),
      ...(filters.seedSource === ANY ? {} : { seed_source: filters.seedSource }),
      ...(filters.site === ANY ? {} : { site: filters.site }),
      ...(filters.program === ANY ? {} : { program: filters.program }),
      ...(filters.experiment === ANY ? {} : { experiment_id: filters.experiment }),
    }),
    [filters]
  );
  const library = useRunLibrary(query, { enabled: open });
  const facets = useRunFacetOptions({ enabled: open });
  const { experiments } = useWorkspaceExperiments(open);
  const experimentOptions = useMemo(
    () =>
      experiments
        .filter((experiment) => experiment.run_count > 0)
        .map((experiment) => ({ value: experiment.id, label: experiment.name }))
        .sort((left, right) => left.label.localeCompare(right.label)),
    [experiments]
  );

  const draftKey = open ? cohortIds.join(',') : null;
  const [previousDraftKey, setPreviousDraftKey] = useState(draftKey);
  if (previousDraftKey !== draftKey) {
    setPreviousDraftKey(draftKey);
    if (open) {
      setDraft(cohortIds);
      setPendingAdd(null);
      setLeftOut(0);
      setRefused(false);
    }
  }

  const atCap = draft.length >= cap;
  const added = draft.filter((runId) => !cohortIds.includes(runId)).length;
  const removed = cohortIds.filter((runId) => !draft.includes(runId)).length;
  const nameById = new Map<string, string>([
    ...cohort.map((run) => [run.id, run.name] as const),
    ...[...library.cache.values()].map((run) => [String(run.id), run.name] as const),
  ]);

  const groups = useMemo(() => groupByExperiment(library.runs), [library.runs]);
  const experimentIds = [
    ...new Set([
      ...groups.flatMap(({ key }) => (key === null ? [] : [key])),
      ...(byTreatment
        ? [experimentId, ...draft.map((id) => library.cache.get(id)?.experiment_id)].filter(
            (id): id is string => Boolean(id)
          )
        : []),
    ]),
  ];
  const treatmentReads = useQueries({
    queries: open
      ? experimentIds.map((id) => ({
          ...experimentTreatmentsQueryOptions(scopeKey, id),
          select: treatmentDetailsByRun,
        }))
      : [],
  });
  const treatmentDetails = new Map(
    experimentIds.map((id, index) => [id, treatmentReads[index]?.data])
  );
  const currentTreatments = new Map(
    treatments.flatMap(({ id, runIds }) => runIds.map((runId) => [runId, id]))
  );
  const treatmentKey = (id: string) =>
    (experimentId && treatmentDetails.get(experimentId)?.get(id)?.id) ||
    treatmentDetails.get(library.cache.get(id)?.experiment_id ?? '')?.get(id)?.id ||
    currentTreatments.get(id) ||
    id;
  const treatmentCount = (ids: readonly string[]) => new Set(ids.map(treatmentKey)).size;
  const fits = (ids: readonly string[]) =>
    ids.length <= cap && (!byTreatment || treatmentCount(ids) <= MAX_TREATMENTS);
  const awaitingTreatments = byTreatment && treatmentReads.some(({ isPending }) => isPending);
  const listed = useMemo(() => groups.flatMap((group) => group.runs), [groups]);
  const unselected = listed.filter((run) => !draft.includes(String(run.id)));

  function changeFilter<Field extends keyof FilterState>(field: Field, value: FilterState[Field]) {
    setFilters((current) => ({ ...current, [field]: value }));
    library.setOffset(0);
    setLeftOut(0);
    setRefused(false);
  }

  function changePage(offset: number) {
    library.setOffset(offset);
    setLeftOut(0);
    setRefused(false);
    if (resultsRef.current) resultsRef.current.scrollTop = 0;
  }

  function toggle(runId: string, checked: boolean) {
    setLeftOut(0);
    const next = checked ? [...draft, runId] : draft.filter((entry) => entry !== runId);
    const refused = checked && !fits(next);
    setRefused(refused);
    if (!refused) setDraft(next);
  }

  function selectAll() {
    const next = [...draft];
    for (const { id } of unselected) {
      if (fits([...next, id])) next.push(id);
    }
    const skipped = unselected.length - (next.length - draft.length);
    setDraft(next);
    setLeftOut(skipped);
    setRefused(byTreatment && skipped > 0);
  }

  function dropFor(runId: string) {
    if (!pendingAdd) return;
    const incoming = String(pendingAdd.id);
    setDraft((current) => current.map((entry) => (entry === runId ? incoming : entry)));
    setPendingAdd(null);
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        variant="flush"
        className="data-[side=right]:w-full data-[side=right]:sm:max-w-[400px]"
        data-testid="add-runs-sheet"
      >
        <SheetHeader>
          <SheetTitle>Add runs to the cohort</SheetTitle>
          {/* No manual id / aria-describedby: Radix generates the pair, and setting one warned
              "Missing `Description`" on every open. */}
          <SheetDescription className="sr-only">
            Choose the runs this comparison plots.
          </SheetDescription>
        </SheetHeader>

        <div
          ref={resultsRef}
          className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto px-4 pb-4"
        >
          <div className="relative">
            <IconSearch
              aria-hidden="true"
              className="pointer-events-none absolute top-2 left-2 size-4 text-muted-foreground"
            />
            <Input
              className="pl-7"
              value={library.search}
              onChange={(event) => {
                setLeftOut(0);
                setRefused(false);
                library.setSearch(event.target.value);
              }}
              placeholder="Search runs by name"
              aria-label="Search runs"
              data-testid="add-runs-search"
            />
          </div>

          <div className="flex flex-wrap gap-1.5">
            <FilterSelect
              label="Experiment"
              value={filters.experiment}
              onChange={(value) => changeFilter('experiment', value)}
              options={experimentOptions}
            />
            <FilterSelect
              label="Status"
              value={filters.status}
              onChange={(value) => {
                const parsed = RunStatusSchema.safeParse(value);
                changeFilter('status', parsed.success ? parsed.data : ANY);
              }}
              options={Object.entries(RUN_STATUS_META).map(([value, meta]) => ({
                value,
                label: meta.label,
              }))}
            />
            <FilterSelect
              label="Seed source"
              value={filters.seedSource}
              onChange={(value) => changeFilter('seedSource', value)}
              options={facets.seedSource}
            />
            <FilterSelect
              label="Program"
              value={filters.program}
              onChange={(value) => changeFilter('program', value)}
              options={facets.program}
            />
            <FilterSelect
              label="Site"
              value={filters.site}
              onChange={(value) => changeFilter('site', value)}
              options={facets.site}
            />
          </div>

          {byTreatment && (refused || (!awaitingTreatments && !fits(draft))) && (
            <p role="status" className="text-xs text-muted-foreground">
              {TREATMENT_COMPARISON_LIMIT_MESSAGE}
            </p>
          )}

          {!byTreatment && atCap && !pendingAdd && (
            <p
              className="rounded-md border bg-muted/40 px-2.5 py-1.75 text-xs text-balance text-muted-foreground"
              data-testid="cohort-cap-line"
            >
              Limit reached ({cap}). Ticking another run asks which one to replace.
            </p>
          )}

          {pendingAdd && (
            <div className="rounded-md border bg-accent/40 px-2.5 py-2" data-testid="swap-picker">
              <p className="text-xs font-medium">
                Which run should <span className="font-normal">{pendingAdd.name}</span> replace?
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {draft.map((runId) => (
                  <Button key={runId} variant="outline" size="xs" onClick={() => dropFor(runId)}>
                    {nameById.get(runId) ?? runId}
                  </Button>
                ))}
                <Button variant="ghost" size="xs" onClick={() => setPendingAdd(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}

          {library.error ? (
            <LoadError error={library.error} onRetry={library.reload} />
          ) : library.loading ? (
            <ResultsSkeleton />
          ) : library.runs.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">
              No run matches these filters.
            </p>
          ) : (
            <div>
              <div className="flex min-h-[26px] items-center gap-1.5 text-xs font-medium text-muted-foreground">
                Results
                <span className="font-mono font-normal tabular-nums">
                  {formatCount(library.total)}
                </span>
                {leftOut > 0 && (
                  <span className="font-normal" data-testid="select-all-left-out">
                    · <span className="font-mono tabular-nums">{leftOut}</span> did not fit
                  </span>
                )}
                {!atCap && !awaitingTreatments && unselected.length > 0 && (
                  <Button
                    variant="ghost"
                    size="xs"
                    className="ml-auto h-[22px]"
                    onClick={selectAll}
                    data-testid="select-all-runs"
                  >
                    {library.total > RUN_LIBRARY_PAGE_SIZE ? 'Select page' : 'Select all'}
                  </Button>
                )}
              </div>
              {groups.map((group) => (
                <div key={group.key ?? UNGROUPED}>
                  {groups.length > 1 && (
                    <p
                      className="truncate border-b border-border/70 pt-3 pb-1 text-xs font-medium"
                      data-testid="experiment-group"
                    >
                      {group.label}
                    </p>
                  )}
                  {group.runs.map((run) => (
                    <ResultRow
                      key={run.id}
                      run={run}
                      factorValues={
                        group.key === null
                          ? undefined
                          : treatmentDetails.get(group.key)?.get(run.id)?.label
                      }
                      checked={draft.includes(String(run.id))}
                      atCap={!byTreatment && atCap}
                      disabled={awaitingTreatments && !draft.includes(run.id)}
                      onToggle={(checked) => toggle(String(run.id), checked)}
                      onSwapIn={() => setPendingAdd(run)}
                    />
                  ))}
                </div>
              ))}
              <TablePagination
                offset={library.offset}
                limit={RUN_LIBRARY_PAGE_SIZE}
                total={library.total}
                onOffsetChange={changePage}
                label="Run result pages"
              />
            </div>
          )}
        </div>

        <SheetFooter bordered className="flex-row items-center">
          <span className="mr-auto text-xs whitespace-nowrap text-muted-foreground">
            {byTreatment ? (
              `${countLabel(draft.length, 'run')} · ${treatmentCount(draft)} of ${MAX_TREATMENTS} treatments`
            ) : (
              <>
                <span className="font-mono tabular-nums">{draft.length}</span> of{' '}
                <span className="font-mono tabular-nums">{cap}</span> selected
              </>
            )}
          </span>
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            size="sm"
            disabled={(added === 0 && removed === 0) || awaitingTreatments || !fits(draft)}
            onClick={() => {
              onApply(draft);
              onOpenChange(false);
            }}
            data-testid="apply-cohort"
          >
            {added > 0 ? `Add ${countLabel(added, 'run')}` : 'Apply'}
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}

function groupByExperiment(runs: readonly RunListItem[]): ExperimentGroup[] {
  const groups = new Map<string | null, ExperimentGroup>();
  for (const run of runs) {
    const key = run.experiment_id ?? null;
    const group = groups.get(key) ?? { key, label: run.experiment_name ?? UNGROUPED, runs: [] };
    group.runs.push(run);
    groups.set(key, group);
  }
  const named = [...groups.values()].filter((group) => group.key !== null);
  const ungrouped = groups.get(null);
  return ungrouped ? [...named, ungrouped] : named;
}

function treatmentDetailsByRun(treatments: readonly components['schemas']['TreatmentRead'][]) {
  return new Map(
    treatments.flatMap(({ id, factor_values, run_ids }) => {
      const label = factor_values
        .map(({ factor_name, value_numeric, value_categorical, unit_symbol }) =>
          [factor_name, value_numeric ?? value_categorical, formatUnitSymbol(unit_symbol)]
            .filter((part) => part !== null)
            .join(' ')
        )
        .join(' · ');
      return run_ids.map((runId) => [runId, { id, label }] as const);
    })
  );
}

function FilterSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly { value: string; label: string }[];
}) {
  const selected = options.find((option) => option.value === value);
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size="compact" className="max-w-[220px]" aria-label={label}>
        <SelectValue placeholder={label}>
          <span className="truncate">{selected ? `${label}: ${selected.label}` : label}</span>
        </SelectValue>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ANY}>Any {label.toLowerCase()}</SelectItem>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function ResultRow({
  run,
  factorValues,
  checked,
  atCap,
  disabled,
  onToggle,
  onSwapIn,
}: {
  run: RunListItem;
  factorValues?: string;
  checked: boolean;
  atCap: boolean;
  disabled: boolean;
  onToggle: (checked: boolean) => void;
  onSwapIn: () => void;
}) {
  const duration = formatDuration(run.duration_hours ?? undefined);
  const full = atCap && !checked;
  return (
    <label
      className="flex min-h-[50px] cursor-pointer items-center gap-2.5 border-b border-border/70 py-1.5 transition-colors hover:bg-accent"
      data-testid="run-result-row"
    >
      <Checkbox
        className="shrink-0"
        aria-label={run.name}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => (full ? onSwapIn() : onToggle(next === true))}
      />
      <span className="flex min-w-0 flex-1 flex-col gap-px overflow-hidden">
        <span className="truncate text-sm font-medium">{run.name}</span>
        <span className="flex min-w-0 items-baseline gap-1 text-xs text-muted-foreground">
          <span className="truncate">
            {[run.program, run.site].filter(Boolean).join(' · ') || 'No program'}
          </span>
          {duration !== '--' && <span className="shrink-0 tabular-nums">· {duration}</span>}
        </span>
        {factorValues && (
          <span className="wrap-break-word text-xs text-muted-foreground">{factorValues}</span>
        )}
      </span>
      <StatusBadge status={run.status} className="shrink-0" />
    </label>
  );
}

function ResultsSkeleton() {
  return (
    <div aria-hidden="true" data-testid="add-runs-skeleton">
      {[0, 1, 2, 3, 4].map((row) => (
        <div key={row} className="flex min-h-[50px] items-center gap-2.5 border-b border-border/70">
          <span className="size-4 shrink-0 rounded bg-muted" />
          <span className="flex flex-1 flex-col gap-1.5">
            <span className="block h-[11px] w-40 rounded bg-muted" />
            <span className="block h-[9px] w-28 rounded bg-muted" />
          </span>
        </div>
      ))}
    </div>
  );
}
