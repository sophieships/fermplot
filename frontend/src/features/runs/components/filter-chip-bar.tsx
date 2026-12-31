import { IconPlus, IconX } from '@tabler/icons-react';
import { useId, useMemo, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { type PickerItem, PickerList } from '@/components/picker-list';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { useWorkspaceExperiments } from '@/hooks/use-workspace-experiments';
import type { RunFacets } from '@/lib/api/endpoints/runs';
import type { RunsFilterState } from '@/lib/run-types';
import { experimentIdLabel } from '@/lib/run-utils';
import { runStatusMeta } from '@/lib/status';
import { cn } from '@/lib/utils';
import { RunStatusSchema } from '@/lib/validation/runs.schema';
import {
  FILTER_ATTRIBUTES,
  type FilterAttribute,
  filterAttribute,
  filterChips,
  STATUS_OPTIONS,
} from '../lib/run-filters';

interface FilterChipBarProps {
  filters: RunsFilterState;
  onFiltersChange: (patch: Partial<RunsFilterState>) => void;
  onClearAll: () => void;
  facets?: RunFacets;
  experimentName?: string;
  seedSourceLabel?: string;
}

type BuilderStep =
  | { name: 'attribute' }
  | { name: 'operator'; attribute: FilterAttribute }
  | { name: 'value'; attribute: FilterAttribute; operator: string };

const START_STEP: BuilderStep = { name: 'attribute' };

function facetItems(
  attribute: FilterAttribute,
  facets: RunFacets | undefined,
  selected?: string[]
): PickerItem[] {
  if (!attribute.facet) return [];
  const buckets = facets?.[attribute.facet]?.buckets ?? [];
  return buckets.map((bucket) => ({
    id: String(bucket.value),
    selected: selected?.includes(String(bucket.value)),
    label:
      bucket.label ??
      (attribute.unitSuffix ? `${bucket.value}${attribute.unitSuffix}` : String(bucket.value)),
    note: String(bucket.count),
  }));
}

export function FilterChipBar({
  filters,
  onFiltersChange,
  onClearAll,
  facets,
  experimentName,
  seedSourceLabel,
}: FilterChipBarProps) {
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<BuilderStep>(START_STEP);
  const field = step.name === 'value' ? step.attribute.field : undefined;
  const selected = field === 'strain' || field === 'medium' ? filters[field] : undefined;
  const chips = filterChips(filters, { experimentName, seedSourceLabel });

  // Only at the experiment step: the list is one request, and a "+ Filter" that never
  // reaches this step must not cost it.
  const atExperimentStep = step.name === 'value' && step.attribute.kind === 'experiment';
  const {
    experiments,
    status: experimentsStatus,
    error: experimentsError,
    retry: retryExperiments,
  } = useWorkspaceExperiments(atExperimentStep);
  const experimentItems = useMemo<PickerItem[]>(
    () =>
      experiments.map((experiment) => ({
        id: experiment.id,
        label: experiment.name.trim() || experimentIdLabel(experiment.id),
        // The id is searchable but never shown: a reader holding one can still paste it.
        keywords: experiment.id,
        note: String(experiment.run_count),
      })),
    [experiments]
  );

  const close = () => {
    setOpen(false);
    setStep(START_STEP);
  };

  const apply = (patch: Partial<RunsFilterState>) => {
    onFiltersChange(patch);
    close();
  };

  const chooseAttribute = (id: string) => {
    const attribute = filterAttribute(id);
    if (!attribute) return;
    if (attribute.kind === 'flag') {
      apply({ flagged: true });
      return;
    }
    setStep(
      attribute.operators.length === 1
        ? { name: 'value', attribute, operator: attribute.operators[0].id }
        : { name: 'operator', attribute }
    );
  };

  const chooseValue = (attribute: FilterAttribute, operator: string, value: string) => {
    if (field && selected) {
      const next = selected.includes(value)
        ? selected.filter((entry) => entry !== value)
        : [...selected, value];
      onFiltersChange({ [field]: next });
      return;
    }
    if (attribute.kind === 'status') {
      const parsed = RunStatusSchema.safeParse(value);
      if (!parsed.success) return;
      const status = parsed.data;
      if (operator === 'is') {
        apply({ status: [status], undeclaredStatus: [] });
        return;
      }
      // "is any of" keeps the popover open, because a set is built one member at a time.
      const next = filters.status.includes(status)
        ? filters.status.filter((entry) => entry !== status)
        : [...filters.status, status];
      onFiltersChange({ status: next, undeclaredStatus: [] });
      return;
    }
    if (attribute.field) apply({ [attribute.field]: value });
  };

  return (
    <div className="flex flex-wrap items-center gap-1.5" data-testid="runs-filter-chips">
      {chips.map((chip, index) => {
        const ChipIcon = chip.icon;
        return (
          <span key={chip.key} className="contents">
            {chip.key === 'medium' && filters.strain.length ? (
              <select
                aria-label="Match strain and medium"
                className="bg-card h-6 rounded-md border px-1 text-xs font-medium"
                value={filters.strainMediumMatch}
                onChange={(event) =>
                  onFiltersChange({ strainMediumMatch: event.target.value === 'or' ? 'or' : 'and' })
                }
              >
                <option value="and">and</option>
                <option value="or">or</option>
              </select>
            ) : index > 0 ? (
              <span aria-hidden="true" className="text-muted-foreground/75 px-px text-xs">
                and
              </span>
            ) : null}
            <span
              data-testid={`filter-chip-${chip.key}`}
              className="bg-card flex h-[26px] max-w-full items-center gap-1.5 rounded-md border py-0 pr-1 pl-2 text-xs whitespace-nowrap"
            >
              <span className="text-muted-foreground flex items-center gap-1.5">
                <ChipIcon aria-hidden="true" className="size-3" />
                {chip.attribute}
              </span>
              <span className="text-muted-foreground">{chip.operator}</span>
              <span
                title={chip.value}
                className={cn('truncate font-medium', chip.mono && 'font-mono tabular-nums')}
              >
                {chip.value}
              </span>
              <button
                type="button"
                aria-label={`Remove filter: ${chip.attribute.toLowerCase()} ${chip.operator} ${chip.value}`}
                onClick={() => onFiltersChange(chip.clear)}
                // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
                className="text-muted-foreground hover:bg-accent hover:text-accent-foreground focus-visible:ring-ring flex size-[18px] items-center justify-center rounded-[3px] outline-none focus-visible:ring-2"
              >
                <IconX aria-hidden="true" className="size-3" />
              </button>
            </span>
          </span>
        );
      })}

      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) setStep(START_STEP);
        }}
      >
        <PopoverTrigger asChild>
          <button
            type="button"
            className="text-primary hover:bg-accent hover:border-primary focus-visible:ring-ring flex h-[26px] items-center gap-1.5 rounded-md border border-dashed px-2 text-xs font-medium transition-colors outline-none focus-visible:ring-2"
          >
            <IconPlus aria-hidden="true" className="size-3" />
            Filter
          </button>
        </PopoverTrigger>
        <PopoverContent className="w-72 p-0" align="start">
          {step.name === 'attribute' ? (
            <PickerList
              searchLabel="Search filter attributes"
              placeholder="Filter by…"
              items={FILTER_ATTRIBUTES.map((attribute) => ({
                id: attribute.id,
                label: attribute.label,
                group: attribute.group,
                icon: attribute.icon,
              }))}
              onSelect={chooseAttribute}
            />
          ) : null}

          {step.name === 'operator' ? (
            <PickerList
              searchLabel={`Choose how to match ${step.attribute.label.toLowerCase()}`}
              placeholder={step.attribute.label}
              items={step.attribute.operators.map((operator) => ({
                id: operator.id,
                label: `${step.attribute.label} ${operator.label}…`,
              }))}
              onSelect={(operator) =>
                setStep({ name: 'value', attribute: step.attribute, operator })
              }
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'status' ? (
            <PickerList
              searchLabel="Choose a status"
              placeholder="Status…"
              multiple={step.operator === 'is-any-of'}
              items={STATUS_OPTIONS.map((status) => ({
                id: status,
                label: runStatusMeta(status).label,
                selected: filters.status.includes(status),
              }))}
              onSelect={(value) => chooseValue(step.attribute, step.operator, value)}
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'facet' ? (
            <PickerList
              searchLabel={`Choose a ${step.attribute.label.toLowerCase()}`}
              placeholder={`${step.attribute.label}…`}
              items={facetItems(step.attribute, facets, selected)}
              multiple={Boolean(selected)}
              footer={
                selected && (
                  <Button variant="ghost" size="sm" onClick={close}>
                    Done
                  </Button>
                )
              }
              emptyLabel="No run in this workspace carries one."
              onSelect={(value) => chooseValue(step.attribute, step.operator, value)}
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'experiment' ? (
            experimentsStatus === 'failed' ? (
              <div className="p-2">
                <LoadError error={experimentsError} onRetry={retryExperiments} />
              </div>
            ) : (
              <PickerList
                searchLabel="Choose an experiment"
                placeholder="Experiment…"
                items={experimentItems}
                emptyLabel={
                  experimentsStatus === 'ready'
                    ? 'No experiments in this workspace.'
                    : 'Reading experiments…'
                }
                onSelect={(value) => apply({ experimentId: value })}
                footnote="The 200 newest experiments."
              />
            )
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'text' ? (
            <FreeTextStep
              label={step.attribute.label}
              hint="Matched exactly, as the run recorded it."
              onSubmit={(value) => chooseValue(step.attribute, step.operator, value)}
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'date' ? (
            <FreeTextStep
              type="date"
              label={`Started ${step.attribute.operators.find((o) => o.id === step.operator)?.label ?? step.operator}`}
              hint="A date names the whole day. Runs with no recorded start are in no window at all."
              onSubmit={(value) =>
                apply(
                  step.operator === 'after' ? { startedAfter: value } : { startedBefore: value }
                )
              }
            />
          ) : null}
        </PopoverContent>
      </Popover>

      {chips.length > 0 ? (
        <Button variant="ghost" size="xs" onClick={onClearAll}>
          <IconX aria-hidden="true" className="size-3" />
          Clear all
        </Button>
      ) : null}
    </div>
  );
}

function FreeTextStep({
  label,
  hint,
  type = 'text',
  onSubmit,
}: {
  label: string;
  hint: string;
  type?: 'text' | 'date';
  onSubmit: (value: string) => void;
}) {
  const [value, setValue] = useState('');
  const fieldId = useId();
  const hintId = useId();
  return (
    <form
      className="flex flex-col gap-2 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = value.trim();
        if (trimmed) onSubmit(trimmed);
      }}
    >
      <Label htmlFor={fieldId} size="sm">
        {label}
      </Label>
      <Input
        id={fieldId}
        autoFocus
        type={type}
        value={value}
        aria-describedby={hintId}
        onChange={(event) => setValue(event.target.value)}
        className="h-8"
      />
      <p id={hintId} className="text-muted-foreground text-xs">
        {hint}
      </p>
      <Button type="submit" size="sm" disabled={!value.trim()}>
        Add filter
      </Button>
    </form>
  );
}
