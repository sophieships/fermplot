'use client';

import { IconInfoCircle, IconSearch } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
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
import { useRunLibrary } from '@/features/comparison/hooks/use-run-library';
import { formatDuration } from '@/features/runs/lib/run-utils';
import { RUN_STATUS_META } from '@/lib/status';
import type { RunSummary } from '@/lib/validation/runs.schema';
import type { CohortRun } from './cohort-strip';

/** A Radix Select item may not hold the empty string, so "no filter" is a word. */
const ANY = 'any';

interface AddRunsSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The cohort as it stands, so the sheet can pre-check it and count what is left. */
  cohort: readonly CohortRun[];
  cap: number;
  /** Applies the new cohort. One write, so adding four runs is one history entry. */
  onApply: (runIds: readonly string[]) => void;
}

/**
 * Where a cohort is built: search, the Runs list's own filters, and the cap in words.
 *
 * A Sheet rather than the rail it replaces, because adding runs is a burst and reading the
 * charts is the rest of the session — see `cohort-strip.tsx`. Nothing is applied until Add
 * is pressed: adding four runs one checkbox at a time would refetch the comparison four
 * times, and three of those results are figures nobody asked to see.
 *
 * At the cap the list stays live and every row offers "Swap in". A disabled list would be
 * right only if the reader's next move were to give up; it is to trade one run for
 * another, so the row starts that trade and the cohort below names what it will cost.
 */
