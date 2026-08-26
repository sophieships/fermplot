import { type Icon, IconCalendar, IconFlask, IconTag, IconTags } from '@tabler/icons-react';
import { runStatusMeta } from '@/lib/status';
import type { RunFacets } from '@/lib/validation/runs.schema';
import { EMPTY_RUN_FILTERS, RunStatus, type RunsFilterState } from '../types';
import { experimentIdLabel } from './run-utils';

/**
 * The filter vocabulary the runs library speaks, as one table.
 *
 * The chip bar, the "+ Filter" picker and the URL all read this: a chip says
 * `attribute · operator · value`, so the attribute word, the operator word and the way a
 * value is spelled have to be defined once or the three drift apart. Adding a filter means
 * adding a row here and a field to `RunsFilterState`, not touching three components.
 */

/** How the picker's third step collects a value. */
export type FilterValueKind = 'status' | 'experiment' | 'date' | 'facet' | 'text';

export interface FilterAttribute {
  /** Stable id: the picker's item value, and the prefix of its chips' keys. */
  id: string;
  /** The chip's attribute word, sentence case. */
  label: string;
  /** The picker's group heading. */
  group: string;
  icon: Icon;
  kind: FilterValueKind;
  /** The facet whose buckets are the value list, for `kind: 'facet'`. */
  facet?: keyof RunFacets;
  /** The `RunsFilterState` key a `facet`/`text` attribute writes. */
  field?: keyof RunsFilterState;
  /** The operators this attribute offers, in menu order. */
  operators: readonly { id: string; label: string }[];
  /** Appended to a value when it is meaningless alone — `2` is not a scale, `2 L` is. */
  unitSuffix?: string;
}

const IS_ONLY = [{ id: 'is', label: 'is' }] as const;

/**
 * Every attribute, in picker order.
 *
 * The metadata group is the whole of what the retired "More filters" popover offered, so
 * nothing the command palette can deep-link into (#470) became unreachable when the
 * popover went: a palette-set organism arrives as a chip that names itself and can be
 * removed, and can now also be added by hand.
 */
export const FILTER_ATTRIBUTES: readonly FilterAttribute[] = [
  {
    id: 'status',
    label: 'Status',
    group: 'Run',
    icon: IconTag,
    kind: 'status',
    field: 'status',
    operators: [
      { id: 'is', label: 'is' },
      { id: 'is-any-of', label: 'is any of' },
    ],
  },
  {
    id: 'experiment',
    label: 'Experiment',
    group: 'Run',
    icon: IconFlask,
    kind: 'experiment',
    field: 'experimentId',
    operators: IS_ONLY,
  },
  {
    id: 'started',
    label: 'Started',
    group: 'Run',
    icon: IconCalendar,
    kind: 'date',
    // Spelled so the words match the SQL: a date names a whole day at both ends, so
    // "on or after 1 July" and "on or before 1 July" together select exactly 1 July.
    operators: [
      { id: 'after', label: 'on or after' },
      { id: 'before', label: 'on or before' },
    ],
  },
  {
    id: 'program',
    label: 'Program',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'program',
    field: 'program',
    operators: IS_ONLY,
  },
  {
    id: 'site',
    label: 'Site',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'site',
    field: 'site',
    operators: IS_ONLY,
  },
  {
    id: 'scale',
    label: 'Scale',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'scale_l',
    field: 'scaleL',
    operators: IS_ONLY,
    unitSuffix: ' L',
  },
  {
    id: 'model',
    label: 'Model',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'model_key',
    field: 'modelKey',
    operators: IS_ONLY,
  },
  {
    id: 'anomaly',
    label: 'Anomaly profile',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'anomaly_profile',
    field: 'anomalyProfile',
    operators: IS_ONLY,
  },
  {
    id: 'organism',
    label: 'Organism',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'organism',
    field: 'organism',
    operators: IS_ONLY,
  },
  {
    id: 'product',
    label: 'Product',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'product',
    field: 'product',
    operators: IS_ONLY,
  },
  {
    id: 'campaign',
    label: 'Campaign',
    group: 'Metadata',
    icon: IconTag,
    kind: 'facet',
    facet: 'campaign',
    field: 'campaign',
    operators: IS_ONLY,
  },
  {
    id: 'tag',
    label: 'Tag',
    group: 'Metadata',
    icon: IconTags,
    kind: 'text',
    field: 'tag',
    operators: [{ id: 'has', label: 'has' }],
  },
];

