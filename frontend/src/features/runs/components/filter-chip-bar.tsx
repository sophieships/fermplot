'use client';

import { IconPlus, IconX } from '@tabler/icons-react';
import { useId, useMemo, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { runStatusMeta } from '@/lib/status';
import { cn } from '@/lib/utils';
import type { RunFacets } from '@/lib/validation/runs.schema';
import { useWorkspaceExperiments } from '../hooks/use-workspace-experiments';
import {
  FILTER_ATTRIBUTES,
  type FilterAttribute,
  filterAttribute,
  filterChips,
  STATUS_OPTIONS,
} from '../lib/run-filters';
import { experimentIdLabel } from '../lib/run-utils';
import type { RunStatus, RunsFilterState } from '../types';
import { type PickerItem, PickerList } from './picker-list';

interface FilterChipBarProps {
  filters: RunsFilterState;
  onFiltersChange: (patch: Partial<RunsFilterState>) => void;
  onClearAll: () => void;
  facets?: RunFacets;
  /** The filtered experiment's name, when the list has fetched one. */
  experimentName?: string;
}

/** Which step of the builder the popover is showing. */
type BuilderStep =
  | { name: 'attribute' }
  | { name: 'operator'; attribute: FilterAttribute }
  | { name: 'value'; attribute: FilterAttribute; operator: string };

const START_STEP: BuilderStep = { name: 'attribute' };

/** The values a facet-backed attribute offers, as picker rows. */
function facetItems(attribute: FilterAttribute, facets: RunFacets | undefined): PickerItem[] {
  if (!attribute.facet) return [];
  const buckets = facets?.[attribute.facet]?.buckets ?? [];
  return buckets.map((bucket) => ({
    id: String(bucket.value),
    label: attribute.unitSuffix ? `${bucket.value}${attribute.unitSuffix}` : String(bucket.value),
    // The facet already counted the matches; saying so is what turns a list of values into
    // a preview of what each one would do to the list.
    note: String(bucket.count),
  }));
}

/**
 * The applied filters, as removable chips, and the one way to add another.
 *
 * Replaces two dropdowns and a "More filters" popover whose contents vanished the moment it
 * closed: a filter you cannot see is a filter you cannot undo, and the list's own emptiness
 * was the only clue that one was on. Every chip reads `attribute · operator · value`, which
 * is also the order the builder asks for them in.
 */
export function FilterChipBar({
  filters,
  onFiltersChange,
  onClearAll,
  facets,
  experimentName,
}: FilterChipBarProps) {
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<BuilderStep>(START_STEP);
  const chips = filterChips(filters, { experimentName });

  // Only while the builder is actually asking for an experiment: the list is one request,
  // and a "+ Filter" that never reaches this step must not cost it.
  const atExperimentStep = step.name === 'value' && step.attribute.kind === 'experiment';
  const { experiments, status: experimentsStatus } = useWorkspaceExperiments(atExperimentStep);
  const experimentItems = useMemo<PickerItem[]>(
    () =>
      experiments.map((experiment) => ({
        id: experiment.id,
        label: experiment.name.trim() || experimentIdLabel(experiment.id),
        // The id is searchable but never shown: a reader who arrived from a run page or a
        // shared URL with an id in hand can still paste it, and everyone else reads names.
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
    // One operator is not a choice, so the step that would ask about it is skipped.
    setStep(
      attribute.operators.length === 1
        ? { name: 'value', attribute, operator: attribute.operators[0].id }
        : { name: 'operator', attribute }
    );
  };

  const chooseValue = (attribute: FilterAttribute, operator: string, value: string) => {
    if (attribute.kind === 'status') {
      const status = value as RunStatus;
      if (operator === 'is') {
        apply({ status: [status] });
        return;
      }
      // "is any of" keeps the popover open, because a set is built one member at a time.
      const next = filters.status.includes(status)
        ? filters.status.filter((entry) => entry !== status)
        : [...filters.status, status];
      onFiltersChange({ status: next });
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
            {index > 0 ? (
              <span aria-hidden="true" className="text-muted-foreground/75 px-px text-xs">
                and
              </span>
            ) : null}
            <span
              data-testid={`filter-chip-${chip.key}`}
              className="bg-card flex h-[26px] items-center gap-1.5 rounded-md border py-0 pr-1 pl-2 text-xs whitespace-nowrap"
            >
              <span className="text-muted-foreground flex items-center gap-1.5">
                <ChipIcon aria-hidden="true" className="size-3" />
                {chip.attribute}
              </span>
              <span className="text-muted-foreground">{chip.operator}</span>
              <span className={cn('font-medium', chip.mono && 'font-mono tabular-nums')}>
                {chip.value}
              </span>
              <button
                type="button"
                aria-label={`Remove filter: ${chip.attribute.toLowerCase()} ${chip.operator} ${chip.value}`}
                onClick={() => onFiltersChange(chip.clear)}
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
              footnote={
                step.operator === 'is-any-of'
                  ? 'Pick as many as you need; the chip lists them all.'
                  : undefined
              }
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'facet' ? (
            <PickerList
              searchLabel={`Choose a ${step.attribute.label.toLowerCase()}`}
              placeholder={`${step.attribute.label}…`}
              items={facetItems(step.attribute, facets)}
              emptyLabel="No run in this workspace carries one."
              onSelect={(value) => chooseValue(step.attribute, step.operator, value)}
            />
          ) : null}

          {step.name === 'value' && step.attribute.kind === 'experiment' ? (
            <PickerList
              searchLabel="Choose an experiment"
              placeholder="Experiment…"
              items={experimentItems}
              emptyLabel={
                experimentsStatus === 'failed'
                  ? 'Could not read this workspace’s experiments.'
                  : experimentsStatus === 'ready'
                    ? 'No experiments in this workspace.'
                    : 'Reading experiments…'
              }
              // The filter still travels as an id -- this step only stops the reader having
              // to know one. The chip resolves the name back for display.
              onSelect={(value) => apply({ experimentId: value })}
              footnote="The 200 newest experiments; the count is how many runs each holds."
            />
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
        <Button
          variant="ghost"
          size="sm"
          onClick={onClearAll}
          className="text-muted-foreground h-[26px] px-2 text-xs"
        >
          <IconX aria-hidden="true" className="size-3" />
          Clear all
        </Button>
      ) : null}
    </div>
  );
}

/** The builder's value step for anything the workspace cannot enumerate. */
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
      <Label htmlFor={fieldId} className="text-xs">
        {label}
      </Label>
      <Input
        id={fieldId}
        // Focus lands in the field because the popover opened for it.
        autoFocus
        type={type}
        value={value}
        aria-describedby={hintId}
        onChange={(event) => setValue(event.target.value)}
        className="h-8 px-2 text-sm"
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