export function AddRunsSheet({ open, onOpenChange, cohort, cap, onApply }: AddRunsSheetProps) {
  const cohortIds = useMemo(() => cohort.map((run) => run.id), [cohort]);
  const [status, setStatus] = useState<string>(ANY);
  const [site, setSite] = useState<string>(ANY);
  const [program, setProgram] = useState<string>(ANY);
  const [draft, setDraft] = useState<readonly string[]>(cohortIds);
  /** The run a full cohort is being asked to make room for, until one is dropped for it. */
  const [pendingAdd, setPendingAdd] = useState<RunSummary | null>(null);

  const filters = useMemo(
    () => ({
      // One selected status, sent as the one-element list `GET /runs` takes: the
      // parameter is repeatable so the runs list can say "status is any of", and this
      // sheet simply never spends more than one of those slots.
      ...(status === ANY ? {} : { status: [status] }),
      ...(site === ANY ? {} : { site }),
      ...(program === ANY ? {} : { program }),
    }),
    [status, site, program]
  );
  const library = useRunLibrary(filters, { enabled: open });
  const facets = useRunFacetOptions({ enabled: open });

  // The draft starts from what is on screen every time it opens, so a cancelled edit
  // leaves nothing behind.
  const cohortKey = cohortIds.join(',');
  useEffect(() => {
    if (!open) return;
    setDraft(cohortKey === '' ? [] : cohortKey.split(','));
    setPendingAdd(null);
  }, [open, cohortKey]);

  const atCap = draft.length >= cap;
  const added = draft.filter((runId) => !cohortIds.includes(runId)).length;
  const removed = cohortIds.filter((runId) => !draft.includes(runId)).length;
  const nameById = new Map<string, string>([
    ...cohort.map((run) => [run.id, run.name] as const),
    ...[...library.cache.values()].map((run) => [String(run.id), run.name] as const),
  ]);

  function toggle(runId: string, checked: boolean) {
    setDraft((current) =>
      checked ? [...current, runId] : current.filter((entry) => entry !== runId)
    );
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
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-[400px]"
        data-testid="add-runs-sheet"
      >
        <SheetHeader>
          <SheetTitle>Add runs to the cohort</SheetTitle>
          {/* No manual `id` / `aria-describedby`: Radix generates the pair itself and
              looks the description up by its own id, so setting one broke the lookup and
              warned "Missing `Description`" on every open. */}
          <SheetDescription>
            A cohort holds up to <span className="font-mono tabular-nums">{cap}</span> runs. Each
            added run takes the next colour slot.
          </SheetDescription>
        </SheetHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto px-4 pb-4">
          <div className="relative">
            <IconSearch
              aria-hidden="true"
              className="pointer-events-none absolute top-2 left-2 size-4 text-muted-foreground"
            />
            <Input
              className="pl-7"
              value={library.search}
              onChange={(event) => library.setSearch(event.target.value)}
              placeholder="Search runs by name"
              aria-label="Search runs"
              data-testid="add-runs-search"
            />
          </div>

          <div className="flex flex-wrap gap-1.5">
            <FilterSelect
              label="Status"
              value={status}
              onChange={setStatus}
              options={Object.entries(RUN_STATUS_META).map(([value, meta]) => ({
                value,
                label: meta.label,
              }))}
            />
            <FilterSelect
              label="Program"
              value={program}
              onChange={setProgram}
              options={facets.program}
            />
            <FilterSelect label="Site" value={site} onChange={setSite} options={facets.site} />
          </div>

          {atCap && !pendingAdd && (
            // `--warning`, never orange: this is a limit, not an error, and orange on this
            // screen is reserved for event bands.
            <p
              className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning-bg px-2.5 py-[7px] text-xs text-balance text-warning"
              data-testid="cohort-cap-line"
            >
              <IconInfoCircle aria-hidden="true" className="mt-px size-3.5 shrink-0" />
              <span>
                <span className="font-mono tabular-nums">{draft.length}</span> of{' '}
                <span className="font-mono tabular-nums">{cap}</span> — remove a run to add another.
                Picking one below asks which run to drop; nothing is dropped silently.
              </span>
            </p>
          )}

          {pendingAdd && (
            <div className="rounded-md border bg-accent/40 px-2.5 py-2" data-testid="swap-picker">
              <p className="text-xs font-medium">
                Which run should <span className="font-normal">{pendingAdd.name}</span> replace?
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {draft.map((runId) => (
                  <Button
                    key={runId}
                    variant="outline"
                    size="sm"
                    className="h-[26px] px-2 text-xs"
                    onClick={() => dropFor(runId)}
                  >
                    {nameById.get(runId) ?? runId}
                  </Button>
                ))}
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-[26px] px-2 text-xs"
                  onClick={() => setPendingAdd(null)}
                >
                  Cancel
                </Button>
              </div>
            </div>
          )}

          {library.error ? (
            <div className="flex flex-col items-center gap-2 py-6 text-center">
              <p className="text-sm text-destructive">{library.error}</p>
              <Button variant="outline" size="sm" onClick={library.reload}>
                Retry
              </Button>
            </div>
          ) : library.loading ? (
            <ResultsSkeleton />
          ) : library.runs.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">
              No run matches these filters.
            </p>
          ) : (
            <div>
              <p className="flex items-baseline gap-1.5 pb-1 text-xs font-medium text-muted-foreground">
                Results
                <span className="font-mono font-normal tabular-nums">
                  {library.total.toLocaleString()}
                </span>
              </p>
              {library.runs.map((run) => (
                <ResultRow
                  key={run.id}
                  run={run}
                  checked={draft.includes(String(run.id))}
                  atCap={atCap}
                  onToggle={(checked) => toggle(String(run.id), checked)}
                  onSwapIn={() => setPendingAdd(run)}
                />
              ))}
            </div>
          )}
        </div>

        <SheetFooter className="flex-row items-center gap-2 border-t">
          <span className="mr-auto text-xs whitespace-nowrap text-muted-foreground">
            <span className="font-mono tabular-nums">{draft.length}</span> of{' '}
            <span className="font-mono tabular-nums">{cap}</span> selected
          </span>
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            size="sm"
            disabled={added === 0 && removed === 0}
            onClick={() => {
              onApply(draft);
              onOpenChange(false);
            }}
            data-testid="apply-cohort"
          >
            {added > 0 ? `Add ${added} ${added === 1 ? 'run' : 'runs'}` : 'Apply'}
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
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
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger
        className="h-[26px] rounded-sm px-2 text-xs data-[size=default]:h-[26px]"
        aria-label={label}
      >
        <SelectValue placeholder={label}>
          {value === ANY ? label : `${label}: ${value}`}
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
  checked,
  atCap,
  onToggle,
  onSwapIn,
}: {
  run: RunSummary;
  checked: boolean;
  atCap: boolean;
  onToggle: (checked: boolean) => void;
  onSwapIn: () => void;
}) {
  const duration = formatDuration(run.duration_hours ?? undefined);
  const body = (
    <>
      <span className="flex min-w-0 flex-1 flex-col gap-px overflow-hidden">
        <span className="truncate text-sm font-medium">{run.name}</span>
        <span className="flex min-w-0 items-baseline gap-1 text-xs text-muted-foreground">
          <span className="truncate">
            {[run.program, run.site].filter(Boolean).join(' · ') || 'No program'}
          </span>
          {/* Its own span, and unshrinkable: how long a run lasted is the fact a reader
              picks a cohort on, and appending it to a truncating site was where it went. */}
          {duration !== '--' && (
            <span className="shrink-0 font-mono tabular-nums">· {duration}</span>
          )}
        </span>
      </span>
      <StatusBadge status={run.status} className="shrink-0 text-xs" />
    </>
  );

  if (atCap && !checked) {
    return (
      <div
        className="flex min-h-[50px] items-center gap-2.5 border-b border-border/70 py-1.5"
        data-testid="run-result-row"
      >
        {body}
        <Button variant="ghost" size="sm" className="shrink-0" onClick={onSwapIn}>
          Swap in
        </Button>
      </div>
    );
  }

  return (
    // The control is the Radix Checkbox inside it — a button with role="checkbox", which
    // is not the <input> this rule looks for.
    // biome-ignore lint/a11y/noLabelWithoutControl: see above
    <label
      className="flex min-h-[50px] cursor-pointer items-center gap-2.5 border-b border-border/70 py-1.5 transition-colors hover:bg-accent"
      data-testid="run-result-row"
    >
      <Checkbox
        className="shrink-0"
        checked={checked}
        onCheckedChange={(next) => onToggle(next === true)}
      />
      {body}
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