export function filterAttribute(id: string): FilterAttribute | undefined {
  return FILTER_ATTRIBUTES.find((attribute) => attribute.id === id);
}

/** One applied filter, exactly as the chip renders it. */
export interface FilterChip {
  /** Unique within a chip bar; `started` produces two chips, so it is not the attribute id. */
  key: string;
  attribute: string;
  operator: string;
  value: string;
  icon: Icon;
  /** Dates and scales are figures, so they set in mono. */
  mono?: boolean;
  /** The state patch that removes this one filter. */
  clear: Partial<RunsFilterState>;
}

/** Every status in the design's lifecycle order, for the picker's value list. */
export const STATUS_OPTIONS: readonly RunStatus[] = [
  RunStatus.DRAFT,
  RunStatus.PENDING,
  RunStatus.RUNNING,
  RunStatus.COMPLETED,
  RunStatus.FAILED,
  RunStatus.ABORTED,
  RunStatus.ARCHIVED,
];

function statusChip(statuses: readonly RunStatus[]): FilterChip {
  return {
    key: 'status',
    attribute: 'Status',
    // Named for what it does rather than for how many were picked: "is" over a list of
    // three would read as a single value that happens to be spelled with commas.
    operator: statuses.length === 1 ? 'is' : 'is any of',
    value: statuses.map((status) => runStatusMeta(status).label).join(', '),
    icon: IconTag,
    clear: { status: [] },
  };
}

/** Which `RunsFilterState` keys the plain "field is value" chips come from. */
const FIELD_ATTRIBUTES = FILTER_ATTRIBUTES.filter(
  (attribute) => attribute.kind === 'facet' || attribute.kind === 'text'
);

/**
 * The chips a filter state renders as, in a stable order.
 *
 * Every applied filter produces one — that is the contract the chip bar exists to keep, so
 * this walks the state rather than a list of "the filters we show", and a filter with no
 * chip would be a filter the reader cannot see or remove.
 */
export function filterChips(
  filters: RunsFilterState,
  options: { experimentName?: string } = {}
): FilterChip[] {
  const chips: FilterChip[] = [];

  if (filters.status.length > 0) chips.push(statusChip(filters.status));

  if (filters.experimentId) {
    chips.push({
      key: 'experiment',
      attribute: 'Experiment',
      operator: 'is',
      // A UUID is not a name; the chip prints the experiment's own name where the list
      // has fetched one and a readable prefix of the id otherwise.
      value: options.experimentName ?? experimentIdLabel(filters.experimentId),
      icon: IconFlask,
      clear: { experimentId: '' },
    });
  }

  if (filters.startedAfter) {
    chips.push({
      key: 'started-after',
      attribute: 'Started',
      operator: 'on or after',
      value: filters.startedAfter,
      icon: IconCalendar,
      mono: true,
      clear: { startedAfter: '' },
    });
  }

  if (filters.startedBefore) {
    chips.push({
      key: 'started-before',
      attribute: 'Started',
      operator: 'on or before',
      value: filters.startedBefore,
      icon: IconCalendar,
      mono: true,
      clear: { startedBefore: '' },
    });
  }

  for (const attribute of FIELD_ATTRIBUTES) {
    const field = attribute.field;
    if (!field) continue;
    const value = filters[field];
    if (typeof value !== 'string' || !value) continue;
    chips.push({
      key: attribute.id,
      attribute: attribute.label,
      operator: attribute.operators[0].label,
      value: attribute.unitSuffix ? `${value}${attribute.unitSuffix}` : value,
      icon: attribute.icon,
      mono: Boolean(attribute.unitSuffix),
      clear: { [field]: '' },
    });
  }

  return chips;
}

/**
 * Whether anything is filtering the list.
 *
 * The search box is included: it narrows the result set exactly as a chip does, and an
 * empty list under a typed search term with "no filters applied" would be a lie.
 */
export function hasActiveFilters(filters: RunsFilterState): boolean {
  if (filters.searchQuery.trim().length > 0) return true;
  return filterChips(filters).length > 0;
}

export { EMPTY_RUN_FILTERS };
