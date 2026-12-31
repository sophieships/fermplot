import {
  type Icon,
  IconAlertTriangle,
  IconCalendar,
  IconFlask,
  IconTag,
  IconTags,
} from '@tabler/icons-react';
import type { RunFacets } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
import { EMPTY_RUN_FILTERS, type RunsFilterState } from '@/lib/run-types';
import { experimentIdLabel } from '@/lib/run-utils';
import { runStatusMeta } from '@/lib/status';

export type FilterValueKind = 'status' | 'experiment' | 'date' | 'facet' | 'text' | 'flag';

export interface FilterAttribute {
  id: string;
  label: string;
  group: string;
  icon: Icon;
  kind: FilterValueKind;
  facet?: keyof RunFacets;
  field?: keyof RunsFilterState;
  operators: readonly { id: string; label: string }[];
  unitSuffix?: string;
}

const IS_ONLY = [{ id: 'is', label: 'is' }] as const;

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
  ...(['strain', 'medium'] as const).map((field) => ({
    id: field,
    label: field === 'strain' ? 'Strain' : 'Medium',
    group: 'Run',
    icon: IconFlask,
    kind: 'facet' as const,
    facet: field,
    field,
    operators: IS_ONLY,
  })),
  {
    id: 'seed-source',
    label: 'Seed source',
    group: 'Run',
    icon: IconFlask,
    kind: 'facet',
    facet: 'seed_source',
    field: 'seedSource',
    operators: IS_ONLY,
  },
  {
    id: 'started',
    label: 'Started',
    group: 'Run',
    icon: IconCalendar,
    kind: 'date',
    // A date names a whole day at both ends, so "on or after 1 July" and "on or before 1 July"
    // together select exactly 1 July.
    operators: [
      { id: 'after', label: 'on or after' },
      { id: 'before', label: 'on or before' },
    ],
  },
  {
    id: 'flagged',
    label: 'Flagged points',
    group: 'Run',
    icon: IconAlertTriangle,
    kind: 'flag',
    field: 'flagged',
    operators: IS_ONLY,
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

export interface FilterChip {
  key: string;
  attribute: string;
  operator: string;
  value: string;
  icon: Icon;
  mono?: boolean;
  clear: Partial<RunsFilterState>;
}

export const STATUS_OPTIONS: readonly RunStatus[] = [
  RunStatus.DRAFT,
  RunStatus.RUNNING,
  RunStatus.COMPLETED,
  RunStatus.ARCHIVED,
];

function statusChip(statuses: readonly RunStatus[], undeclared: readonly string[]): FilterChip {
  const labels = [...statuses.map((status) => runStatusMeta(status).label), ...undeclared];
  return {
    key: 'status',
    attribute: 'Status',
    operator: labels.length === 1 ? 'is' : 'is any of',
    value: labels.join(', '),
    icon: IconTag,
    clear: { status: [], undeclaredStatus: [] },
  };
}

const FIELD_ATTRIBUTES = FILTER_ATTRIBUTES.filter(
  (attribute) => attribute.kind === 'facet' || attribute.kind === 'text'
);

export function filterChips(
  filters: RunsFilterState,
  options: { experimentName?: string; seedSourceLabel?: string } = {}
): FilterChip[] {
  const chips: FilterChip[] = [];

  if (filters.status.length > 0 || filters.undeclaredStatus.length > 0) {
    chips.push(statusChip(filters.status, filters.undeclaredStatus));
  }

  if (filters.experimentId) {
    chips.push({
      key: 'experiment',
      attribute: 'Experiment',
      operator: 'is',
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

  if (filters.flagged) {
    chips.push({
      key: 'flagged',
      attribute: 'Quality',
      operator: 'has',
      value: 'flagged points',
      icon: IconAlertTriangle,
      clear: { flagged: false },
    });
  }

  for (const attribute of FIELD_ATTRIBUTES) {
    const field = attribute.field;
    if (!field) continue;
    const value = filters[field];
    if (Array.isArray(value) && value.length) {
      chips.push({
        key: attribute.id,
        attribute: attribute.label,
        operator: value.length === 1 ? 'is' : 'is any of',
        value: value.join(', '),
        icon: attribute.icon,
        clear: { [field]: [] },
      });
      continue;
    }
    if (typeof value !== 'string' || !value) continue;
    chips.push({
      key: attribute.id,
      attribute: attribute.label,
      operator: attribute.operators[0].label,
      value:
        field === 'seedSource'
          ? (options.seedSourceLabel ?? 'Loading source…')
          : attribute.unitSuffix
            ? `${value}${attribute.unitSuffix}`
            : value,
      icon: attribute.icon,
      mono: Boolean(attribute.unitSuffix),
      clear: { [field]: '' },
    });
  }

  return chips;
}

// The search box counts: it narrows the result set exactly as a chip does.
export function hasActiveFilters(filters: RunsFilterState): boolean {
  if (filters.searchQuery.trim().length > 0) return true;
  return filterChips(filters).length > 0;
}

export { EMPTY_RUN_FILTERS };
